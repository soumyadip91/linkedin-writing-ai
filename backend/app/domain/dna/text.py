"""Text helpers shared by the DNA pipeline: tokenising, quote masking and evidence location.

Evidence validation (docs/INTELLIGENCE.md §5.3) is an exact substring match after normalisation: Unicode
compatibility forms, curly quotes, dashes, ellipses, whitespace and case are normalised on both sides. The
match is mapped back to character offsets in the original body, so every stored quote can be highlighted.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_TRANSLATE = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u2032": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "‟": '"',
    "″": '"',
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "—": "-",
    "―": "-",
    "\u2212": "-",
    "…": "...",
    "\u00a0": " ",
}

WORD = re.compile(r"[A-Za-z0-9]+(?:['\u2019][A-Za-z]+)*")
MIN_QUOTE_CHARS = 12
MAX_QUOTE_CHARS = 500


def words(text: str) -> list[str]:
    return WORD.findall(text)


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Normalised text plus, for each normalised character, the index of its source character."""
    out: list[str] = []
    index: list[int] = []
    pending_space = False
    for i, ch in enumerate(text):
        mapped = _TRANSLATE.get(ch)
        if mapped is None:
            mapped = unicodedata.normalize("NFKC", ch)
        for c in mapped.casefold():
            if c.isspace():
                pending_space = bool(out)
                continue
            if pending_space:
                out.append(" ")
                index.append(i)
                pending_space = False
            out.append(c)
            index.append(i)
    return "".join(out), index


def normalize(text: str) -> str:
    return normalize_with_map(text)[0]


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str

    def overlaps(self, start: int, end: int) -> bool:
        return start < self.end and end > self.start

    def as_dict(self) -> dict[str, int | str]:
        return {"start": self.start, "end": self.end, "kind": self.kind}


def spans_from(raw: list[dict[str, object]]) -> list[Span]:
    out = []
    for item in raw:
        try:
            out.append(Span(int(item["start"]), int(item["end"]), str(item.get("kind", "quote"))))  # type: ignore[call-overload]
        except (KeyError, TypeError, ValueError):
            continue
    return out


def locate(
    body: str,
    quote: str,
    excluded: list[Span] | None = None,
    *,
    min_chars: int = MIN_QUOTE_CHARS,
) -> tuple[int, int] | None:
    """Offsets of `quote` in `body` after normalisation, outside every excluded span; None if absent.

    Quotes shorter than `min_chars` are rejected: a two-word "quote" proves nothing about a sample.
    """
    needle = normalize(quote).strip(" \"'")
    if len(needle) < min_chars or len(needle) > MAX_QUOTE_CHARS:
        return None
    haystack, index = normalize_with_map(body)
    excluded = excluded or []
    position = haystack.find(needle)
    while position != -1:
        start = index[position]
        end = index[position + len(needle) - 1] + 1
        if not any(span.overlaps(start, end) for span in excluded):
            return start, end
        position = haystack.find(needle, position + 1)
    return None


def own_text(body: str, spans: list[Span]) -> str:
    """The body with quoted or reposted spans removed: the text the user actually wrote."""
    if not spans:
        return body
    parts: list[str] = []
    cursor = 0
    for span in sorted(spans, key=lambda s: s.start):
        if span.start > cursor:
            parts.append(body[cursor : span.start])
        cursor = max(cursor, span.end)
    parts.append(body[cursor:])
    text = "".join(parts)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def masked_text(body: str, spans: list[Span], placeholder: str = "[quoted text removed]") -> str:
    """The body with each quoted span replaced by a placeholder, for the LLM pass."""
    if not spans:
        return body
    parts: list[str] = []
    cursor = 0
    for span in sorted(spans, key=lambda s: s.start):
        if span.start < cursor:
            continue
        parts.append(body[cursor : span.start])
        parts.append(placeholder)
        cursor = span.end
    parts.append(body[cursor:])
    return "".join(parts)
