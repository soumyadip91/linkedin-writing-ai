"""Quote and reference detection (docs/INTELLIGENCE.md §5.1).

Text the user did not write must not shape their profile. This finds, deterministically:

- `blockquote`: Markdown blockquote lines (`> ...`);
- `quotation`: text inside double quotes of at least `MIN_QUOTED_WORDS` words (shorter quoted words are usually
  the author's own scare quotes or emphasis, which *are* style);
- `attribution`: a "— Name" line directly after a quotation or blockquote;
- `repost`: a "Reposted from…", "Originally posted by…" or "#repost" line and the paragraph that follows it.

Spans are merged and returned sorted, as character offsets into the cleaned body.
"""

from __future__ import annotations

import re

from app.domain.dna.text import Span

MIN_QUOTED_WORDS = 6

_BLOCKQUOTE = re.compile(r"^[ \t]*>.*$", re.M)
_QUOTATION = re.compile(r"[\"“]([^\"“”\n]{1,1200})[\"”]")
_ATTRIBUTION = re.compile(r"^[ \t]*(?:[—\u2013]|-{1,2})[ \t]*[A-Z][\w.'\u2019-]*(?:[ \t,]+[\w.'\u2019&-]+){0,6}[ \t]*$")
_REPOST = re.compile(
    r"^[ \t]*(?:#?repost(?:ed|ing)?\b|re-?shared?\b|originally (?:posted|written|shared) by\b|"
    r"shared from\b|via @)",
    re.I,
)


def merge(spans: list[Span]) -> list[Span]:
    ordered = sorted(spans, key=lambda s: (s.start, s.end))
    out: list[Span] = []
    for span in ordered:
        if span.end <= span.start:
            continue
        if out and span.start <= out[-1].end:
            last = out[-1]
            out[-1] = Span(last.start, max(last.end, span.end), last.kind)
        else:
            out.append(span)
    return out


def _lines(body: str) -> list[tuple[int, int, str]]:
    out = []
    cursor = 0
    for line in body.split("\n"):
        out.append((cursor, cursor + len(line), line))
        cursor += len(line) + 1
    return out


def detect(body: str) -> list[Span]:
    spans: list[Span] = [Span(m.start(), m.end(), "blockquote") for m in _BLOCKQUOTE.finditer(body)]

    for m in _QUOTATION.finditer(body):
        if len(m.group(1).split()) >= MIN_QUOTED_WORDS:
            spans.append(Span(m.start(), m.end(), "quotation"))

    lines = _lines(body)
    quoted_ends = {s.end for s in spans}
    previous_nonblank: tuple[int, int, str] | None = None
    # After a repost marker: "await" skips blank lines, then "inside" marks lines until the paragraph ends.
    repost_state: str | None = None
    for start, end, line in lines:
        stripped = line.strip()
        if repost_state == "await" and not stripped:
            continue
        if repost_state is not None:
            if not stripped:
                repost_state = None
            else:
                spans.append(Span(start, end, "repost"))
                repost_state = "inside"
                continue
        if _REPOST.match(line):
            spans.append(Span(start, end, "repost"))
            repost_state = "await"
            continue
        if stripped and previous_nonblank is not None and _ATTRIBUTION.match(line):
            prev_start, prev_end, prev_line = previous_nonblank
            prev_is_quote = any(s.overlaps(prev_start, prev_end) and s.end >= prev_end - 1 for s in spans)
            if prev_is_quote or prev_end in quoted_ends or prev_line.rstrip().endswith(('"', "”")):
                spans.append(Span(start, end, "attribution"))
        if stripped:
            previous_nonblank = (start, end, line)
    return merge(spans)
