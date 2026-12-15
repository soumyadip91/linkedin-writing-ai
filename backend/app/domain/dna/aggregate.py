"""Cross-sample aggregation of stylometry and the deterministic (measured) observations.

Classification rules (docs/INTELLIGENCE.md §5.2, thresholds below are configuration-free constants that are
documented in the Phase 3 report):

- continuous features: coefficient of variation ≤ 0.35 → `consistent`; otherwise `topic_specific` when content
  type explains ≥ 50% of the variance (η², needs two types with two samples each), else `occasional`;
- presence features: present in ≥ 80% or in none of the samples → `consistent`; present in < 30% →
  `occasional`; in between → `topic_specific` (when explained by content type) or `occasional`;
- a `consistent` reading needs ≥ 5 samples, or a unanimous presence/absence across ≥ 3; otherwise `uncertain`.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.domain.dna.stylometry import FUNCTION_WORDS, sentences_of
from app.domain.dna.text import words
from app.domain.dna.types import Observation, SampleInput

CV_CONSISTENT = 0.35
PRESENCE_HIGH = 0.8
PRESENCE_OCCASIONAL = 0.3
ETA_TOPIC = 0.5
MIN_CONSISTENT_SAMPLES = 5
MIN_UNANIMOUS_SAMPLES = 3
MAX_EVIDENCE = 3

CONTENT_TYPE_LABELS = {
    "linkedin_post": "LinkedIn posts",
    "linkedin_article": "LinkedIn articles",
    "newsletter": "newsletters",
    "blog_post": "blog posts",
    "email": "emails",
    "other": "other writing",
}


@dataclass(frozen=True)
class Stats:
    values: list[float]
    mean: float
    median: float
    std: float
    cv: float
    presence: float
    minimum: float
    maximum: float

    @property
    def n(self) -> int:
        return len(self.values)

    def as_dict(self) -> dict[str, float]:
        return {
            "mean": round(self.mean, 3),
            "median": round(self.median, 3),
            "std": round(self.std, 3),
            "cv": round(self.cv, 3) if math.isfinite(self.cv) else -1.0,
            "presence": round(self.presence, 3),
            "min": round(self.minimum, 3),
            "max": round(self.maximum, 3),
        }


def stats(values: list[float]) -> Stats:
    mean = statistics.fmean(values)
    std = statistics.pstdev(values) if len(values) > 1 else 0.0
    cv = std / mean if mean > 0 else (0.0 if std == 0 else math.inf)
    return Stats(
        values=values,
        mean=mean,
        median=float(statistics.median(values)),
        std=std,
        cv=cv,
        presence=sum(1 for v in values if v > 0) / len(values),
        minimum=min(values),
        maximum=max(values),
    )


def eta_squared(values: list[float], groups: list[str]) -> tuple[float, dict[str, float]]:
    """Share of variance explained by group membership, and each eligible group's mean.

    Only groups with at least two samples count, and at least two such groups are needed; otherwise 0.
    """
    by_group: dict[str, list[float]] = {}
    for value, group in zip(values, groups, strict=True):
        by_group.setdefault(group, []).append(value)
    eligible = {g: v for g, v in by_group.items() if len(v) >= 2}
    if len(eligible) < 2:
        return 0.0, {}
    pooled = [v for vs in eligible.values() for v in vs]
    grand = statistics.fmean(pooled)
    total = sum((v - grand) ** 2 for v in pooled)
    if total == 0:
        return 0.0, {}
    between = sum(len(vs) * (statistics.fmean(vs) - grand) ** 2 for vs in eligible.values())
    return between / total, {g: statistics.fmean(vs) for g, vs in eligible.items()}


def _consistent_or_uncertain(n: int, unanimous: bool) -> str:
    if n >= MIN_CONSISTENT_SAMPLES or (unanimous and n >= MIN_UNANIMOUS_SAMPLES):
        return "consistent"
    return "uncertain"


def classify_continuous(s: Stats, eta: float) -> str:
    if s.cv <= CV_CONSISTENT:
        return _consistent_or_uncertain(s.n, unanimous=False)
    return "topic_specific" if eta >= ETA_TOPIC else "occasional"


def classify_presence(s: Stats, eta: float) -> str:
    if s.presence >= PRESENCE_HIGH or s.presence == 0:
        return _consistent_or_uncertain(s.n, unanimous=s.presence in (0.0, 1.0))
    if s.presence < PRESENCE_OCCASIONAL:
        return "occasional"
    return "topic_specific" if eta >= ETA_TOPIC else "occasional"


def confidence_for(classification: str, n: int, *, strong: bool) -> str:
    if classification == "consistent":
        if n >= 8 or (n >= MIN_CONSISTENT_SAMPLES and strong):
            return "high"
        return "medium"
    if classification == "topic_specific":
        return "medium" if n >= 6 else "low"
    if classification in ("occasional", "likely_error"):
        return "medium" if n >= 8 else "low"
    return "low"


# ------------------------------------------------------------------------------------------- feature specs


def _fmt(value: float, digits: int = 1) -> str:
    text = f"{value:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _of(count: int, n: int) -> str:
    return f"{count} of {n} samples"


@dataclass(frozen=True)
class Feature:
    key: str
    layer: str
    metric: str
    kind: str  # continuous | presence
    exemplar: str | None
    describe: Callable[[Stats, int], str]


def _sentence_length(s: Stats, n: int) -> str:
    size = "short" if s.median <= 12 else "medium-length" if s.median <= 20 else "long"
    return f"Sentences are {size}: a median of {_fmt(s.median, 0)} words per sentence across samples."


def _readability(s: Stats, n: int) -> str:
    level = "plain" if s.mean <= 8 else "moderately complex" if s.mean <= 12 else "dense"
    return f"Reading level is {level}: Flesch-Kincaid grade {_fmt(s.mean)} on average."


def _lexical(s: Stats, n: int) -> str:
    level = "plain and repetitive" if s.mean < 60 else "moderately varied" if s.mean <= 90 else "highly varied"
    return f"Vocabulary is {level} (MTLD {_fmt(s.mean, 0)})."


def _rate_statement(subject: str, often: float, sometimes: float) -> Callable[[Stats, int], str]:
    def describe(s: Stats, n: int) -> str:
        if s.presence == 0:
            return f"Never uses {subject}."
        if s.mean >= often:
            return f"Uses {subject} often: {_fmt(s.mean)} per 100 words on average."
        if s.mean >= sometimes:
            return f"Uses {subject} moderately: {_fmt(s.mean)} per 100 words on average."
        return f"Rarely uses {subject}: {_fmt(s.mean, 2)} per 100 words on average."

    return describe


def _share_statement(subject: str) -> Callable[[Stats, int], str]:
    def describe(s: Stats, n: int) -> str:
        pct = round(100 * s.mean)
        if pct == 0:
            return f"Almost never uses {subject}."
        return f"About {pct}% of sentences use {subject}."

    return describe


def _presence_statement(subject: str, *, verb: str = "Uses") -> Callable[[Stats, int], str]:
    def describe(s: Stats, n: int) -> str:
        present = round(s.presence * n)
        if present == 0:
            return f"Never {verb.lower()} {subject}."
        if present == n:
            return f"{verb} {subject} in every sample."
        return f"{verb} {subject} in {_of(present, n)}."

    return describe


def _post_length(s: Stats, n: int) -> str:
    return f"Pieces run {_fmt(s.minimum, 0)}-{_fmt(s.maximum, 0)} words, with a median of {_fmt(s.median, 0)} words."


def _paragraph_length(s: Stats, n: int) -> str:
    size = "very short" if s.median <= 15 else "short" if s.median <= 35 else "full"
    return f"Paragraphs are {size}: a median of {_fmt(s.median, 0)} words per paragraph."


def _single_lines(s: Stats, n: int) -> str:
    return f"About {round(100 * s.mean)}% of paragraphs are a single sentence."


def _line_breaks(s: Stats, n: int) -> str:
    density = "airy, with frequent line breaks" if s.mean >= 8 else "moderate" if s.mean >= 3 else "dense"
    return f"Layout is {density}: {_fmt(s.mean)} line breaks per 100 words."


FEATURES: tuple[Feature, ...] = (
    Feature(
        "linguistic.sentence_length",
        "linguistic",
        "sentence_length_median",
        "continuous",
        "sentence_length",
        _sentence_length,
    ),
    Feature("linguistic.readability", "linguistic", "flesch_kincaid_grade", "continuous", None, _readability),
    Feature("linguistic.lexical_diversity", "linguistic", "mtld", "continuous", None, _lexical),
    Feature(
        "linguistic.contractions",
        "linguistic",
        "contraction_rate",
        "continuous",
        "contractions",
        _rate_statement("contractions", 1.5, 0.4),
    ),
    Feature(
        "linguistic.first_person",
        "linguistic",
        "first_person_singular_rate",
        "continuous",
        "first_person",
        _rate_statement("the first person singular (I, me, my)", 3.0, 1.0),
    ),
    Feature(
        "linguistic.direct_address",
        "linguistic",
        "second_person_rate",
        "continuous",
        "direct_address",
        _rate_statement("direct address (you, your)", 2.5, 0.8),
    ),
    Feature(
        "linguistic.passive_voice",
        "linguistic",
        "passive_sentence_share",
        "continuous",
        "passive_voice",
        _share_statement("the passive voice"),
    ),
    Feature(
        "linguistic.questions",
        "linguistic",
        "question_sentence_share",
        "continuous",
        "questions",
        _share_statement("a question"),
    ),
    Feature("structural.length", "structural", "word_count", "continuous", None, _post_length),
    Feature(
        "structural.paragraph_length",
        "structural",
        "paragraph_length_median",
        "continuous",
        "single_sentence_paragraphs",
        _paragraph_length,
    ),
    Feature(
        "structural.single_sentence_paragraphs",
        "structural",
        "single_sentence_paragraph_share",
        "continuous",
        "single_sentence_paragraphs",
        _single_lines,
    ),
    Feature(
        "structural.lists",
        "structural",
        "uses_lists",
        "presence",
        "lists",
        _presence_statement("bulleted or numbered lists"),
    ),
    Feature(
        "structural.headings", "structural", "uses_headings", "presence", "headings", _presence_statement("headings")
    ),
    Feature("formatting.emoji", "formatting", "uses_emoji", "presence", "emoji", _presence_statement("emoji")),
    Feature(
        "formatting.hashtags", "formatting", "uses_hashtags", "presence", "hashtags", _presence_statement("hashtags")
    ),
    Feature("formatting.line_breaks", "formatting", "line_break_rate", "continuous", None, _line_breaks),
    Feature(
        "formatting.styled_text",
        "formatting",
        "uses_styled_text",
        "presence",
        "styled_text",
        _presence_statement("bold or Unicode-styled text"),
    ),
    Feature(
        "formatting.em_dash", "formatting", "em_dash_rate", "continuous", "em_dash", _rate_statement("dashes", 0.8, 0.2)
    ),
    Feature(
        "formatting.exclamation",
        "formatting",
        "exclamation_rate",
        "continuous",
        "exclamation",
        _rate_statement("exclamation marks", 0.8, 0.2),
    ),
    Feature(
        "formatting.ellipsis",
        "formatting",
        "ellipsis_rate",
        "continuous",
        "ellipsis",
        _rate_statement("ellipses", 0.5, 0.1),
    ),
    Feature("formatting.colon", "formatting", "colon_rate", "continuous", "colon", _rate_statement("colons", 0.8, 0.2)),
)

CATEGORICAL = {
    "structural.opening_type": ("opening_type", "Opens with"),
    "structural.closing_type": ("closing_type", "Closes with"),
}
CATEGORY_LABELS = {
    "question": "a question",
    "number": "a number or statistic",
    "quote": "a quotation",
    "story": "a personal story",
    "statement": "a direct statement",
    "cta": "a call to action",
    "aphorism": "a short memorable line",
    "none": "no particular closing",
}


# -------------------------------------------------------------------------------------------- evidence


def _quote_evidence(samples: list[SampleInput], exemplar: str | None, order: list[int]) -> list[dict[str, Any]]:
    if exemplar is None:
        return []
    out: list[dict[str, Any]] = []
    for i in order:
        text = samples[i].features.exemplars.get(exemplar)
        if not text:
            continue
        item = samples[i].evidence(text, min_chars=4)
        if item is not None:
            out.append(item)
        if len(out) >= MAX_EVIDENCE:
            break
    return out


def _metric_evidence(samples: list[SampleInput], metric: str, order: list[int]) -> list[dict[str, Any]]:
    return [
        {
            "example_id": str(samples[i].id),
            "kind": "metric",
            "metric": metric,
            "value": samples[i].features.metrics.get(metric, 0.0),
        }
        for i in order[:MAX_EVIDENCE]
    ]


def _topic_suffix(groups: dict[str, float], kind: str) -> tuple[str, list[str]]:
    if not groups:
        return "", []
    top = max(groups.values())
    chosen = sorted(g for g, v in groups.items() if v == top or (kind == "presence" and v >= 0.5))
    labels = ", ".join(CONTENT_TYPE_LABELS.get(g, g) for g in chosen)
    return f" This shows mainly in {labels}.", chosen


def feature_observation(feature: Feature, samples: list[SampleInput]) -> Observation | None:
    present = [i for i, s in enumerate(samples) if feature.metric in s.features.metrics]
    if len(present) < 2:
        return None
    values = [samples[i].features.metrics[feature.metric] for i in present]
    s = stats(values)
    groups = [samples[i].content_type for i in present]
    eta, group_means = eta_squared(values, groups)
    if feature.kind == "presence":
        classification = classify_presence(s, eta)
        dominant_present = s.presence >= 0.5
        supporting = [i for i, v in zip(present, values, strict=True) if (v > 0) == dominant_present]
        strong = s.presence in (0.0, 1.0)
        order = [i for i in present if samples[i].features.metrics[feature.metric] > 0]
    else:
        classification = classify_continuous(s, eta)
        if classification == "consistent":
            tolerance = max(abs(s.median) * CV_CONSISTENT, 1.0 if s.median >= 1 else 0.05)
            supporting = [i for i, v in zip(present, values, strict=True) if abs(v - s.median) <= tolerance]
        else:
            # A varying habit is supported where it occurs at all; distance from a median that sits between
            # the samples with and without it would count none of them.
            supporting = [i for i, v in zip(present, values, strict=True) if v > 0]
        strong = s.cv <= 0.2
        order = sorted(present, key=lambda i: abs(samples[i].features.metrics[feature.metric] - s.median))
    statement = feature.describe(s, s.n)
    applies_to: list[str] = []
    if classification == "topic_specific":
        suffix, applies_to = _topic_suffix(group_means, feature.kind)
        statement += suffix
    evidence = _quote_evidence(samples, feature.exemplar, order)
    if not evidence:
        evidence = _metric_evidence(samples, feature.metric, supporting or present)
    return Observation(
        layer=feature.layer,
        key=feature.key,
        statement=statement,
        classification=classification,
        confidence=confidence_for(classification, s.n, strong=strong),
        support_count=len(supporting),
        sample_count=len(samples),
        source="stylometry",
        evidence=evidence,
        metrics={"metric": feature.metric, **s.as_dict(), "eta_squared": round(eta, 3)},
        applies_to=applies_to,
    )


def categorical_observation(key: str, samples: list[SampleInput]) -> Observation | None:
    field_name, lead = CATEGORICAL[key]
    if len(samples) < 2:
        return None
    labels = [s.features.categories.get(field_name, "statement") for s in samples]
    counts = Counter(labels)
    top, top_count = counts.most_common(1)[0]
    share = top_count / len(samples)
    n = len(samples)
    if share >= 0.6:
        classification = _consistent_or_uncertain(n, unanimous=share == 1.0)
        statement = f"{lead} {CATEGORY_LABELS[top]} in {_of(top_count, n)}."
    else:
        classification = "occasional"
        mix = ", ".join(f"{CATEGORY_LABELS[k]} ({v})" for k, v in counts.most_common())
        statement = f"{lead} a mix of approaches: {mix}."
    exemplar = "opening_type" if field_name == "opening_type" else "closing_type"
    order = [i for i, label in enumerate(labels) if label == top]
    evidence = _quote_evidence(samples, exemplar, order)
    if not evidence:
        return None
    return Observation(
        layer="structural",
        key=key,
        statement=statement,
        classification=classification,
        confidence=confidence_for(classification, n, strong=share == 1.0),
        support_count=top_count,
        sample_count=n,
        source="stylometry",
        evidence=evidence,
        metrics={"distribution": dict(counts)},
    )


# ---------------------------------------------------------------------------------- recurring expressions

_STOP = set(FUNCTION_WORDS) | {"s", "t", "it's", "i'm", "don't", "that's", "you're", "we're", "there", "here"}


def recurring_expressions(samples: list[SampleInput], limit: int = 8) -> list[tuple[str, int]]:
    """Word n-grams (2-4) that recur across samples: the writer's characteristic expressions."""
    n = len(samples)
    if n < 2:
        return []
    min_df = max(2, math.ceil(0.3 * n))
    df: Counter[tuple[str, ...]] = Counter()
    for sample in samples:
        grams: set[tuple[str, ...]] = set()
        # N-grams never cross a sentence boundary.
        for sentence in sentences_of(sample.own):
            tokens = [w.lower().replace("\u2019", "'") for w in words(sentence)]
            for size in (2, 3, 4):
                for i in range(len(tokens) - size + 1):
                    gram = tuple(tokens[i : i + size])
                    if gram[0] in _STOP or gram[-1] in _STOP:
                        continue
                    if all(t in _STOP or t.isdigit() for t in gram):
                        continue
                    grams.add(gram)
        df.update(grams)
    candidates = [(g, c) for g, c in df.items() if c >= min_df]
    # Drop n-grams contained in a longer candidate with the same document frequency.
    kept: list[tuple[tuple[str, ...], int]] = []
    for gram, count in sorted(candidates, key=lambda x: (-len(x[0]), -x[1])):
        joined = " ".join(gram)
        if any(count == c and f" {joined} " in f" {' '.join(g)} " for g, c in kept):
            continue
        kept.append((gram, count))
    kept.sort(key=lambda x: (-x[1], -len(x[0]), x[0]))
    return [(" ".join(g), c) for g, c in kept[:limit]]


