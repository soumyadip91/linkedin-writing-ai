"""Writing DNA deterministic core: quote masking, evidence location, stylometry, aggregation, brief."""

from __future__ import annotations

import uuid

import pytest

from app.domain.dna import quotes
from app.domain.dna.aggregate import (
    classify_continuous,
    classify_presence,
    deterministic_observations,
    eta_squared,
    recurring_expressions,
    stats,
)
from app.domain.dna.analysis import (
    SampleAnalysis,
    classify_llm,
    error_observation,
    validate_sample_analysis,
    validate_synthesis,
)
from app.domain.dna.brief import Preference, compile_brief, effective
from app.domain.dna.pipeline import banned_phrase_hits, build_inputs, verify_evidence
from app.domain.dna.stylometry import analyse, closing_type, mtld, opening_type, sentences_of
from app.domain.dna.text import Span, locate, masked_text, normalize, own_text
from app.domain.dna.types import Observation, SampleInput
from app.models.dna import WritingExample


def sample(body: str, content_type: str = "linkedin_post", label: str = "S1") -> SampleInput:
    spans = quotes.detect(body)
    own = own_text(body, spans)
    return SampleInput(
        id=uuid.uuid4(),
        title="t",
        body=body,
        spans=spans,
        content_type=content_type,
        topic=None,
        written_at=None,
        own=own,
        features=analyse(own),
        label=label,
    )


# ------------------------------------------------------------------------------------- text + evidence


def test_normalize_unifies_quotes_dashes_space_and_case() -> None:
    assert normalize("It\u2019s  “Great” — really…") == 'it\'s "great" - really...'


def test_locate_maps_back_to_original_offsets() -> None:
    body = "First line.\n\nI don\u2019t believe in   overnight success — ever."
    found = locate(body, "i don't believe in overnight success - ever")
    assert found is not None
    start, end = found
    assert body[start:end] == "I don\u2019t believe in   overnight success — ever"


def test_locate_rejects_short_invented_and_excluded_quotes() -> None:
    body = 'My view: "the best teams ship small changes every single day" is right.'
    assert locate(body, "My view") is None  # too short to prove anything
    assert locate(body, "the worst teams never ship anything at all") is None  # not in the text
    spans = quotes.detect(body)
    assert locate(body, "the best teams ship small changes", spans) is None  # someone else's words
    assert locate(body, "the best teams ship small changes") is not None


def test_quote_detection_finds_blockquotes_quotations_attributions_and_reposts() -> None:
    body = (
        "My take on leadership.\n\n"
        "> Culture eats strategy for breakfast, every single time.\n"
        "— Peter Drucker\n\n"
        'He told me "you will never build a company by waiting for permission" and he was right.\n\n'
        'Call it "alignment" if you like.\n\n'
        "Reposted from Jane Doe\n\n"
        "This whole paragraph is Jane's words.\nStill Jane.\n\n"
        "Back to me."
    )
    spans = quotes.detect(body)
    kinds = {s.kind for s in spans}
    assert {"blockquote", "quotation", "repost"} <= kinds
    covered = "".join(body[s.start : s.end] for s in spans)
    assert "Peter Drucker" in covered
    assert "Culture eats strategy" in covered
    assert "never build a company" in covered
    assert "Jane's words" in covered and "Still Jane" in covered
    assert '"alignment"' not in covered  # two-word scare quotes are the author's style
    own = own_text(body, spans)
    assert "Back to me." in own and "Culture" not in own and "Jane's words" not in own
    masked = masked_text(body, spans)
    assert masked.count("[quoted text removed]") >= 3


def test_spans_are_merged() -> None:
    merged = quotes.merge([Span(0, 10, "a"), Span(5, 20, "b"), Span(30, 40, "c")])
    assert [(s.start, s.end) for s in merged] == [(0, 20), (30, 40)]


# ------------------------------------------------------------------------------------------- stylometry


def test_mtld_is_undefined_for_short_text_and_higher_for_varied_text() -> None:
    assert mtld(["a"] * 10) is None
    repetitive = ["the", "cat", "sat"] * 40
    varied = [f"w{i}" for i in range(120)]
    low, high = mtld(repetitive), mtld(varied)
    assert low is not None and high is not None and high > low


