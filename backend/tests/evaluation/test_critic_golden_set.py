"""Critic validation (docs/INTELLIGENCE.md §9.6): the deterministic layers must catch every seeded defect and raise
nothing against clean, well-sourced writing. The model critic is not measured here: that needs a real model and is
run with `scripts/blind_compare.py`-style human review, as the phase report states."""

from __future__ import annotations

import json
from pathlib import Path

from app.domain.evaluation import claims, detectors, voice

GOLDEN = json.loads((Path(__file__).parent / "golden_set.json").read_text())
SOURCES = {m: claims.SourceText(m, text, True) for m, text in GOLDEN["sources"].items()}


def _types(text: str) -> set[str]:
    found = detectors.run_all(text, banned=GOLDEN["banned"], output_format={}, content_type="linkedin_post")
    found += claims.check(text, SOURCES)
    _summary, voice_found = voice.check(text, GOLDEN["voice_profile"], set())
    return {f.type for f in found + voice_found if f.counts_against}


def test_every_seeded_defect_is_caught() -> None:
    missed = {
        case["id"]: case["expect"] for case in GOLDEN["defects"] if not set(case["expect"]) <= _types(case["text"])
    }
    recall = 1 - len(missed) / len(GOLDEN["defects"])
    assert recall == 1.0, f"missed: {missed}"


def test_clean_writing_raises_no_false_positives() -> None:
    noisy = {case["id"]: sorted(_types(case["text"])) for case in GOLDEN["clean"]}
    noisy = {k: v for k, v in noisy.items() if v}
    assert noisy == {}
