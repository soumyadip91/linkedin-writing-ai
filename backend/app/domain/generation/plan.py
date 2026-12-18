"""Validation of the idea and structure plan (docs/INTELLIGENCE.md §8.1 steps 10-11)."""

from __future__ import annotations

import json
import re
from typing import Any


def _s(value: Any, limit: int = 600) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def _list(value: Any, limit: int, item_limit: int = 400) -> list[str]:
    if not isinstance(value, list):
        return []
    return [x for x in (_s(v, item_limit) for v in value) if x][:limit]


def parse_plan(text: str, known_markers: set[str]) -> dict[str, Any] | None:
    """Keep one to three complete angles. Evidence ids that name no evidence block are dropped, so the plan cannot
    point the draft at a source that was never retrieved. Returns None if no angle is usable."""
    try:
        data = json.loads(text.strip().removeprefix("```json").removesuffix("```").strip())
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("angles"), list):
        return None
    angles: list[dict[str, Any]] = []
    dropped_markers = 0
    for raw in data["angles"][:3]:
        if not isinstance(raw, dict):
            continue
        thesis = _s(raw.get("thesis"))
        if not thesis:
            continue
        sections = []
        for sec in raw.get("sections") or []:
            if not isinstance(sec, dict) or not _s(sec.get("purpose")):
                continue
            evidence = []
            for marker in _list(sec.get("evidence"), 10, 10):
                m = marker.strip("[] ").upper()
                if m in known_markers:
                    evidence.append(m)
                else:
                    dropped_markers += 1
            sections.append(
                {"purpose": _s(sec.get("purpose"), 200), "guidance": _s(sec.get("guidance")), "evidence": evidence}
            )
        if not sections:
            continue
        angles.append(
            {
                "title": _s(raw.get("title"), 200) or thesis[:80],
                "thesis": thesis,
                "perspective": _s(raw.get("perspective")),
                "hook": _s(raw.get("hook")),
                "arguments": _list(raw.get("arguments"), 6),
                "counterargument": _s(raw.get("counterargument")),
                "examples": _list(raw.get("examples"), 6),
                "implication": _s(raw.get("implication")),
                "sections": sections[:10],
            }
        )
    if not angles:
        return None
    recommended = data.get("recommended")
    if not isinstance(recommended, int) or not 0 <= recommended < len(angles):
        recommended = 0
    return {
        "angles": angles,
        "recommended": recommended,
        "rationale": _s(data.get("rationale"), 300),
        "dropped_markers": dropped_markers,
    }


def plan_text_values(angle: dict[str, Any]) -> dict[str, str]:
    return {
        "angle_title": angle["title"],
        "thesis": angle["thesis"],
        "perspective": angle["perspective"] or "-",
        "hook": angle["hook"] or "-",
        "arguments": "\n".join(f"- {a}" for a in angle["arguments"]) or "-",
        "counterargument": angle["counterargument"] or "-",
        "implication": angle["implication"] or "-",
        "sections": "\n".join(
            f"{n}. {s['purpose']}: {s['guidance']}"
            + (f" (evidence: {', '.join(s['evidence'])})" if s["evidence"] else "")
            for n, s in enumerate(angle["sections"], start=1)
        ),
    }
