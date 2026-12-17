"""Deterministic detectors (docs/INTELLIGENCE.md §9.2, first layer). Pure code, no model calls.

- AI-tell and cliché phrases from a maintained lexicon, plus a few sentence patterns ("it's not just X, it's Y");
- phrases the user banned in their Writing DNA preferences (blocking: the user asked for them never to appear);
- repeated phrasing (the same four-word run of content words twice) and repeated sentence openings;
- monotonous rhythm (many sentences of nearly the same length);
- formatting density (hashtags, emoji, exclamation marks) beyond what reads as professional;
- length outside the writing mode's range for the format.

The lexicon is original to this project and lives here as data, so it can be reviewed and extended.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable
from typing import Any

from app.domain.dna.stylometry import _EMOJI, _HASHTAG
from app.domain.dna.text import words
from app.domain.evaluation.findings import Finding, sentence_spans
from app.domain.generation.citations import MARKER, strip_markers

# Phrases that read as generic or machine-written in professional writing. Matched case-insensitively on word
# boundaries. Each entry: phrase -> short reason shown to the user.
CLICHES: dict[str, str] = {
    "in today's fast-paced world": "a stock opening that says nothing specific",
    "in today's digital age": "a stock opening that says nothing specific",
    "in an ever-changing world": "a stock opening that says nothing specific",
    "in today's world": "a stock opening that says nothing specific",
    "let's dive in": "filler that delays the point",
    "let's dive into": "filler that delays the point",
    "deep dive": "an overused label",
    "game-changer": "hype that replaces evidence",
    "game changer": "hype that replaces evidence",
    "unlock the power": "marketing language",
    "unlock your potential": "marketing language",
    "harness the power": "marketing language",
    "unleash": "marketing language",
    "elevate your": "marketing language",
    "take it to the next level": "a stock phrase",
    "at the end of the day": "a stock phrase",
    "it's no secret that": "a stock opener",
    "secret sauce": "an overused metaphor",
    "navigate the complexities": "abstract filler",
    "navigating the landscape": "abstract filler",
    "ever-evolving landscape": "abstract filler",
    "in the realm of": "abstract filler",
    "a testament to": "a stock phrase",
    "revolutionize": "hype that replaces evidence",
    "paradigm shift": "an overused label",
    "synergy": "corporate jargon",
    "embark on a journey": "a stock metaphor",
    "buckle up": "a stock phrase",
    "here's the kicker": "a stock reveal",
    "here's the thing": "a stock reveal",
    "let that sink in": "a stock line that asks for emphasis instead of earning it",
    "plain and simple": "a stock intensifier",
    "the bottom line is": "a stock phrase",
    "needle-moving": "corporate jargon",
    "move the needle": "corporate jargon",
    "thought leadership": "a label, not a point",
    "agree?": "an engagement prompt",
    "thoughts?": "an engagement prompt",
}

# Sentence patterns that read as formulaic. Each: (name, regex, reason).
PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "not_just_x_its_y",
        re.compile(
            r"\b(?:it'?s|this is|that'?s)\s+not\s+(?:just|only|merely)\b"
            r"[^.!?\n]{1,80}?[,;—\u2013-]+\s*(?:it'?s|but)\b",
            re.I,
        ),
        "the \"it's not just X, it's Y\" formula",
    ),
    (
        "imagine_a_world",
        re.compile(r"\bimagine a world (?:where|in which)\b", re.I),
        "a stock opening",
    ),
    (
        "one_word_reveal",
        re.compile(r"(?:^|\n)\s*(?:the (?:result|answer|truth|catch|twist)|why)\?\s", re.I),
        "a stock rhetorical reveal",
    ),
]

_STOP = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "for", "with", "at", "by", "is", "are", "was",
    "were", "be", "it", "this", "that", "you", "your", "we", "our", "i", "my", "as", "not", "so", "if", "they",
}  # fmt: skip


def _phrase_regex(phrase: str) -> re.Pattern[str]:
    body = re.escape(phrase).replace("'", "['\u2019]").replace(r"\ ", r"\s+")
    lead = r"\b" if phrase[0].isalnum() else ""
    tail = r"\b" if phrase[-1].isalnum() else ""
    return re.compile(lead + body + tail, re.I)


_CLICHE_RES = [(p, _phrase_regex(p), why) for p, why in CLICHES.items()]


def cliches(text: str) -> list[Finding]:
    out: list[Finding] = []
    for phrase, rx, why in _CLICHE_RES:
        for m in rx.finditer(text):
            out.append(
                Finding(
                    source="detector",
                    type="ai_cliche",
                    explanation=f"“{m.group(0)}” is {why}.",
                    direction="Replace it with the specific point, or cut it.",
                    severity="medium",
                    verdict="needs_work",
                    span=(m.start(), m.end()),
                    data={"phrase": phrase},
                )
            )
    for name, rx, why in PATTERNS:
        for m in rx.finditer(text):
            start = m.start() + (len(m.group(0)) - len(m.group(0).lstrip()))
            out.append(
                Finding(
                    source="detector",
                    type="ai_pattern",
                    explanation=f"This uses {why}.",
                    direction="Say the point directly.",
                    severity="medium",
                    verdict="needs_work",
                    span=(start, m.end()),
                    data={"pattern": name},
                )
            )
    return out


def banned_phrases(text: str, banned: Iterable[str]) -> list[Finding]:
    out: list[Finding] = []
    for phrase in banned:
        phrase = " ".join(phrase.split())
        if len(phrase) < 2:
            continue
        for m in _phrase_regex(phrase).finditer(text):
            out.append(
                Finding(
                    source="detector",
                    type="banned_phrase",
                    explanation=f"“{m.group(0)}” is on your list of phrases never to use.",
                    direction="Remove or replace it.",
                    severity="high",
                    blocking=True,
                    span=(m.start(), m.end()),
                    data={"phrase": phrase},
                )
            )
    return out


def repetition(text: str) -> list[Finding]:
    """The same run of four words (with at least two content words) used twice, and repeated openers."""
    out: list[Finding] = []
    markers = [(m.start(), m.end()) for m in MARKER.finditer(text)]
    tokens = [
        (m.group(0).lower(), m.start(), m.end())
        for m in re.finditer(r"[A-Za-z][A-Za-z'\u2019-]*", text)
        if not any(a <= m.start() < b for a, b in markers)
    ]
    seen: dict[tuple[str, ...], int] = {}
    flagged_until = -1
    for i in range(len(tokens) - 3):
        gram = tuple(t[0] for t in tokens[i : i + 4])
        if sum(1 for w in gram if w not in _STOP) < 2:
            continue
        if gram in seen and tokens[i][1] > flagged_until:
            first = seen[gram]
            out.append(
                Finding(
                    source="detector",
                    type="repetition",
                    explanation=f"“{' '.join(gram)}” appears more than once.",
                    direction="Keep the stronger use and rephrase or cut the other.",
                    severity="low",
                    verdict="needs_work",
                    span=(tokens[i][1], tokens[i + 3][2]),
                    data={"first_at": tokens[first][1]},
                )
            )
            flagged_until = tokens[i + 3][2]
        seen.setdefault(gram, i)
    spans = sentence_spans(text)
    openers: dict[str, list[tuple[int, int]]] = {}
    for start, end in spans:
        lead = words(text[start:end])[:1]
        if lead:
            openers.setdefault(lead[0].lower(), []).append((start, end))
    for word, where in openers.items():
        if len(where) >= 3 and len(where) / max(1, len(spans)) >= 0.3 and word not in ("i",):
            out.append(
                Finding(
                    source="detector",
                    type="repeated_opener",
                    explanation=f"{len(where)} sentences start with “{word}”.",
                    direction="Vary how sentences begin.",
                    severity="low",
                    verdict="needs_work",
                    span=where[2],
                    data={"word": word, "count": len(where)},
                )
            )
    return out


def monotony(text: str) -> list[Finding]:
    lengths = [len(words(text[s:e])) for s, e in sentence_spans(text)]
    if len(lengths) < 6:
        return []
    spread = statistics.pstdev(lengths)
    if spread >= 3:
        return []
    return [
        Finding(
            source="detector",
            type="monotony",
            explanation=(
                f"Most sentences are about {round(statistics.fmean(lengths))} words long "
                f"(spread {spread:.1f} words), which makes the rhythm flat."
            ),
            direction="Mix short sentences with longer ones.",
            severity="low",
            verdict="needs_work",
            data={"mean": round(statistics.fmean(lengths), 1), "stdev": round(spread, 2)},
        )
    ]


def formatting(text: str) -> list[Finding]:
    n = max(1, len(words(text)))
    out: list[Finding] = []
    tags = list(_HASHTAG.finditer(text))
    if len(tags) > 5:
        out.append(
            Finding(
                source="detector",
                type="hashtag_density",
                explanation=f"{len(tags)} hashtags; more than five reads as spam on LinkedIn.",
                direction="Keep at most three that a reader would actually follow.",
                severity="medium",
                verdict="needs_work",
                span=(tags[5].start(), tags[-1].end()),
                data={"count": len(tags)},
            )
        )
    emoji = list(_EMOJI.finditer(text))
    if len(emoji) * 100 / n > 3:
        out.append(
            Finding(
                source="detector",
                type="emoji_density",
                explanation=f"{len(emoji)} emoji in {n} words is heavier than professional writing usually carries.",
                direction="Keep emoji only where they add meaning.",
                severity="medium",
                verdict="needs_work",
                span=(emoji[0].start(), emoji[-1].end()),
                data={"count": len(emoji)},
            )
        )
    bangs = list(re.finditer(r"!", text))
    if len(bangs) >= 3 and len(bangs) * 100 / n > 1.5:
        out.append(
            Finding(
                source="detector",
                type="exclamation_density",
                explanation=f"{len(bangs)} exclamation marks; emphasis should come from the point itself.",
                direction="Keep one at most.",
                severity="low",
                verdict="needs_work",
                data={"count": len(bangs)},
            )
        )
    return out


def length(text: str, output_format: dict[str, Any], content_type: str) -> list[Finding]:
    spec = output_format.get(content_type) if isinstance(output_format, dict) else None
    if not isinstance(spec, dict):
        return []
    low, high = spec.get("min_words"), spec.get("max_words")
    if not (isinstance(low, int) and isinstance(high, int)):
        return []
    n = len(words(text))
    if n < low * 0.85:
        detail, direction = f"{n} words; this format usually needs at least {low}.", "Develop the main point further."
    elif n > high * 1.15:
        detail, direction = f"{n} words; this format usually stays under {high}.", "Cut to the strongest material."
    else:
        return []
    return [
        Finding(
            source="detector",
            type="length",
            explanation=detail,
            direction=direction,
            severity="medium",
            verdict="needs_work",
            data={"words": n, "min": low, "max": high},
        )
    ]


def run_all(text: str, *, banned: Iterable[str], output_format: dict[str, Any], content_type: str) -> list[Finding]:
    plain = strip_markers(text)  # rhythm and length are judged on what a reader sees
    found = (
        banned_phrases(text, banned)
        + cliches(text)
        + repetition(text)
        + monotony(plain)
        + formatting(text)
        + length(plain, output_format, content_type)
    )
    return [f.with_excerpt(text) for f in found]
