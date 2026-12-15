"""Deterministic per-sample stylometry (docs/INTELLIGENCE.md §5.2). Pure Python, no model calls.

Features are computed on the user's own text (quotes and reposts removed). Each sample yields:
- `metrics`: numeric features (rates are per 100 words unless the name says otherwise);
- `categories`: categorical features (opening and closing type);
- `function_words`: rate per 1,000 words for a fixed function-word list (used later by the critic's
  stylometric distance);
- `exemplars`: short verbatim excerpts that illustrate a feature, so observations can cite evidence.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Any

from app.domain.dna.text import words

FUNCTION_WORDS = [
    "the",
    "a",
    "an",
    "and",
    "but",
    "or",
    "so",
    "because",
    "if",
    "then",
    "that",
    "this",
    "these",
    "those",
    "it",
    "its",
    "of",
    "in",
    "on",
    "at",
    "to",
    "for",
    "with",
    "from",
    "by",
    "about",
    "as",
    "into",
    "than",
    "not",
    "no",
    "just",
    "very",
    "really",
    "actually",
    "also",
    "only",
    "even",
    "still",
    "more",
    "most",
    "can",
    "will",
    "would",
    "should",
    "could",
    "might",
    "must",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "have",
    "has",
    "had",
    "do",
    "does",
    "did",
    "you",
    "your",
    "we",
    "our",
    "they",
    "their",
    "i",
    "me",
    "my",
    "what",
    "why",
    "how",
    "when",
    "where",
    "who",
]

_SENTENCE_SPLIT = re.compile("(?<=[.!?…])[\"'”\u2019)\\]]*\\s+")
_PARAGRAPH_SPLIT = re.compile(r"\n[ \t]*\n+")
_LIST_ITEM = re.compile("^[ \t]*(?:[-*•▪▸►→➔➡✅✔☑\U0001f449]|\\d{1,2}[.)])[ \t️]+\\S")
_MD_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t]+\S")
_HASHTAG = re.compile(r"(?<![\w&])#[A-Za-z][\w]*")
_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿⬀-⯿←-⇿⌀-⏿〰〽㊗㊙]")
_STYLED = re.compile("[\U0001d400-\U0001d7ff]")
_MD_BOLD = re.compile(r"\*\*[^*\n]+\*\*|__[^_\n]+__")
_EM_DASH = re.compile("—|\u2013| - |--")
_ELLIPSIS = re.compile("…|\\.\\.\\.")
_CONTRACTION = re.compile(
    r"\b\w+(?:n['\u2019]t|['\u2019](?:re|ve|ll|m|d))\b|\b(?:it|that|what|there|here|he|she|let|who|where)['\u2019]s\b",
    re.I,
)
_PASSIVE = re.compile(
    r"\b(?:am|is|are|was|were|be|been|being|get|gets|got|gotten)\s+(?:\w+ly\s+)?"
    r"(?:\w+ed|\w+en|made|done|built|taken|given|seen|known|told|found|held|kept|left|paid|sent|written|run|"
    r"brought|bought|caught|taught|thought|sold|shown)\b",
    re.I,
)
_STORY_OPENING = re.compile(
    r"^(?:yesterday|last (?:week|month|year|night)|today|this (?:morning|week)|in \d{4}|when i\b|i was\b|"
    r"i remember|years ago|\d+ (?:years|months|weeks|days) ago|a few (?:years|months|weeks) ago|once\b|"
    r"back in\b|it was\b|my first\b)",
    re.I,
)
_CTA = re.compile(
    r"\b(?:comment|share|follow|dm me|message me|link in|sign up|subscribe|let me know|drop (?:a|your)|repost|"
    r"click|join|book a|register|what do you think|what would you|would you add|what(?:'s| is) your|thoughts\?|"
    r"agree\?|tell me)\b",
    re.I,
)
_NUMBER_START = re.compile(r"^\W*(?:\d|one |two |three |five |ten )", re.I)
_FIRST_SINGULAR = {"i", "me", "my", "mine", "myself"}
_FIRST_PLURAL = {"we", "us", "our", "ours", "ourselves"}
_SECOND = {"you", "your", "yours", "yourself", "yourselves"}
_VOWELS = re.compile(r"[aeiouy]+")


@dataclass
class SampleFeatures:
    metrics: dict[str, float]
    categories: dict[str, str]
    function_words: dict[str, float]
    exemplars: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "metrics": self.metrics,
            "categories": self.categories,
            "function_words": self.function_words,
            "exemplars": self.exemplars,
        }


def syllables(word: str) -> int:
    w = word.lower().strip("'\u2019")
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    return max(1, len(_VOWELS.findall(w)))


def mtld(tokens: list[str], threshold: float = 0.72) -> float | None:
    """Measure of Textual Lexical Diversity (McCarthy & Jarvis, 2010): mean of forward and backward passes.

    Robust to text length, unlike the raw type-token ratio. Undefined (None) below 50 tokens.
    """
    if len(tokens) < 50:
        return None

    def one_pass(seq: list[str]) -> float:
        factors = 0.0
        types: set[str] = set()
        count = 0
        for token in seq:
            count += 1
            types.add(token)
            if len(types) / count <= threshold:
                factors += 1
                types = set()
                count = 0
        if count:
            ttr = len(types) / count
            factors += (1 - ttr) / (1 - threshold)
        return len(seq) / factors if factors else float(len(seq))

    return round((one_pass(tokens) + one_pass(tokens[::-1])) / 2, 2)


def sentences_of(text: str) -> list[str]:
    """Sentences, treating each line break as a boundary too (LinkedIn posts rarely end lines with a stop)."""
    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        for part in _SENTENCE_SPLIT.split(line):
            if words(part):
                out.append(part.strip())
    return out


def paragraphs_of(text: str) -> list[str]:
    return [p.strip() for p in _PARAGRAPH_SPLIT.split(text) if p.strip()]


def _per100(count: int, n_words: int) -> float:
    return round(100 * count / n_words, 3) if n_words else 0.0


def opening_type(first_line: str) -> str:
    line = first_line.strip()
    if not line:
        return "statement"
    if line[0] in "\"“'\u2018":
        return "quote"
    if line.rstrip().endswith("?"):
        return "question"
    if _NUMBER_START.match(line) or "%" in " ".join(line.split()[:6]):
        return "number"
    if _STORY_OPENING.match(line):
        return "story"
    return "statement"


def closing_type(last_line: str) -> str:
    line = last_line.strip()
    if not line:
        return "none"
    if _CTA.search(line):
        return "cta"
    if line.endswith("?"):
        return "question"
    tokens = [w.lower() for w in words(line)]
    if 0 < len(tokens) <= 12 and not (_FIRST_SINGULAR & set(tokens)) and line.endswith((".", "!")):
        return "aphorism"
    return "statement"


def _closest(items: list[str], target: float, key: Any) -> str | None:
    if not items:
        return None
    return min(items, key=lambda s: abs(key(s) - target))


def analyse(own: str) -> SampleFeatures:
    tokens = words(own)
    lower = [t.lower() for t in tokens]
    n = len(tokens)
    sents = sentences_of(own)
    sent_lengths = [len(words(s)) for s in sents] or [0]
    paras = paragraphs_of(own)
    para_lengths = [len(words(p)) for p in paras] or [0]
    lines = [line for line in own.split("\n") if line.strip()]
    content_lines = [line for line in lines if not re.fullmatch(r"\s*(?:#\w+\s*)+", line)]

    q1, _, q3 = statistics.quantiles(sent_lengths, n=4) if len(sent_lengths) >= 2 else (sent_lengths[0],) * 3
    syl = sum(syllables(t) for t in tokens)
    n_sent = max(1, len(sents))
    fk = 0.39 * (n / n_sent) + 11.8 * (syl / n) - 15.59 if n else 0.0

    emoji = _EMOJI.findall(own)
    emoji_line_start = sum(1 for line in lines if _EMOJI.match(line.strip()))
    emoji_line_end = sum(1 for line in lines if line.strip() and _EMOJI.match(line.strip()[-1]))
    hashtags = _HASHTAG.findall(own)
    hashtag_lines = [line for line in lines if _HASHTAG.search(line)]
    trailing_hashtag = bool(lines) and bool(re.fullmatch(r"\s*(?:#\w+[\s,]*)+", lines[-1]))
    inline_hashtags = sum(
        len(_HASHTAG.findall(line)) for line in lines if not re.fullmatch(r"\s*(?:#\w+[\s,]*)+", line)
    )
    list_lines = [line for line in lines if _LIST_ITEM.match(line)]
    heading_lines = [line for line in lines if _MD_HEADING.match(line)]
    single_paras = [p for p in paras if "\n" not in p and len(sentences_of(p)) <= 1]
    questions = [s for s in sents if s.rstrip().endswith("?")]
    passive = [s for s in sents if _PASSIVE.search(s)]
    contractions = _CONTRACTION.findall(own)

    metrics: dict[str, float] = {
        "word_count": float(n),
        "sentence_count": float(len(sents)),
        "sentence_length_mean": round(statistics.fmean(sent_lengths), 2),
        "sentence_length_median": float(statistics.median(sent_lengths)),
        "sentence_length_iqr": round(float(q3 - q1), 2),
        "pct_sentences_under_8": round(sum(1 for x in sent_lengths if x < 8) / len(sent_lengths), 3),
        "pct_sentences_over_25": round(sum(1 for x in sent_lengths if x > 25) / len(sent_lengths), 3),
        "word_length_mean": round(statistics.fmean(len(t) for t in tokens), 2) if tokens else 0.0,
        "type_token_ratio": round(len(set(lower)) / n, 3) if n else 0.0,
        "contraction_rate": _per100(len(contractions), n),
        "first_person_singular_rate": _per100(sum(1 for t in lower if t in _FIRST_SINGULAR), n),
        "first_person_plural_rate": _per100(sum(1 for t in lower if t in _FIRST_PLURAL), n),
        "second_person_rate": _per100(sum(1 for t in lower if t in _SECOND), n),
        "passive_sentence_share": round(len(passive) / n_sent, 3),
        "question_sentence_share": round(len(questions) / n_sent, 3),
        "flesch_kincaid_grade": round(fk, 2),
        "paragraph_count": float(len(paras)),
        "paragraph_length_median": float(statistics.median(para_lengths)),
        "single_sentence_paragraph_share": round(len(single_paras) / len(paras), 3) if paras else 0.0,
        "list_line_share": round(len(list_lines) / len(lines), 3) if lines else 0.0,
        "uses_lists": 1.0 if len(list_lines) >= 2 else 0.0,
        "uses_headings": 1.0 if heading_lines else 0.0,
        "emoji_rate": _per100(len(emoji), n),
        "uses_emoji": 1.0 if emoji else 0.0,
        "emoji_line_start_share": round(emoji_line_start / len(lines), 3) if lines else 0.0,
        "emoji_line_end_share": round(emoji_line_end / len(lines), 3) if lines else 0.0,
        "hashtag_count": float(len(hashtags)),
        "uses_hashtags": 1.0 if hashtags else 0.0,
        "hashtags_trailing": 1.0 if trailing_hashtag else 0.0,
        "hashtags_inline": float(inline_hashtags),
        "line_break_rate": _per100(own.count("\n"), n),
        "uses_styled_text": 1.0 if (_STYLED.search(own) or _MD_BOLD.search(own)) else 0.0,
        "em_dash_rate": _per100(len(_EM_DASH.findall(own)), n),
        "colon_rate": _per100(own.count(":"), n),
        "semicolon_rate": _per100(own.count(";"), n),
        "ellipsis_rate": _per100(len(_ELLIPSIS.findall(own)), n),
        "exclamation_rate": _per100(own.count("!"), n),
        "question_mark_rate": _per100(own.count("?"), n),
        "parenthesis_rate": _per100(own.count("("), n),
    }
    lexical = mtld(lower)
    if lexical is not None:
        metrics["mtld"] = lexical

    first_line = content_lines[0] if content_lines else ""
    last_line = content_lines[-1] if content_lines else ""
    categories = {"opening_type": opening_type(first_line), "closing_type": closing_type(last_line)}

    counts: dict[str, int] = {}
    for t in lower:
        counts[t] = counts.get(t, 0) + 1
    function_words = {w: round(1000 * counts.get(w, 0) / n, 2) if n else 0.0 for w in FUNCTION_WORDS}

    exemplars: dict[str, str] = {}
    median_len = float(statistics.median(sent_lengths))
    typical = _closest([s for s in sents if 4 <= len(words(s)) <= 40], median_len, lambda s: len(words(s)))
    if typical:
        exemplars["sentence_length"] = typical
    if first_line:
        exemplars["opening_type"] = first_line.strip()
    if last_line:
        exemplars["closing_type"] = last_line.strip()
    if single_paras:
        exemplars["single_sentence_paragraphs"] = single_paras[0]
    if list_lines:
        exemplars["lists"] = list_lines[0].strip()
    if heading_lines:
        exemplars["headings"] = heading_lines[0].strip()
    emoji_lines = [line.strip() for line in lines if _EMOJI.search(line)]
    if emoji_lines:
        exemplars["emoji"] = emoji_lines[0]
    if hashtag_lines:
        exemplars["hashtags"] = hashtag_lines[-1].strip()
    for key, pattern in (("em_dash", _EM_DASH), ("ellipsis", _ELLIPSIS)):
        hit = next((s for s in sents if pattern.search(s)), None)
        if hit:
            exemplars[key] = hit
    for key, char in (("exclamation", "!"), ("colon", ":")):
        hit = next((s for s in sents if char in s), None)
        if hit:
            exemplars[key] = hit
    if questions:
        exemplars["questions"] = questions[0]
    if contractions:
        hit = next((s for s in sents if _CONTRACTION.search(s)), None)
        if hit:
            exemplars["contractions"] = hit
    first_person = next((s for s in sents if _FIRST_SINGULAR & {w.lower() for w in words(s)}), None)
    if first_person:
        exemplars["first_person"] = first_person
    you = next((s for s in sents if _SECOND & {w.lower() for w in words(s)}), None)
    if you:
        exemplars["direct_address"] = you
    if passive:
        exemplars["passive_voice"] = passive[0]
    styled = next((line.strip() for line in lines if _STYLED.search(line) or _MD_BOLD.search(line)), None)
    if styled:
        exemplars["styled_text"] = styled
    # Excerpts are evidence quotes, so keep them within the validator's length limit.
    exemplars = {k: v[:400] for k, v in exemplars.items()}
    return SampleFeatures(metrics=metrics, categories=categories, function_words=function_words, exemplars=exemplars)