def expressions_observation(samples: list[SampleInput]) -> Observation | None:
    found = recurring_expressions(samples)
    if not found:
        return None
    n = len(samples)
    evidence: list[dict[str, Any]] = []
    supporting: set[str] = set()
    for phrase, _ in found:
        pattern = re.compile(r"\b" + r"\W+".join(re.escape(p) for p in phrase.split()) + r"\b", re.I)
        for sample in samples:
            match = pattern.search(sample.own)
            if not match:
                continue
            supporting.add(str(sample.id))
            if len(evidence) < 5 and not any(e["example_id"] == str(sample.id) for e in evidence):
                item = sample.evidence(match.group(0), min_chars=4)
                if item is not None:
                    evidence.append(item)
    if not evidence:
        return None
    top_share = found[0][1] / n
    classification = "consistent" if top_share >= 0.5 and n >= MIN_CONSISTENT_SAMPLES else "occasional"
    listing = "; ".join(f'"{p}" ({_of(c, n)})' for p, c in found)
    return Observation(
        layer="linguistic",
        key="linguistic.recurring_expressions",
        statement=f"Recurring expressions: {listing}.",
        classification=classification,
        confidence=confidence_for(classification, n, strong=top_share >= 0.7),
        support_count=len(supporting),
        sample_count=n,
        source="stylometry",
        evidence=evidence,
        metrics={"expressions": [{"phrase": p, "samples": c} for p, c in found]},
    )