def test_sentences_split_on_line_breaks_and_stops() -> None:
    text = "Hot take\nNobody reads long posts. Except they do!\n\nWhy?"
    assert sentences_of(text) == ["Hot take", "Nobody reads long posts.", "Except they do!", "Why?"]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Why do great teams still miss deadlines?", "question"),
        ("73% of founders get this wrong.", "number"),
        ("Last year I almost quit my job.", "story"),
        ("“Move fast” is bad advice.", "quote"),
        ("Strategy is a set of choices.", "statement"),
    ],
)
def test_opening_type(line: str, expected: str) -> None:
    assert opening_type(line) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("What do you think?", "cta"),
        ("Would you do the same?", "question"),
        ("Clarity beats cleverness.", "aphorism"),
        ("I learned that the hard way and I still think about it every week.", "statement"),
    ],
)
def test_closing_type(line: str, expected: str) -> None:
    assert closing_type(line) == expected


def test_formatting_features_and_exemplars() -> None:
    text = (
        "I've shipped 40 products \U0001f680\n\n"
        "Here's what nobody tells you — most fail.\n\n"
        "- Talk to users\n- Ship weekly\n- Measure outcomes\n\n"
        "What would you add?\n\n#product #startups"
    )
    f = analyse(text)
    m = f.metrics
    assert m["uses_emoji"] == 1.0 and m["uses_hashtags"] == 1.0 and m["hashtags_trailing"] == 1.0
    assert m["hashtags_inline"] == 0.0
    assert m["uses_lists"] == 1.0
    assert m["contraction_rate"] > 0 and m["em_dash_rate"] > 0
    assert f.categories["closing_type"] == "cta"
    assert "\U0001f680" in f.exemplars["emoji"]
    assert f.exemplars["lists"] == "- Talk to users"


# ------------------------------------------------------------------------------------------- aggregation


def test_classification_rules() -> None:
    assert classify_continuous(stats([10, 11, 10, 12, 11]), 0) == "consistent"
    assert classify_continuous(stats([10, 11, 10]), 0) == "uncertain"  # too few samples
    assert classify_continuous(stats([2, 20, 5, 30, 1]), 0) == "occasional"
    assert classify_continuous(stats([2, 20, 5, 30, 1]), 0.8) == "topic_specific"
    assert classify_presence(stats([0, 0, 0]), 0) == "consistent"  # unanimous absence over three
    assert classify_presence(stats([1, 1, 1, 1, 1]), 0) == "consistent"
    assert classify_presence(stats([1, 0, 0, 0, 0, 0, 0, 0]), 0) == "occasional"
    assert classify_presence(stats([1, 1, 0, 0, 1, 0]), 0) == "occasional"


def test_eta_squared_needs_two_groups_of_two() -> None:
    eta, means = eta_squared([1, 1, 9, 9], ["a", "a", "b", "b"])
    assert eta == pytest.approx(1.0) and means == {"a": 1, "b": 9}
    assert eta_squared([1, 9, 9], ["a", "b", "b"])[0] == 0.0


def test_topic_specific_emoji_shows_in_posts_not_articles() -> None:
    posts = [
        sample(f"Big lesson number {i} \U0001f525 from this week at work.\n\nKeep shipping.", "linkedin_post")
        for i in range(3)
    ]
    articles = [
        sample(
            f"In this article number {i} I examine pricing models in detail and explain trade-offs.", "linkedin_article"
        )
        for i in range(3)
    ]
    obs = {o.key: o for o in deterministic_observations(posts + articles)}
    emoji = obs["formatting.emoji"]
    assert emoji.classification == "topic_specific"
    assert emoji.applies_to == ["linkedin_post"]
    assert "LinkedIn posts" in emoji.statement
    assert all(e["kind"] == "quote" for e in emoji.evidence)


def test_recurring_expressions_need_several_samples() -> None:
    samples = [
        sample(f"Here's the thing about hiring number {i}: speed matters. Plain and simple, really.") for i in range(4)
    ]
    found = dict(recurring_expressions(samples))
    assert found.get("plain and simple") == 4
    assert not any(p in found for p in ("the", "about"))


def test_deterministic_evidence_is_always_valid_own_text() -> None:
    body = (
        "Short lines work.\n\n> A quoted line from a famous author that is long enough.\n\n"
        "I'm sure of it. You will be too!"
    )
    samples = [sample(body + f"\n\nVariant {i}.") for i in range(5)]
    observations = deterministic_observations(samples)
    kept, removed = verify_evidence(observations, samples)
    assert removed == 0 and len(kept) == len(observations)
    for o in kept:
        for e in o.evidence:
            if e["kind"] == "quote":
                s = next(x for x in samples if str(x.id) == e["example_id"])
                assert s.body[e["char_start"] : e["char_end"]] == e["quote"]
                assert "famous author" not in e["quote"]


