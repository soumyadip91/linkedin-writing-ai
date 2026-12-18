"""Effective profile (latest version ⊕ user overrides ⊕ explicit preferences) and the compiled style brief.

docs/INTELLIGENCE.md §5.4\u20135.6:
- `insufficient`: nothing is applied;
- `provisional`: only `high`-confidence observations (or ones the user accepted or edited) are applied;
- `established`: everything except `uncertain` observations the user has not accepted.
Rejected observations are never applied, and stay rejected when a reanalysis finds them again.
Explicit preferences always outrank observations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domain.dna.aggregate import CONTENT_TYPE_LABELS
from app.domain.resources.clean import estimate_tokens

BRIEF_TOKEN_BUDGET = 1500
LAYER_ORDER = ("formatting", "structural", "linguistic", "stylistic", "editorial", "intellectual")


@dataclass
class EffectiveObservation:
    id: str
    layer: str
    key: str
    statement: str
    observed_statement: str
    classification: str
    confidence: str
    support_count: int
    sample_count: int
    source: str
    evidence: list[dict[str, Any]]
    metrics: dict[str, Any] | None
    applies_to: list[str]
    override: str | None  # accept | reject | edit
    override_reason: str | None
    applied: bool
    not_applied_reason: str | None


@dataclass
class Preference:
    id: str
    kind: str
    value: str
    source: str
    active: bool


@dataclass
class EffectiveProfile:
    status: str
    observations: list[EffectiveObservation] = field(default_factory=list)
    preferences: list[Preference] = field(default_factory=list)


def _apply_reason(obs: dict[str, Any], override: str | None, status: str) -> tuple[bool, str | None]:
    if override == "reject":
        return False, "rejected"
    if status == "insufficient":
        return False, "profile_insufficient"
    if override in ("accept", "edit"):
        return True, None
    if obs["classification"] == "uncertain":
        return False, "uncertain"
    if status == "provisional" and obs["confidence"] != "high":
        return False, "provisional_needs_high_confidence"
    return True, None


def effective(
    status: str,
    observations: list[dict[str, Any]],
    overrides: dict[str, dict[str, Any]],
    preferences: list[Preference],
) -> EffectiveProfile:
    out: list[EffectiveObservation] = []
    for obs in observations:
        ov = overrides.get(obs["key"])
        action = ov["action"] if ov else None
        applied, reason = _apply_reason(obs, action, status)
        statement = (
            ov["edited_statement"] if ov and action == "edit" and ov.get("edited_statement") else obs["statement"]
        )
        out.append(
            EffectiveObservation(
                id=str(obs["id"]),
                layer=obs["layer"],
                key=obs["key"],
                statement=statement,
                observed_statement=obs["statement"],
                classification=obs["classification"],
                confidence=obs["confidence"],
                support_count=obs["support_count"],
                sample_count=obs["sample_count"],
                source=obs["source"],
                evidence=obs["evidence"],
                metrics=obs.get("metrics"),
                applies_to=list(obs.get("applies_to") or []),
                override=action,
                override_reason=ov.get("reason") if ov else None,
                applied=applied,
                not_applied_reason=reason,
            )
        )
    order = {layer: i for i, layer in enumerate(LAYER_ORDER)}
    out.sort(key=lambda o: (order.get(o.layer, 99), o.key))
    return EffectiveProfile(status=status, observations=out, preferences=[p for p in preferences if p.active])


@dataclass
class Brief:
    text: str
    token_estimate: int
    applied_keys: list[str]
    omitted_keys: list[str]


def _scope(o: EffectiveObservation) -> str:
    if not o.applies_to:
        return ""
    return " (in " + ", ".join(CONTENT_TYPE_LABELS.get(t, t) for t in o.applies_to) + ")"


def compile_brief(profile: EffectiveProfile, budget: int = BRIEF_TOKEN_BUDGET) -> Brief:
    """A compact, prioritised brief: hard constraints, then consistent traits, then softer patterns."""
    if profile.status == "insufficient":
        return Brief(text="", token_estimate=0, applied_keys=[], omitted_keys=[])
    sections: list[tuple[str, list[tuple[str, str]]]] = []

    hard: list[tuple[str, str]] = []
    labels = {
        "banned_phrase": "Never use the phrase",
        "formatting_rule": "Formatting rule",
        "content_rule": "Content rule",
        "preference": "Preference",
    }
    for pref in profile.preferences:
        text = (
            f'{labels[pref.kind]}: "{pref.value}"'
            if pref.kind == "banned_phrase"
            else f"{labels[pref.kind]}: {pref.value}"
        )
        hard.append((f"preference:{pref.id}", text))
    applied = [o for o in profile.observations if o.applied]
    for o in applied:
        if o.classification == "likely_error":
            hard.append((o.key, o.statement))
    sections.append(("Hard constraints (always follow)", hard))

    consistent = [
        o for o in applied if o.classification in ("consistent", "explicit") or o.override in ("accept", "edit")
    ]
    consistent = [o for o in consistent if o.classification != "likely_error"]
    measured = [o for o in consistent if o.layer in ("formatting", "structural", "linguistic")]
    voice = [o for o in consistent if o.layer in ("stylistic", "editorial")]
    thinking = [o for o in consistent if o.layer == "intellectual"]
    sections.append(("Measured habits (targets)", [(o.key, o.statement + _scope(o)) for o in measured]))
    sections.append(("Voice and editing", [(o.key, o.statement + _scope(o)) for o in voice]))
    sections.append(("How they think and argue", [(o.key, o.statement + _scope(o)) for o in thinking]))

    used = {o.key for o in consistent}
    situational = [o for o in applied if o.key not in used and o.classification in ("topic_specific", "occasional")]
    sections.append(
        (
            "Situational patterns (use when they fit)",
            [
                (o.key, ("Sometimes: " if o.classification == "occasional" else "") + o.statement + _scope(o))
                for o in situational
            ],
        )
    )

    lines: list[str] = []
    applied_keys: list[str] = []
    omitted: list[str] = []
    tokens = 0
    for title, items in sections:
        if not items:
            continue
        header = f"## {title}"
        header_tokens = estimate_tokens(header) + 1
        added_any = False
        for key, text in items:
            line = f"- {text}"
            cost = estimate_tokens(line) + 1 + (0 if added_any else header_tokens)
            # Hard constraints are never dropped for budget.
            if tokens + cost > budget and not title.startswith("Hard"):
                omitted.append(key)
                continue
            if not added_any:
                if lines:
                    lines.append("")
                lines.append(header)
                added_any = True
            lines.append(line)
            applied_keys.append(key)
            tokens += cost
    return Brief(text="\n".join(lines), token_estimate=tokens, applied_keys=applied_keys, omitted_keys=omitted)
