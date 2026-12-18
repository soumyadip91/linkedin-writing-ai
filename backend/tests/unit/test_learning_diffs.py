"""Learning from edits: what an edit changed, and which repeated changes become proposals."""

from __future__ import annotations

from app.domain.learning import diffs

BASE = (
    "Founder content works 🚀 because buyers trust people. Here's the thing: it compounds — every week. "
    "Post on Tuesday, reply to every comment, and keep the call to action small! #b2b #founders"
)
EDITED = (
    "Founder content works because buyers trust people. It compounds every week. Post on Tuesday and reply to comments."
)


def test_summarise_counts_formatting_and_deleted_phrases() -> None:
    s = diffs.summarise(BASE, EDITED)
    assert s["before"]["emoji"] == 1 and s["after"]["emoji"] == 0
    assert s["before"]["hashtags"] == 2 and s["after"]["hashtags"] == 0
    assert s["before"]["exclamations"] == 1 and s["after"]["exclamations"] == 0
    assert s["words_after"] < s["words_before"]
    assert any("here's the thing" in d for d in s["deleted"] + [old for old, _ in s["replaced"]])


def test_summarise_ignores_citation_markers() -> None:
    s = diffs.summarise("Buyers read first [C1].", "Buyers read first.")
    assert s["deleted"] == [] and s["similarity"] == 1.0


def _edit(before: str, after: str) -> dict:
    return diffs.summarise(before, after)


def test_repeated_removals_become_proposals_and_one_off_does_not() -> None:
    edits = [(f"d{n}", _edit(BASE, EDITED)) for n in range(3)]
    keys = {p.pattern_key for p in diffs.detect(edits, min_occurrences=3, min_share=0.6)}
    assert {"formatting:no_emoji", "formatting:no_hashtags", "formatting:no_exclamations"} <= keys
    assert "phrase:here's the thing" in keys
    assert diffs.detect(edits[:2], min_occurrences=3, min_share=0.6) == []


def test_share_threshold_prevents_proposals_from_mixed_behaviour() -> None:
    kept = _edit(BASE, BASE.replace("Post on Tuesday", "Post on Wednesday"))
    edits = [(f"d{n}", _edit(BASE, EDITED)) for n in range(3)] + [(f"k{n}", kept) for n in range(3)]
    keys = {p.pattern_key for p in diffs.detect(edits, min_occurrences=3, min_share=0.6)}
    assert "formatting:no_emoji" not in keys  # removed in 3 of 6 drafts that had emoji: 50% < 60%


def test_shortening_pattern_proposes_a_length_preference() -> None:
    long = " ".join(f"word{n}" for n in range(100))
    short = " ".join(f"word{n}" for n in range(60))
    edits = [(f"d{n}", _edit(long, short)) for n in range(3)]
    found = {p.pattern_key: p for p in diffs.detect(edits, min_occurrences=3, min_share=0.6)}
    assert "length:shorter" in found
    assert found["length:shorter"].preference_value == "Keep drafts to about 60 words."