# ---------------------------------------------------------------------------------------- LLM validation


def test_sample_analysis_keeps_only_verbatim_own_quotes() -> None:
    s = sample('I always start with the uncomfortable truth.\n\n"Someone else said this long line of wisdom here."')
    data = {
        "observations": [
            {"key": "hooks", "statement": "Opens bluntly.", "quote": "I always start with the uncomfortable truth."},
            {"key": "tone", "statement": "Direct.", "quote": "I never start with comfortable lies."},  # invented
            {"key": "voice", "statement": "x", "quote": "Someone else said this long line of wisdom"},  # quoted
            {"key": "not_a_key", "statement": "x", "quote": "I always start with the uncomfortable truth."},
        ],
        "positions": [],
        "likely_errors": [{"text": "teh", "suggestion": "the"}],
    }
    result = validate_sample_analysis(s, data)
    assert [o["key"] for o in result.observations] == ["hooks"]
    assert result.evidence_total == 4 and result.evidence_valid == 1
    assert result.likely_errors == []  # "teh" is not in the sample


def test_synthesis_support_and_classification_are_computed_in_code() -> None:
    samples = [sample(f"I start every post with a blunt claim, number {i}.", label=f"S{i + 1}") for i in range(5)]
    analyses = {}
    for s in samples:
        quote = s.body[:-1]
        analyses[s.label] = SampleAnalysis(
            observations=[{"key": "hooks", "statement": "Blunt.", "evidence": s.evidence(quote)}]
        )
    data = {
        "observations": [
            {
                "key": "hooks",
                "statement": "Opens with a blunt claim.",
                "evidence": [
                    {"sample": "S1", "quote": samples[0].body[:-1]},
                    {"sample": "S2", "quote": "A quote that is not in sample two at all"},
                ],
                "supporting_samples": ["S1", "S2", "S3", "S4", "S5", "S99"],
                "applies_to": [],
            },
            {
                "key": "humour",
                "statement": "Funny.",
                "evidence": [{"sample": "S1", "quote": "completely invented joke line here"}],
                "supporting_samples": ["S1"],
                "applies_to": [],
            },
        ]
    }
    out = validate_synthesis(data, samples, analyses)
    assert [o.key for o in out.observations] == ["editorial.hooks"]
    hooks = out.observations[0]
    assert hooks.support_count == 5 and hooks.classification == "consistent"
    assert len(hooks.evidence) == 1
    assert out.dropped == 1 and out.evidence_total == 3 and out.evidence_valid == 1


def test_llm_classification() -> None:
    assert classify_llm(5, 5, [], {"linkedin_post"}, {"linkedin_post"}) == "consistent"
    assert classify_llm(2, 3, [], set(), {"a"}) == "uncertain"
    assert classify_llm(1, 8, [], set(), {"a"}) == "occasional"
    assert classify_llm(3, 8, ["newsletter"], {"newsletter"}, {"newsletter", "linkedin_post"}) == "topic_specific"


def test_error_observation_lists_slips() -> None:
    s = sample("I recieve lots of messages every single day about this topic.")
    analyses = {
        "S1": SampleAnalysis(
            likely_errors=[{"text": "recieve", "suggestion": "receive", "evidence": s.evidence("recieve", min_chars=3)}]
        )
    }
    obs = error_observation([s], analyses)
    assert obs is not None and obs.classification == "likely_error"
    assert '"recieve"' in obs.statement


# ------------------------------------------------------------------------------------------------ brief


def _obs(key: str, layer: str, classification: str, confidence: str, statement: str) -> dict[str, object]:
    return {
        "id": uuid.uuid4(),
        "layer": layer,
        "key": key,
        "statement": statement,
        "classification": classification,
        "confidence": confidence,
        "support_count": 5,
        "sample_count": 6,
        "source": "llm",
        "evidence": [],
        "metrics": None,
        "applies_to": [],
    }