# ----------------------------------------------------------------------------------------------- summary


def summarise(samples: list[SampleInput]) -> dict[str, Any]:
    """The `stylometry` JSON stored on a version: per-feature statistics, distributions and per-sample values."""
    metric_names = sorted({m for s in samples for m in s.features.metrics})
    features: dict[str, Any] = {}
    for name in metric_names:
        values = [s.features.metrics[name] for s in samples if name in s.features.metrics]
        if values:
            features[name] = stats(values).as_dict()
    categories = {
        field_name: dict(Counter(s.features.categories.get(field_name, "statement") for s in samples))
        for field_name in ("opening_type", "closing_type")
    }
    function_words = {
        w: round(statistics.fmean(s.features.function_words.get(w, 0.0) for s in samples), 2) for w in FUNCTION_WORDS
    }
    return {
        "sample_count": len(samples),
        "features": features,
        "categories": categories,
        "function_words": function_words,
        "per_sample": {
            str(s.id): {"metrics": s.features.metrics, "categories": s.features.categories} for s in samples
        },
    }


def deterministic_observations(samples: list[SampleInput]) -> list[Observation]:
    out: list[Observation] = []
    for feature in FEATURES:
        obs = feature_observation(feature, samples)
        if obs is not None:
            out.append(obs)
    for key in CATEGORICAL:
        obs = categorical_observation(key, samples)
        if obs is not None:
            out.append(obs)
    expressions = expressions_observation(samples)
    if expressions is not None:
        out.append(expressions)
    return out
