"""Research brief: validate the model's synthesis against real claims, or build one deterministically, and render it.

Rules enforced in code:

- Every brief item must cite claims that exist in the session; references to unknown claims are removed.
- Unverified claims are never cited as support. They appear only in their own, clearly labelled section.
- The statistics, conflicts and source list are produced from stored rows, never from model text, and every link in
  the rendered Markdown is the stored URL of a fetched source.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.domain.research.analysis import parse_json

SECTIONS = ("key_findings", "perspectives", "arguments", "content_angles")
SECTION_LIMITS = {"key_findings": 7, "perspectives": 5, "arguments": 6, "content_angles": 5}
SECTION_TITLES = {
    "key_findings": "Key findings",
    "perspectives": "Perspectives",
    "arguments": "Arguments a writer could make",
    "content_angles": "Content angles",
}
STATUS_LABELS = {
    "supported": "Supported",
    "single_source": "Single source",
    "conflicting": "Conflicting",
    "outdated": "Outdated",
    "unverified": "Unverified",
}
TIER_LABELS = {1: "Primary", 2: "Established", 3: "General", 4: "User-generated"}
MAX_ITEM_CHARS = 700
CITABLE = frozenset({"supported", "single_source", "conflicting", "outdated"})


@dataclass(frozen=True)
class SourceView:
    number: int
    title: str
    url: str
    owner_domain: str
    tier: int
    published_at: date | None


@dataclass(frozen=True)
class ClaimView:
    ordinal: int
    statement: str
    claim_type: str
    status: str
    reason: str
    value: float | None
    unit: str | None
    as_of: str | None
    flags: tuple[str, ...]
    verified_sources: tuple[int, ...]  # source numbers whose quote was verified
    all_sources: tuple[int, ...]


def _item(raw: object, citable: set[int]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    text = raw.get("text")
    ids = raw.get("claim_ids")
    if not isinstance(text, str) or not text.strip() or not isinstance(ids, list):
        return None
    kept = sorted({i for i in ids if isinstance(i, int) and not isinstance(i, bool) and i in citable})
    if not kept:
        return None
    return {"text": " ".join(text.split())[:MAX_ITEM_CHARS], "claim_ids": kept}


def validate_synthesis(raw: str, claims: Sequence[ClaimView]) -> tuple[dict[str, Any] | None, int]:
    """Return (content, dropped_items). None when the answer is unusable (no summary or no findings)."""
    data = parse_json(raw)
    if not isinstance(data, dict):
        return None, 0
    citable = {c.ordinal for c in claims if c.status in CITABLE}
    dropped = 0
    content: dict[str, Any] = {"summary": _item(data.get("summary"), citable)}
    for section in SECTIONS:
        items: list[dict[str, Any]] = []
        raw_items = data.get(section)
        for raw_item in raw_items if isinstance(raw_items, list) else []:
            item = _item(raw_item, citable)
            if item is None:
                dropped += 1
            elif len(items) < SECTION_LIMITS[section]:
                items.append(item)
        content[section] = items
    gaps = data.get("gaps")
    content["gaps"] = (
        [" ".join(g.split())[:300] for g in gaps if isinstance(g, str) and g.strip()][:5]
        if isinstance(gaps, list)
        else []
    )
    if content["summary"] is None or not content["key_findings"]:
        return None, dropped
    return content, dropped


def deterministic_content(claims: Sequence[ClaimView]) -> dict[str, Any]:
    """A brief built only from claim rows, used when AI synthesis is unavailable or unusable."""
    citable = [c for c in claims if c.status in CITABLE]
    findings = [c for c in citable if c.status in ("supported", "single_source")][: SECTION_LIMITS["key_findings"]]
    counts = {s: sum(1 for c in claims if c.status == s) for s in STATUS_LABELS}
    summary_text = (
        f"This brief lists {len(claims)} claims found in the fetched sources: "
        f"{counts['supported']} supported, {counts['single_source']} single-source, "
        f"{counts['conflicting']} conflicting, {counts['outdated']} outdated and {counts['unverified']} unverified. "
        "It was assembled without AI synthesis, so it groups the evidence but does not interpret it."
    )
    return {
        "summary": {"text": summary_text, "claim_ids": [c.ordinal for c in findings]} if findings else None,
        "key_findings": [{"text": c.statement, "claim_ids": [c.ordinal]} for c in findings],
        "perspectives": [
            {"text": c.statement, "claim_ids": [c.ordinal]}
            for c in citable
            if c.claim_type in ("opinion", "interpretation", "quote")
        ][: SECTION_LIMITS["perspectives"]],
        "arguments": [],
        "content_angles": [],
        "gaps": [],
    }


def _refs(ids: Sequence[int]) -> str:
    return " ".join(f"[C{i}]" for i in ids)


def _value(c: ClaimView) -> str:
    if c.value is None:
        return "-"
    unit = c.unit or ""
    if unit == "percent":
        return f"{c.value:g}%"
    return f"{c.value:g} {unit}".strip()


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _md_text(text: str) -> str:
    # Claim text comes from web pages: neutralise Markdown links/images and raw HTML so rendered output cannot
    # carry links that are not stored sources.
    return text.replace("<", "&lt;").replace(">", "&gt;").replace("](", "] (").replace("![", "! [")


def render_markdown(
    topic: str,
    content: dict[str, Any],
    claims: Sequence[ClaimView],
    sources: Sequence[SourceView],
    *,
    generated_by: str,
) -> str:
    by_ordinal = {c.ordinal: c for c in claims}
    lines: list[str] = [f"# Research brief: {_md_text(topic)}", ""]
    if generated_by == "deterministic":
        lines += ["> Assembled from verified claims without AI synthesis.", ""]
    else:
        lines += ["> AI-written synthesis of the verified claims listed below. Check claims before publishing.", ""]

    summary = content.get("summary")
    if summary:
        lines += ["## Summary", "", f"{_md_text(summary['text'])} {_refs(summary['claim_ids'])}".strip(), ""]

    for section in SECTIONS:
        items = content.get(section) or []
        if not items:
            continue
        lines += [f"## {SECTION_TITLES[section]}", ""]
        for item in items:
            labels = sorted({STATUS_LABELS[by_ordinal[i].status] for i in item["claim_ids"] if i in by_ordinal})
            suffix = f" _({', '.join(labels)})_" if labels else ""
            lines.append(f"- {_md_text(item['text'])} {_refs(item['claim_ids'])}{suffix}")
        lines.append("")

    stats = [c for c in claims if c.claim_type == "statistic" and c.status != "unverified" and c.value is not None]
    if stats:
        lines += ["## Statistics", "", "| Claim | Value | As of | Status | Sources |", "|---|---|---|---|---|"]
        for c in stats:
            lines.append(
                f"| {_cell(_md_text(c.statement))} [C{c.ordinal}] | {_value(c)} | {c.as_of or '-'} | "
                f"{STATUS_LABELS[c.status]} | {', '.join(f'[{n}]' for n in c.verified_sources)} |"
            )
        lines.append("")

    conflicts = [c for c in claims if c.status == "conflicting"]
    if conflicts:
        lines += ["## Conflicting evidence", ""]
        lines += [f"- [C{c.ordinal}] {_md_text(c.statement)}: {c.reason}" for c in conflicts]
        lines.append("")

    gaps = content.get("gaps") or []
    if gaps:
        lines += ["## Open questions", ""] + [f"- {_md_text(g)}" for g in gaps] + [""]

    lines += ["## Claims", ""]
    for c in claims:
        if c.status == "unverified":
            continue
        flag = f" Flags: {', '.join(c.flags)}." if c.flags else ""
        refs = ", ".join(f"[{n}]" for n in c.verified_sources)
        lines.append(f"- **C{c.ordinal}** ({STATUS_LABELS[c.status]}) {_md_text(c.statement)} {refs}.{flag}")
    lines.append("")

    unverified = [c for c in claims if c.status == "unverified"]
    if unverified:
        lines += [
            "## Unverified (do not use as fact)",
            "",
            "The quotes offered for these claims were not found in the fetched source text.",
            "",
        ]
        lines += [f"- C{c.ordinal}: {_md_text(c.statement)}" for c in unverified]
        lines.append("")

    if sources:
        lines += ["## Sources", ""]
        for s in sources:
            when = f", {s.published_at.isoformat()}" if s.published_at else ""
            lines.append(
                f"{s.number}. [{_md_text(s.title).replace('[', '(').replace(']', ')')}](<{s.url}>) "
                f"({s.owner_domain}, {TIER_LABELS[s.tier]}{when})"
            )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
