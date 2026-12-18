"""Shared types for the Writing Critic: findings with character spans into the draft text, and sentence spans."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

# A sentence ends at terminal punctuation followed by whitespace or the end, or at a line break, so decimals
# ("3.5%") and markers ("[C1].") stay inside their sentence.
_BOUNDARY = re.compile(r"[.!?…]+[\"'”\u2019)\]]*(?=\s|$)|\n")


@dataclass
class Finding:
    source: str  # rubric | detector | voice | evidence
    type: str
    explanation: str
    blocking: bool = False
    severity: str = "medium"  # low | medium | high
    verdict: str = "fail"  # pass | needs_work | fail | not_assessed
    span: tuple[int, int] | None = None
    criterion_key: str | None = None
    direction: str | None = None
    excerpt: str | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def with_excerpt(self, text: str) -> Finding:
        if self.span and self.excerpt is None:
            self.excerpt = text[self.span[0] : self.span[1]][:400]
        return self

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["span"] = list(self.span) if self.span else None
        return out

    @property
    def counts_against(self) -> bool:
        """True when this finding is a problem (a passed criterion is recorded but is not one)."""
        return self.verdict in ("fail", "needs_work")


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence; line breaks end sentences too. Leading spaces are excluded."""
    out = []
    cuts = [m.end() for m in _BOUNDARY.finditer(text)]
    if not cuts or cuts[-1] < len(text):
        cuts.append(len(text))
    prev = 0
    for cut in cuts:
        start, end = prev, cut
        prev = cut
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if end > start and re.search(r"\w", text[start:end]):
            out.append((start, end))
    return out


def sentence_around(text: str, start: int, end: int) -> tuple[int, int]:
    """The span of the sentence(s) containing [start, end)."""
    spans = sentence_spans(text)
    covering = [s for s in spans if s[0] < max(end, start + 1) and s[1] > start]
    if not covering:
        return start, end
    return covering[0][0], covering[-1][1]


def locate(text: str, quote: str) -> tuple[int, int] | None:
    """Character span of `quote` in `text`: exact first, then ignoring case and runs of whitespace."""
    quote = quote.strip().strip("\"'“”\u2018\u2019").strip()
    if len(quote) < 3:
        return None
    at = text.find(quote)
    if at >= 0:
        return at, at + len(quote)
    pattern = r"\s+".join(re.escape(part) for part in quote.split())
    m = re.search(pattern, text, re.I)
    return (m.start(), m.end()) if m else None
