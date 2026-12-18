"""Claim analysis in code: parsing model output, quote verification, corroboration and status rules.

The model proposes claims and quotes; code decides what is true about them:

- A quote is *verified* only if it is found (after normalisation) in the stored text of the source it came from.
- Claims are grouped deterministically (content-word overlap, and for statistics a matching unit).
- Status rules (docs/INTELLIGENCE.md §4.3), applied to verified evidence only:
    unverified     no evidence quote was found in its source
    conflicting    verified statistics for the same claim differ by more than the tolerance
    outdated       the newest dated verified evidence is older than OUTDATED_YEARS
    supported      verified by two independent owners, or by one primary (T1) source
    single_source  verified by one non-primary owner
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.domain.dna.text import locate
from app.models.research import CLAIM_TYPES

OUTDATED_YEARS = 3
MIN_QUOTE_CHARS = 20
MAX_CLAIM_CHARS = 600
CLUSTER_THRESHOLD = 0.5

_STOPWORD_TEXT = (
    "a an the and or but if of to in on at by for with from as is are was were be been being this that "
    "these those it its they their them there here than then so such not no nor can could should would "
    "will may might must do does did has have had about into over under after before between during more "
    "most less least very also just only per which who whom whose what when where why how all any each "
    "both few other some own same"
)
STOPWORDS = frozenset(_STOPWORD_TEXT.split())
UNIT_ALIASES = {
    "%": "percent",
    "percent": "percent",
    "per cent": "percent",
    "percentage": "percent",
    "pct": "percent",
    "usd": "usd",
    "$": "usd",
    "dollars": "usd",
    "us$": "usd",
    "eur": "eur",
    "€": "eur",
    "gbp": "gbp",
    "£": "gbp",
}
_WORD = re.compile(r"[a-z][a-z'-]+")


@dataclass
class Evidence:
    """One source's statement of a claim, as extracted, and whether its quote was found."""

    source_key: int
    owner_domain: str
    tier: int
    published_at: date | None
    claim: str
    claim_type: str
    quote: str
    value: float | None = None
    unit: str | None = None
    as_of: str | None = None
    entities: list[str] = field(default_factory=list)
    verified: bool = False
    span: tuple[int, int] | None = None


@dataclass
class ClaimResult:
    statement: str
    claim_type: str
    status: str
    reason: str
    value: float | None
    unit: str | None
    as_of: str | None
    entities: list[str]
    flags: list[str]
    evidence: list[Evidence]

    @property
    def verified_count(self) -> int:
        return sum(1 for e in self.evidence if e.verified)


# ------------------------------------------------------------------------------------------ parsing


def parse_json(raw: str) -> Any:
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    return value[:limit] if value else None


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float) and math.isfinite(value):
        return float(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").replace("%", "").strip()
        try:
            number = float(cleaned)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def normalize_unit(value: object) -> str | None:
    unit = _text(value, 32)
    if unit is None:
        return None
    lowered = unit.lower()
    return UNIT_ALIASES.get(lowered, lowered)


def parse_claims(raw: str, max_claims: int) -> list[dict[str, Any]]:
    """Validated claim dictionaries from an `extract_claims` answer. Malformed entries are dropped."""
    data = parse_json(raw)
    items = data.get("claims") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        claim = _text(item.get("claim"), MAX_CLAIM_CHARS)
        quote = _text(item.get("quote"), 500)
        claim_type = item.get("type")
        if not claim or not quote or claim_type not in CLAIM_TYPES:
            continue
        entities = [e[:100] for e in item.get("entities") or [] if isinstance(e, str) and e.strip()][:8]
        out.append(
            {
                "claim": claim,
                "type": claim_type,
                "quote": quote,
                "value": _number(item.get("value")) if claim_type == "statistic" else None,
                "unit": normalize_unit(item.get("unit")) if claim_type == "statistic" else None,
                "as_of": _text(item.get("as_of"), 32),
                "entities": entities,
            }
        )
        if len(out) >= max_claims:
            break
    return out


def verify_quote(body: str, quote: str) -> tuple[int, int] | None:
    return locate(body, quote, min_chars=MIN_QUOTE_CHARS)


# ---------------------------------------------------------------------------------------- clustering


def content_words(text: str) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(text.lower()) if w not in STOPWORDS and len(w) > 2)


