"""Edit diffs and the patterns learned from them (docs/INTELLIGENCE.md §10). Pure code, no model calls.

When the user saves an edit over a version, the change is summarised deterministically: formatting removed or
added, length change, and short passages deleted or replaced. Only these summaries are stored (in
`user_feedback`), never a second copy of the text.

Patterns are counted over the last edits in the workspace (`LEARNING_WINDOW`, one per draft). A pattern becomes a
proposal when it appears in at least `LEARNING_MIN_OCCURRENCES` drafts and in at least `LEARNING_MIN_SHARE` of the
edits where it could have appeared, for example: "you removed every emoji in 4 of the 5 drafts that had them".
"""

from __future__ import annotations

import difflib
import re
import statistics
from dataclasses import dataclass, field
from typing import Any

from app.domain.dna.stylometry import _EMOJI, _HASHTAG
from app.domain.dna.text import words
from app.domain.generation.citations import strip_markers

_EM_DASH = re.compile(r"—|\s--\s")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'\u2019-]*|[^\sA-Za-z0-9]")


def _counts(text: str) -> dict[str, int]:
    return {
        "emoji": len(_EMOJI.findall(text)),
        "hashtags": len(_HASHTAG.findall(text)),
        "em_dashes": len(_EM_DASH.findall(text)),
        "exclamations": text.count("!"),
    }


def _norm_phrase(tokens: list[str]) -> str:
    return " ".join(t.lower() for t in tokens if re.match(r"[A-Za-z0-9]", t))


def summarise(before: str, after: str) -> dict[str, Any]:
    """What changed from `before` to `after`: counts, length and short deleted or replaced passages."""
    before, after = strip_markers(before), strip_markers(after)
    a, b = _TOKEN.findall(before), _TOKEN.findall(after)
    deleted: list[str] = []
    replaced: list[list[str]] = []
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        old_words, new_words = _norm_phrase(a[i1:i2]).split(), _norm_phrase(b[j1:j2]).split()
        # A replacement that only re-capitalises its neighbours ("Here's the thing: it" -> "It") is a deletion of
        # the words that differ, so trim the words both sides share at either end.
        while old_words and new_words and old_words[0] == new_words[0]:
            old_words, new_words = old_words[1:], new_words[1:]
        while old_words and new_words and old_words[-1] == new_words[-1]:
            old_words, new_words = old_words[:-1], new_words[:-1]
        old, new = " ".join(old_words), " ".join(new_words)
        if op == "equal" or not 1 <= len(old_words) <= 8:
            continue
        if not new_words:
            deleted.append(old)
        elif len(new_words) <= 12:
            replaced.append([old, new])
    cb, ca = _counts(before), _counts(after)
    return {
        "words_before": len(words(before)),
        "words_after": len(words(after)),
        "before": cb,
        "after": ca,
        "deleted": deleted[:30],
        "replaced": replaced[:30],
        "similarity": round(matcher.ratio(), 3),
    }


@dataclass
class Proposal:
    pattern_key: str
    title: str
    description: str
    preference_kind: str
    preference_value: str
    occurrences: int
    eligible: int
    drafts: list[str] = field(default_factory=list)


FORMATTING_RULES = {
    "emoji": ("no_emoji", "Do not use emoji.", "emoji"),
    "hashtags": ("no_hashtags", "Do not add hashtags.", "hashtags"),
    "em_dashes": ("no_em_dashes", "Avoid em dashes; use commas, colons or full stops.", "em dashes"),
    "exclamations": ("no_exclamations", "Avoid exclamation marks.", "exclamation marks"),
}


def detect(edits: list[tuple[str, dict[str, Any]]], *, min_occurrences: int, min_share: float) -> list[Proposal]:
    """`edits` are (draft_id, edit summary), newest first, one per draft."""
    out: list[Proposal] = []
    for feature, (key, rule, label) in FORMATTING_RULES.items():
        eligible = [d for d, e in edits if e["before"].get(feature, 0) > 0]
        removed = [d for d, e in edits if e["before"].get(feature, 0) > 0 and e["after"].get(feature, 0) == 0]
        if len(removed) >= min_occurrences and len(removed) / max(1, len(eligible)) >= min_share:
            out.append(
                Proposal(
                    pattern_key=f"formatting:{key}",
                    title=rule,
                    description=(
                        f"You removed all {label} from {len(removed)} of the {len(eligible)} recent drafts that had "
                        "them. Add this as a formatting rule so new drafts leave them out?"
                    ),
                    preference_kind="formatting_rule",
                    preference_value=rule,
                    occurrences=len(removed),
                    eligible=len(eligible),
                    drafts=removed,
                )
            )
    shortened = [(d, e) for d, e in edits if e["words_before"] >= 40 and e["words_after"] <= 0.8 * e["words_before"]]
    sized = [(d, e) for d, e in edits if e["words_before"] >= 40]
    if len(shortened) >= min_occurrences and len(shortened) / max(1, len(sized)) >= min_share:
        target = int(round(statistics.median(e["words_after"] for _, e in shortened), -1))
        out.append(
            Proposal(
                pattern_key="length:shorter",
                title=f"Keep drafts to about {target} words.",
                description=(
                    f"You cut {len(shortened)} of your last {len(sized)} drafts by a fifth or more, to a median of "
                    f"about {target} words. Ask for shorter drafts from now on?"
                ),
                preference_kind="preference",
                preference_value=f"Keep drafts to about {target} words.",
                occurrences=len(shortened),
                eligible=len(sized),
                drafts=[d for d, _ in shortened],
            )
        )
    by_phrase: dict[str, set[str]] = {}
    for draft_id, e in edits:
        phrases = set(e.get("deleted") or []) | {old for old, _new in e.get("replaced") or []}
        for phrase in phrases:
            if len(phrase.split()) >= 2 and len(phrase) >= 6:
                by_phrase.setdefault(phrase, set()).add(draft_id)
    for phrase, drafts in sorted(by_phrase.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(drafts) >= min_occurrences:
            out.append(
                Proposal(
                    pattern_key=f"phrase:{phrase}"[:200],
                    title=f"Never use “{phrase}”.",
                    description=(
                        f"You deleted or replaced “{phrase}” in {len(drafts)} different drafts. Add it to the phrases "
                        "your drafts must never use?"
                    ),
                    preference_kind="banned_phrase",
                    preference_value=phrase,
                    occurrences=len(drafts),
                    eligible=len(edits),
                    drafts=sorted(drafts),
                )
            )
    return out
