"""Structure-aware segmentation.

Split on headings and paragraphs first, then sentences; aim for 350-600 tokens with roughly 12% overlap;
never split inside a sentence unless one sentence alone exceeds the maximum. Every segment records its
heading path, page and character offsets into the canonical text (units joined by blank lines).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.resources.clean import estimate_tokens
from app.domain.resources.extract import Unit

TARGET_TOKENS = 450
MAX_TOKENS = 600
MIN_TOKENS = 80
OVERLAP_RATIO = 0.12

_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_SENTENCE_END = re.compile("(?<=[.!?\u2026])[\"'\u201d\u2019)\\]]*\\s+(?=[A-Z0-9\u201c\"'(\\[])")


@dataclass
class Piece:
    text: str
    start: int
    end: int
    page: int | None
    heading_path: str | None


@dataclass
class Segment:
    ordinal: int
    text: str
    heading_path: str | None
    page: int | None
    char_start: int
    char_end: int
    token_count: int


def canonical_text(units: list[Unit]) -> str:
    return "\n\n".join(u.text for u in units)


def _paragraphs(units: list[Unit]) -> list[Piece]:
    """Paragraph pieces with absolute offsets; headings update the running heading path."""
    pieces: list[Piece] = []
    headings: list[str] = []
    offset = 0
    for unit in units:
        for match in re.finditer(r"[^\n](?:.|\n(?!\n))*", unit.text):
            block = match.group(0)
            start = offset + match.start()
            heading = _HEADING.match(block.strip())
            if heading and "\n" not in block.strip():
                level = len(heading.group(1))
                headings = [*headings[: level - 1], heading.group(2).strip()]
                continue
            path = " > ".join(headings) or None
            pieces.append(Piece(block, start, start + len(block), unit.page, path))
        offset += len(unit.text) + 2
    return pieces


def _split_sentences(piece: Piece) -> list[Piece]:
    if estimate_tokens(piece.text) <= MAX_TOKENS:
        return [piece]
    out: list[Piece] = []
    cursor = 0
    bounds = [m.end() for m in _SENTENCE_END.finditer(piece.text)] + [len(piece.text)]
    for end in bounds:
        sentence = piece.text[cursor:end]
        if sentence.strip():
            out.extend(
                _hard_split(Piece(sentence, piece.start + cursor, piece.start + end, piece.page, piece.heading_path))
            )
        cursor = end
    return out


def _hard_split(piece: Piece) -> list[Piece]:
    """Last resort for a single over-long sentence: split on whitespace near the size limit."""
    if estimate_tokens(piece.text) <= MAX_TOKENS:
        return [piece]
    limit = MAX_TOKENS * 3  # characters; conservative for short-word text, where word count drives the estimate
    out: list[Piece] = []
    cursor = 0
    text = piece.text
    while cursor < len(text):
        end = min(cursor + limit, len(text))
        if end < len(text):
            space = text.rfind(" ", cursor, end)
            end = space if space > cursor else end
        out.append(Piece(text[cursor:end], piece.start + cursor, piece.start + end, piece.page, piece.heading_path))
        cursor = end
    return out


def segment(units: list[Unit]) -> list[Segment]:
    full = canonical_text(units)
    pieces = [p for para in _paragraphs(units) for p in _split_sentences(para)]
    segments: list[Segment] = []
    current: list[Piece] = []

    def flush() -> None:
        if not current:
            return
        start, end = current[0].start, current[-1].end
        text = full[start:end].strip()
        if text:
            segments.append(
                Segment(
                    ordinal=len(segments),
                    text=text,
                    heading_path=current[0].heading_path,
                    page=current[0].page,
                    char_start=start,
                    char_end=end,
                    token_count=estimate_tokens(text),
                )
            )

    for piece in pieces:
        size = sum(estimate_tokens(p.text) for p in current)
        new_heading = current and piece.heading_path != current[-1].heading_path and size >= MIN_TOKENS
        if current and (size + estimate_tokens(piece.text) > MAX_TOKENS or new_heading):
            flush()
            # Overlap: carry trailing pieces (whole sentences or paragraphs) up to the overlap budget,
            # but only within the same section.
            overlap: list[Piece] = []
            budget = int(TARGET_TOKENS * OVERLAP_RATIO)
            for prev in reversed(current):
                if prev.heading_path != piece.heading_path or estimate_tokens(prev.text) > budget:
                    break
                overlap.insert(0, prev)
                budget -= estimate_tokens(prev.text)
            current[:] = overlap
        current.append(piece)
    flush()
    return segments
