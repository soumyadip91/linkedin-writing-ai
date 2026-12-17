"""Critic layers in isolation: detectors, claim check, voice check, critic parsing, refinement guard, scoring."""

from __future__ import annotations

import json

from app.domain.evaluation import claims, critic, detectors, refine, voice
from app.domain.evaluation.findings import Finding, locate, sentence_spans
from app.domain.evaluation.service import decide_status

RUBRIC = [
    {"key": "clarity", "name": "Clarity", "blocking": False},
    {"key": "evidence", "name": "Evidence", "blocking": True},
]


# ------------------------------------------------------------------------------------------- sentences


def test_sentence_spans_keep_decimals_and_citations_together() -> None:
    text = "Growth was 3.5% in 2024 [C1]. Then it slowed!\nNew line"
    spans = [text[s:e] for s, e in sentence_spans(text)]
    assert spans[0] == "Growth was 3.5% in 2024 [C1]."
    assert "Then it slowed!" in spans[1]
    assert spans[-1].strip() == "New line"


def test_locate_is_exact_then_case_and_space_insensitive() -> None:
    text = "People trust  people, and founders carry context."
    assert locate(text, "founders carry") == (text.index("founders"), text.index("founders") + len("founders carry"))
    assert locate(text, "people trust people") is not None
    assert locate(text, "not here at all") is None


# ------------------------------------------------------------------------------------------- detectors


def test_cliche_and_pattern_detection_with_spans() -> None:
    text = "Here's the thing: it's not just a tool, it's a mindset. Plain and simple."
    found = [f.with_excerpt(text) for f in detectors.cliches(text)]
    types = {f.type for f in found}
    assert {"ai_cliche", "ai_pattern"} <= types
    for f in found:
        assert f.span is not None
        assert f.excerpt


def test_banned_phrases_are_blocking_and_case_insensitive() -> None:
    found = detectors.banned_phrases("We must Move The Needle this year.", ["move the needle"])
    assert len(found) == 1
    assert found[0].blocking and found[0].severity == "high"


def test_formatting_limits() -> None:
    text = "Big news! " * 4 + " ".join(f"#tag{n}" for n in range(7))
    types = {f.type for f in detectors.formatting(text)}
    assert "hashtag_density" in types
    assert "exclamation_density" in types


def test_length_uses_output_format_with_tolerance() -> None:
    short = "One two three four five."
    spec = {"linkedin_post": {"min_words": 100, "max_words": 200}}
    found = detectors.length(short, spec, "linkedin_post")
    assert found and found[0].type == "length"
    ok = " ".join(["word"] * 150)
    assert detectors.length(ok, spec, "linkedin_post") == []
    assert detectors.length(" ".join(["word"] * 112), spec, "linkedin_post") == []  # within the 15% allowance
    assert detectors.length(short, spec, "newsletter") == []


def test_clean_professional_text_has_no_detector_findings() -> None:
    text = (
        "Last quarter our sales team stopped sending decks before the first call. "
        "Instead they sent one page that named the buyer's problem in the buyer's own words. "
        "Meetings got shorter, and the follow-up questions got sharper. "
        "I would rather lose a deal early than win a meeting nobody needed."
    )
    found = detectors.run_all(text, banned=[], output_format={}, content_type="linkedin_post")
    assert found == []


# ------------------------------------------------------------------------------------------- claim check


def test_uncited_statistic_is_a_blocking_unsupported_claim() -> None:
    found = claims.check("Founder posts get 73% more engagement than brand pages.", {})
    assert [f.type for f in found] == ["unsupported_claim"]
    assert found[0].blocking


def test_opinion_without_numbers_is_not_a_claim() -> None:
    assert claims.check("I think founders should post more often than brands do.", {}) == []


def test_citation_must_match_a_known_source_and_its_numbers() -> None:
    sources = {"C1": claims.SourceText("C1", "Buyers: 64% read vendor content before a call.", True)}
    assert claims.check("64% of buyers read vendor content first [C1].", sources) == []
    mismatch = claims.check("81% of buyers read vendor content first [C1].", sources)
    assert [f.type for f in mismatch] == ["citation_mismatch"]
    assert mismatch[0].blocking
    unknown = claims.check("64% of buyers read vendor content first [C9].", sources)
    assert [f.type for f in unknown] == ["unknown_citation"]


def test_unavailable_source_is_flagged() -> None:
    sources = {"R1": claims.SourceText("R1", "", False)}
    found = claims.check("Our launch doubled demo requests [R1].", sources)
    assert "source_unavailable" in {f.type for f in found}


# ------------------------------------------------------------------------------------------- voice


def _obs(metric: str, mean: float, std: float) -> dict:
    return {
        "key": f"stylometry.{metric}",
        "source": "stylometry",
        "classification": "consistent",
        "statement": f"Usual {metric}",
        "metrics": {"metric": metric, "mean": mean, "std": std},
    }


def test_voice_without_profile() -> None:
    summary, found = voice.check("Any text at all.", [], set())
    assert summary["status"] == "no_profile" and found == []


