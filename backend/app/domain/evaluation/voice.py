"""Stylometric voice check (docs/INTELLIGENCE.md §9.2, second layer). Pure code.

The draft is measured with the same stylometry as the user's samples. Only features the profile marks
`consistent` are compared: an occasional habit is not a voice rule. A feature deviates when the draft's value is
outside the profile mean by more than the larger of two standard deviations of the user's own samples, a quarter
of the mean, and a small floor (so a profile built from near-identical samples does not flag trivial
differences). Length counts are skipped: they depend on the format, not the voice. A feature the user rejected or
edited in their Writing DNA is not compared either.
"""

from __future__ import annotations

from typing import Any

from app.domain.dna.stylometry import analyse
from app.domain.evaluation.findings import Finding
from app.domain.generation.citations import strip_markers

SKIP_METRICS = {"word_count", "sentence_count", "paragraph_count", "hashtag_count", "hashtags_inline"}
MAX_MINOR = 2


def _tolerance(mean: float, std: float) -> float:
    floor = 0.05 if abs(mean) < 1 else 0.5
    return max(2 * std, 0.25 * abs(mean), floor)


def check(
    text: str, observations: list[dict[str, Any]], excluded_keys: set[str]
) -> tuple[dict[str, Any], list[Finding]]:
    """Returns (summary, findings). With no consistent stylometric features the status is `no_profile`."""
    features = [
        o
        for o in observations
        if o.get("source") == "stylometry"
        and o.get("classification") == "consistent"
        and o.get("key") not in excluded_keys
        and isinstance(o.get("metrics"), dict)
        and isinstance(o["metrics"].get("metric"), str)
        and "mean" in o["metrics"]
        and o["metrics"]["metric"] not in SKIP_METRICS
    ]
    if not features:
        return {"status": "no_profile", "compared": 0, "deviations": []}, []
    measured = analyse(strip_markers(text)).metrics
    deviations: list[dict[str, Any]] = []
    findings: list[Finding] = []
    for o in features:
        metric = o["metrics"]["metric"]
        if metric not in measured:
            continue
        mean = float(o["metrics"].get("mean", 0.0))
        std = float(o["metrics"].get("std", 0.0))
        tol = _tolerance(mean, std)
        observed = float(measured[metric])
        if abs(observed - mean) <= tol:
            continue
        low, high = round(max(0.0, mean - tol), 3), round(mean + tol, 3)
        deviation = {"feature": metric, "observed": round(observed, 3), "profile_range": [low, high]}
        deviations.append(deviation)
        findings.append(
            Finding(
                source="voice",
                type="voice_deviation",
                explanation=(
                    f"{o.get('statement') or metric}: this draft measures {observed:g} "
                    f"where your writing usually sits between {low:g} and {high:g}."
                ),
                direction="Bring this closer to how you usually write.",
                severity="medium",
                verdict="needs_work",
                data={**deviation, "observation_key": o.get("key")},
            )
        )
    if not deviations:
        status = "consistent"
    elif len(deviations) <= MAX_MINOR:
        status = "consistent_with_minor_deviations"
    else:
        status = "drift"
    return {"status": status, "compared": len(features), "deviations": deviations}, findings