def test_effective_profile_applies_overrides_and_status_rules() -> None:
    observations = [
        _obs("stylistic.tone", "stylistic", "consistent", "high", "Warm and direct."),
        _obs("editorial.hooks", "editorial", "consistent", "medium", "Opens with a question."),
        _obs("formatting.emoji", "formatting", "consistent", "high", "Uses emoji in every sample."),
        _obs("stylistic.humour", "stylistic", "uncertain", "low", "Dry humour."),
    ]
    overrides = {
        "formatting.emoji": {"action": "reject", "edited_statement": None, "reason": "I stopped"},
        "editorial.hooks": {"action": "edit", "edited_statement": "Opens with a bold claim.", "reason": None},
    }
    prefs = [Preference(id="p1", kind="banned_phrase", value="game-changer", source="explicit", active=True)]

    provisional = effective("provisional", observations, overrides, prefs)
    by_key = {o.key: o for o in provisional.observations}
    assert by_key["stylistic.tone"].applied
    assert by_key["editorial.hooks"].applied and by_key["editorial.hooks"].statement == "Opens with a bold claim."
    assert not by_key["formatting.emoji"].applied and by_key["formatting.emoji"].not_applied_reason == "rejected"
    assert by_key["stylistic.humour"].not_applied_reason == "uncertain"

    brief = compile_brief(provisional)
    assert '"game-changer"' in brief.text and "Opens with a bold claim." in brief.text
    assert "emoji" not in brief.text and "Dry humour" not in brief.text
    assert brief.applied_keys[0] == "preference:p1"

    observations[1]["confidence"] = "medium"
    no_override = effective("provisional", observations, {}, [])
    assert not {o.key: o for o in no_override.observations}["editorial.hooks"].applied

    assert compile_brief(effective("insufficient", observations, {}, prefs)).text == ""


def test_brief_respects_budget_but_keeps_hard_constraints() -> None:
    observations = [
        _obs(f"stylistic.k{i}", "stylistic", "consistent", "high", "A long statement about voice " * 6)
        for i in range(40)
    ]
    prefs = [
        Preference(id=f"p{i}", kind="banned_phrase", value=f"phrase {i}", source="explicit", active=True)
        for i in range(5)
    ]
    brief = compile_brief(effective("established", observations, {}, prefs), budget=300)
    assert all(f"phrase {i}" in brief.text for i in range(5))
    assert brief.omitted_keys and brief.token_estimate <= 300 + 60


def test_banned_phrase_hits_respect_word_boundaries() -> None:
    assert banned_phrase_hits("This is a Game-Changer, honestly.", ["game-changer", "unlock"]) == ["game-changer"]
    assert banned_phrase_hits("Unlocking value", ["unlock"]) == []


def test_build_inputs_labels_samples() -> None:
    examples = [
        WritingExample(
            id=uuid.uuid4(),
            title="a",
            body="Some words written by me today about work.",
            quote_spans=[],
            content_type="linkedin_post",
            authorship="me",
        ),
        WritingExample(
            id=uuid.uuid4(),
            title="b",
            body="Other words written by me today about life.",
            quote_spans=[],
            content_type="newsletter",
            authorship="me",
        ),
    ]
    inputs = build_inputs(examples)
    assert [i.label for i in inputs] == ["S1", "S2"]
    assert isinstance(inputs[0].features.metrics["word_count"], float)


def test_verify_evidence_drops_tampered_items() -> None:
    s = sample("I write short sentences. They land hard.")
    good = s.evidence("I write short sentences.")
    assert good is not None
    tampered = {**good, "quote": "I write long sentences."}
    obs = Observation(
        layer="stylistic",
        key="stylistic.tone",
        statement="x",
        classification="consistent",
        confidence="high",
        support_count=1,
        sample_count=1,
        source="llm",
        evidence=[good, tampered],
    )
    kept, removed = verify_evidence([obs], [s])
    assert removed == 1 and kept[0].evidence == [good]


def test_varying_rate_is_supported_by_the_samples_that_show_it() -> None:
    with_colon = [
        sample(f"Here is lesson {i}: ownership beats process when teams grow quickly.", label=f"C{i}") for i in range(3)
    ]
    without = [
        sample(f"Lesson {i} is simple and ownership beats process when teams grow.", label=f"N{i}") for i in range(3)
    ]
    colon = {o.key: o for o in deterministic_observations(with_colon + without)}["formatting.colon"]
    assert colon.classification != "consistent"
    assert colon.support_count == 3
    assert colon.sample_count == 6