def test_voice_flags_drift_from_consistent_features_and_ignores_categorical() -> None:
    text = "Short. Very short. Tiny lines. Again here. One more."
    observations = [
        _obs("sentence_length_mean", 24.0, 2.0),
        {"key": "tone", "source": "llm", "classification": "consistent", "metrics": {}},
    ]
    summary, found = voice.check(text, observations, set())
    assert summary["status"] in ("consistent_with_minor_deviations", "drift")
    assert found and found[0].type == "voice_deviation"
    excluded_summary, excluded = voice.check(text, observations, {"stylometry.sentence_length_mean"})
    assert excluded_summary["status"] == "no_profile" and excluded == []


# ------------------------------------------------------------------------------------------- critic parse


def _critic_json(**over: object) -> str:
    data = {
        "overall_assessment": "Solid.",
        "strengths": ["Clear"],
        "weaknesses": [],
        "revision_status": "ready",
        "criteria": [
            {
                "criterion": "clarity",
                "verdict": "needs_work",
                "quotes": ["trust people", "missing quote"],
                "explanation": "Vague middle.",
                "direction": "Be concrete.",
            },
        ],
    }
    data.update(over)
    return json.dumps(data)


def test_critic_parse_locates_quotes_and_marks_unassessed() -> None:
    draft = "People trust people. Founders carry context."
    result = critic.parse(_critic_json(), draft, RUBRIC)
    assert result is not None
    clarity = next(f for f in result.findings if f.criterion_key == "clarity")
    assert clarity.span == (draft.index("trust people"), draft.index("trust people") + len("trust people"))
    assert result.unlocated_quotes == 1
    assert result.unassessed == ["evidence"]
    assert next(f for f in result.findings if f.criterion_key == "evidence").verdict == "not_assessed"


def test_critic_parse_rejects_bad_output_and_unknown_keys() -> None:
    assert critic.parse("not json", "x", RUBRIC) is None
    assert critic.parse(json.dumps({"criteria": "nope"}), "x", RUBRIC) is None
    result = critic.parse(
        _critic_json(
            criteria=[{"criterion": "invented", "verdict": "fail"}, {"criterion": "evidence", "verdict": "fail"}]
        ),
        "x",
        RUBRIC,
    )
    assert result is not None
    keys = {f.criterion_key for f in result.findings}
    assert "invented" not in keys
    evidence = next(f for f in result.findings if f.criterion_key == "evidence")
    assert evidence.blocking  # a fail on a blocking criterion blocks


def test_critic_cannot_relax_the_code_decision() -> None:
    blocking = [Finding(source="evidence", type="unsupported_claim", explanation="x", blocking=True, severity="high")]
    assert decide_status(blocking, "ready") == "revise_required"
    assert decide_status([], "revise_recommended") == "revise_recommended"
    assert decide_status([], None) == "ready"


# ------------------------------------------------------------------------------------------- refinement


DRAFT = "Most brands post from the wrong account. Here's the thing: people trust people. Move one budget line."


def _plan() -> refine.Plan:
    start = DRAFT.index("Here's the thing")
    f = Finding(
        source="detector",
        type="ai_cliche",
        explanation="Stock reveal.",
        severity="medium",
        verdict="needs_work",
        span=(start, start + len("Here's the thing")),
    )
    return refine.build_plan(DRAFT, [f])


def test_plan_expands_spans_to_sentences_and_skips_passes() -> None:
    plan = _plan()
    assert len(plan.issues) == 1
    s, e = plan.issues[0].region  # type: ignore[misc]
    assert DRAFT[s:e].startswith("Here's the thing")
    passing = Finding(source="rubric", type="criterion", explanation="ok", verdict="pass", severity="low")
    assert refine.build_plan(DRAFT, [passing]).issues == []


def test_targeted_edit_is_applied_and_bogus_edits_reported() -> None:
    raw = json.dumps(
        {
            "edits": [
                {"find": "Here's the thing: people", "replace": "People"},
                {"find": "not in the draft", "replace": "x"},
            ]
        }
    )
    out = refine.apply_edits(DRAFT, raw, _plan().regions, limit=0.05)
    assert out.accepted and out.applied == 1
    assert "Here's the thing" not in out.text
    assert out.rejected == [{"reason": "not_found", "find": "not in the draft"}]


def test_diff_guard_rejects_rewrites_of_untouched_text() -> None:
    raw = json.dumps(
        {
            "edits": [
                {
                    "find": "Most brands post from the wrong account.",
                    "replace": "Almost every brand I have ever worked with posts from the wrong account.",
                }
            ]
        }
    )
    out = refine.apply_edits(DRAFT, raw, _plan().regions, limit=0.05)
    assert not out.accepted and out.reason == "changed_too_much"
    assert out.text == DRAFT


def test_invalid_and_ambiguous_edits() -> None:
    assert refine.apply_edits(DRAFT, "nope", [], limit=0.05).reason == "invalid_output"
    amb = refine.apply_edits("a b a", json.dumps({"edits": [{"find": "a", "replace": "c"}]}), [], limit=1.0)
    assert not amb.accepted and amb.reason == "no_applicable_edits"


def test_score_orders_blocking_before_rubric_before_other() -> None:
    blocking = Finding(source="evidence", type="unsupported_claim", explanation="x", blocking=True, severity="high")
    weak = Finding(source="rubric", type="criterion", explanation="x", verdict="needs_work", severity="medium")
    cliche = Finding(source="detector", type="ai_cliche", explanation="x", verdict="needs_work", severity="medium")
    assert refine.score([blocking, weak, cliche]) == (1, 1, 1)
    assert refine.score([weak]) < refine.score([blocking])