def similarity(a: Evidence, b: Evidence) -> float:
    wa, wb = content_words(a.claim), content_words(b.claim)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def compatible(a: Evidence, b: Evidence) -> bool:
    a_stat, b_stat = a.claim_type == "statistic", b.claim_type == "statistic"
    if a_stat != b_stat:
        return False
    return not a_stat or a.unit == b.unit


def cluster(evidence: Sequence[Evidence], threshold: float = CLUSTER_THRESHOLD) -> list[list[int]]:
    """Group evidence that states the same claim (union-find; deterministic order)."""
    parent = list(range(len(evidence)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(evidence)):
        for j in range(i + 1, len(evidence)):
            if compatible(evidence[i], evidence[j]) and similarity(evidence[i], evidence[j]) >= threshold:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
    groups: dict[int, list[int]] = {}
    for i in range(len(evidence)):
        groups.setdefault(find(i), []).append(i)
    return sorted(groups.values(), key=lambda g: g[0])


# ------------------------------------------------------------------------------------------- status


def relative_difference(a: float, b: float) -> float:
    scale = max(abs(a), abs(b))
    return 0.0 if scale == 0 else abs(a - b) / scale


def _year(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"\b(1[89]\d\d|2\d\d\d)\b", value)
    return int(match.group(1)) if match else None


def sanity_flags(e: Evidence, today: date) -> list[str]:
    flags: list[str] = []
    if e.claim_type == "statistic":
        if e.value is None:
            flags.append("value_missing")
        if e.unit is None:
            flags.append("unit_missing")
        if e.unit == "percent" and e.value is not None and not 0 <= e.value <= 100:
            flags.append("percent_out_of_range")
    year = _year(e.as_of)
    if year is not None and year > today.year:
        flags.append("future_date")
    return flags


def decide_status(evidence: Sequence[Evidence], today: date, tolerance: float) -> tuple[str, str]:
    verified = [e for e in evidence if e.verified]
    if not verified:
        return "unverified", "The supporting quote could not be found in the stored source text."
    values = [e.value for e in verified if e.claim_type == "statistic" and e.value is not None]
    if len(values) >= 2:
        spread = max(relative_difference(a, b) for a in values for b in values)
        if spread > tolerance:
            return (
                "conflicting",
                f"Verified sources report different values ({', '.join(_fmt(v) for v in sorted(set(values)))}).",
            )
    dated = [e.published_at for e in verified if e.published_at is not None]
    if dated:
        newest = max(dated)
        if (today - newest).days > OUTDATED_YEARS * 365:
            return "outdated", f"The newest supporting source is from {newest.isoformat()}."
    owners = sorted({e.owner_domain for e in verified})
    if len(owners) >= 2:
        return "supported", f"Verified in {len(owners)} independent sources ({', '.join(owners[:4])})."
    if any(e.tier == 1 for e in verified):
        return "supported", f"Verified in a primary source ({owners[0]})."
    return "single_source", f"Verified in one source only ({owners[0]}); not independently corroborated."


def _fmt(value: float) -> str:
    return f"{value:g}"


def build_claims(evidence: Sequence[Evidence], today: date, tolerance: float) -> list[ClaimResult]:
    """Cluster evidence into claims, pick a representative statement and apply the status rules.

    Ordering puts better-evidenced claims first so ordinals (C1, C2...) are stable and meaningful.
    """
    results: list[ClaimResult] = []
    for group in cluster(evidence):
        members = [evidence[i] for i in group]
        # Representative: a verified statement from the highest-authority source, then the longest one.
        lead = min(members, key=lambda e: (not e.verified, e.tier, -len(e.claim)))
        status, reason = decide_status(members, today, tolerance)
        flags = sorted({f for e in members for f in sanity_flags(e, today)})
        entities: list[str] = []
        for e in members:
            for name in e.entities:
                if name not in entities:
                    entities.append(name)
        results.append(
            ClaimResult(
                statement=lead.claim,
                claim_type=lead.claim_type,
                status=status,
                reason=reason,
                value=lead.value,
                unit=lead.unit,
                as_of=lead.as_of,
                entities=entities[:8],
                flags=flags,
                evidence=members,
            )
        )
    rank = {"supported": 0, "conflicting": 1, "single_source": 2, "outdated": 3, "unverified": 4}
    results.sort(key=lambda c: (rank[c.status], -c.verified_count, min(e.tier for e in c.evidence)))
    return results
