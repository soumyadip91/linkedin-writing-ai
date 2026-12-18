"""Citation markers in drafts.

The draft prompt numbers every evidence block: `[C3]` is research claim 3 (verified research only) and `[R2]` is
resource passage 2. Code, not the model, decides what a marker means:

- markers are normalised (`[C1, R2]` becomes `[C1][R2]`);
- a marker that names no block in the prompt is removed from the text and counted, so a draft can never cite a
  source that was not given to it;
- each kept marker is recorded with the span of the sentence it supports, which is what provenance shows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MARKER = re.compile(r"\[(?:[CR]\d{1,3})(?:\s*,\s*[CR]\d{1,3})*\]")
SINGLE = re.compile(r"[CR]\d{1,3}")
SENTENCE_END = re.compile(r"[.!?…](?=\s|$)|\n")


@dataclass
class MarkerUse:
    marker: str
    spans: list[dict[str, int]] = field(default_factory=list)


@dataclass
class CitationResult:
    text: str
    used: dict[str, MarkerUse]
    removed: list[str]

    @property
    def claims(self) -> list[str]:
        return [m for m in self.used if m.startswith("C")]

    @property
    def resources(self) -> list[str]:
        return [m for m in self.used if m.startswith("R")]


def _normalise(text: str) -> str:
    return MARKER.sub(lambda m: "".join(f"[{x}]" for x in SINGLE.findall(m.group(0))), text)


def _sentence_span(text: str, at: int) -> tuple[int, int]:
    start = 0
    for m in SENTENCE_END.finditer(text, 0, at):
        start = m.end()
    end_match = SENTENCE_END.search(text, at)
    end = end_match.end() if end_match else len(text)
    while start < end and text[start].isspace():
        start += 1
    return start, end


def process(text: str, known: set[str]) -> CitationResult:
    """Keep markers that name a known block, drop the rest, and record where each kept marker is used."""
    text = _normalise(text)
    removed: list[str] = []

    def keep(m: re.Match[str]) -> str:
        name = m.group(0)[1:-1]
        if name in known:
            return m.group(0)
        removed.append(name)
        return ""

    text = re.sub(r"\[[CR]\d{1,3}\]", keep, text)
    # Removing a marker can leave a space before punctuation.
    text = re.sub(r"[ \t]+([.,;:!?])", r"\1", text)
    used: dict[str, MarkerUse] = {}
    for m in re.finditer(r"\[([CR]\d{1,3})\]", text):
        name = m.group(1)
        start, end = _sentence_span(text, m.start())
        use = used.setdefault(name, MarkerUse(marker=name))
        span = {"start": start, "end": end}
        if span not in use.spans:
            use.spans.append(span)
    return CitationResult(text=text.strip(), used=used, removed=removed)


def strip_markers(text: str) -> str:
    """Text without citation markers, for copying to LinkedIn."""
    out = re.sub(r"\s*\[[CR]\d{1,3}\]", "", _normalise(text))
    return re.sub(r"[ \t]+\n", "\n", out)
