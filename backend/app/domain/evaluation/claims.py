"""Claim check of a draft (docs/INTELLIGENCE.md §9.2, third layer), in code.

A sentence makes a checkable factual claim when it contains a statistic (a percentage, a currency amount, a number
above ten or with decimals), a year, a quotation of four words or more, or an attribution ("a study found",
"according to", "research shows"). Such a sentence must cite a source block:

- without a `[C#]` or `[R#]` marker it is an **unsupported claim** (blocking);
- with a marker, every number in the sentence must appear in the cited sources' text (claim statement and
  verified quote, or the resource passage); otherwise it is a **citation mismatch** (blocking);
- a marker whose source is no longer available is reported (not blocking: the user can re-cite or remove it).

This layer is deliberately conservative: it flags what a careful editor would query and never decides that a
claim is true. Small counts ("three steps") and list numbering are not treated as statistics.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

from app.domain.evaluation.findings import Finding, sentence_spans

_MARKER = re.compile(r"\[([CR]\d{1,3})\]")
_PERCENT = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|percent\b|per cent\b)", re.I)
_CURRENCY = re.compile(
    r"(?:[$€£¥₹]\s?\d[\d,.]*\s*(?:[kmb]n?|million|billion|thousand)?|\d[\d,.]*\s*(?:usd|eur|gbp|dollars)\b)", re.I
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_NUMBER = re.compile(r"(?<![\w.\[])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?![\w\]])")
_MULTIPLIER = re.compile(r"\b\d+(?:\.\d+)?\s*(?:x|times)\b", re.I)
_QUOTE = re.compile(r"[\"“]([^\"”]{12,})[\"”]")
_ATTRIBUTION = re.compile(
    r"\b(?:(?:a|the|one|new|recent)\s+(?:study|survey|report|poll|analysis|experiment|paper)"
    r"|according to|research (?:shows|suggests|found|finds|proves)|studies (?:show|suggest|found|find)"
    r"|data (?:shows|suggests)|statistics show|experts (?:say|agree)|scientists (?:say|found))\b",
    re.I,
)
_LIST_NUMBER = re.compile(r"^\s*\d{1,2}[.)]\s")


@dataclass
class SourceText:
    marker: str
    text: str
    available: bool = True


def _numbers(sentence: str) -> list[str]:
    body = _LIST_NUMBER.sub("", sentence)
    body = _MARKER.sub("", body)
    return [m.group(1).replace(",", "") for m in _NUMBER.finditer(body)]


def _signals(sentence: str) -> list[str]:
    body = _MARKER.sub("", _LIST_NUMBER.sub("", sentence))
    found: list[str] = []
    if _PERCENT.search(body):
        found.append("percentage")
    if _CURRENCY.search(body):
        found.append("amount")
    if _MULTIPLIER.search(body):
        found.append("multiplier")
    if _YEAR.search(body):
        found.append("date")
    for n in _numbers(body):
        try:
            value = float(n)
        except ValueError:
            continue
        if ("." in n or value > 10) and not _YEAR.fullmatch(n):
            found.append("number")
            break
    quote = _QUOTE.search(body)
    if quote and len(quote.group(1).split()) >= 4:
        found.append("quotation")
    if _ATTRIBUTION.search(body):
        found.append("attribution")
    return sorted(set(found))


def _norm_numbers(text: str) -> set[str]:
    out = set()
    for m in _NUMBER.finditer(text):
        raw = m.group(1).replace(",", "")
        out.add(raw)
        with contextlib.suppress(ValueError):
            out.add(f"{float(raw):g}")
    return out


def check(text: str, sources: dict[str, SourceText]) -> list[Finding]:
    out: list[Finding] = []
    for start, end in sentence_spans(text):
        sentence = text[start:end]
        markers = _MARKER.findall(sentence)
        signals = _signals(sentence)
        if not markers:
            if signals:
                out.append(
                    Finding(
                        source="evidence",
                        type="unsupported_claim",
                        explanation=(
                            f"This sentence states a {', '.join(signals)} with no cited source. "
                            "Facts may come only from your verified research or your resources."
                        ),
                        direction="Cite a source that supports it, soften it to an opinion, or remove it.",
                        severity="high",
                        blocking=True,
                        span=(start, end),
                        data={"signals": signals},
                    ).with_excerpt(text)
                )
            continue
        cited = [sources[m] for m in markers if m in sources]
        for m in markers:
            if m in sources and not sources[m].available:
                out.append(
                    Finding(
                        source="evidence",
                        type="source_unavailable",
                        explanation=f"[{m}] cites a source that has since been deleted or is no longer permitted.",
                        direction="Cite another source or remove the claim.",
                        severity="medium",
                        verdict="needs_work",
                        span=(start, end),
                        data={"marker": m},
                    ).with_excerpt(text)
                )
        if not cited:
            out.append(
                Finding(
                    source="evidence",
                    type="unknown_citation",
                    explanation=f"{', '.join(f'[{m}]' for m in markers)} does not match any source of this draft.",
                    direction="Remove the marker or cite a real source.",
                    severity="high",
                    blocking=True,
                    span=(start, end),
                    data={"markers": markers},
                ).with_excerpt(text)
            )
            continue
        known = set().union(*(_norm_numbers(s.text) for s in cited))
        missing = []
        for n in _numbers(sentence):
            try:
                value = float(n)
            except ValueError:
                continue
            if value <= 10 and "." not in n:
                continue
            if n not in known and f"{value:g}" not in known:
                missing.append(n)
        if missing:
            out.append(
                Finding(
                    source="evidence",
                    type="citation_mismatch",
                    explanation=(
                        f"{', '.join(missing)} does not appear in the cited source "
                        f"({', '.join(f'[{m}]' for m in markers)})."
                    ),
                    direction="Use the figure the source gives, or remove it.",
                    severity="high",
                    blocking=True,
                    span=(start, end),
                    data={"numbers": missing, "markers": markers},
                ).with_excerpt(text)
            )
    return out
