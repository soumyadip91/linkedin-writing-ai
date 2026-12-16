"""Intent understanding and mode selection (docs/INTELLIGENCE.md §8.1 steps 2-3).

The fast model describes the request as structured data and suggests a writing mode with a one-sentence rationale.
Code validates every field. If the model is unavailable or its answer does not validate, a deterministic reading of
the request is used instead and the run records that it did so; a suggestion is never invented.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.domain.generation.prompts import escape

RESEARCH_NEEDS = ("none", "helpful", "required")

# Keyword cues for the deterministic mode suggestion, checked in order. The first mode with a cue wins.
MODE_CUES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "storytelling",
        ("story", "journey", "lesson i learned", "when i ", "i remember", "the day", "failure", "mistake i"),
        "The request centres on a personal experience, which storytelling turns into an insight.",
    ),
    (
        "educational",
        ("how to", "guide", "tips", "explain", "steps", "framework for", "checklist", "beginner", "tutorial"),
        "The request asks to teach something practical, which is the educational mode's purpose.",
    ),
    (
        "analytical",
        ("data", "analysis", "trend", "report", "survey", "numbers", "statistics", "benchmark", "research shows"),
        "The request is about interpreting evidence, which the analytical mode handles rigorously.",
    ),
    (
        "founder-communication",
        ("we raised", "our startup", "founder", "company update", "we decided", "we launched", "hiring", "layoff"),
        "The request is a company update or decision, which founder communication makes candid and specific.",
    ),
    (
        "persuasive-copywriting",
        ("sign up", "register", "buy", "offer", "call to action", "convert", "webinar", "waitlist", "book a"),
        "The request asks readers to take an action, which is what persuasive copywriting is for.",
    ),
    (
        "editorial",
        ("news", "announced", "this week", "regulation", "policy", "acquisition", "headline", "just released"),
        "The request responds to a current event, which the editorial mode frames as a clear stance.",
    ),
    (
        "marketing-growth",
        ("campaign", "growth", "awareness", "demand", "product launch", "go-to-market", "brand awareness"),
        "The request is about awareness or demand, which the marketing and growth mode serves.",
    ),
    (
        "personal-branding",
        ("my career", "about me", "my values", "who i am", "personal brand", "my background"),
        "The request is about the writer's professional identity, which personal branding develops.",
    ),
    (
        "creative",
        ("poem", "playful", "satire", "fiction", "parody", "humor", "humour"),
        "The request asks for an expressive or playful piece, which the creative mode allows.",
    ),
)
DEFAULT_MODE = "thought-leadership"
DEFAULT_RATIONALE = "The request is a point of view on a professional topic, which thought leadership sharpens."


def heuristic_mode(text: str, available: list[str]) -> tuple[str, str]:
    haystack = f" {text.lower()} "
    for slug, cues, rationale in MODE_CUES:
        if slug in available and any(cue in haystack for cue in cues):
            return slug, rationale
    if DEFAULT_MODE in available:
        return DEFAULT_MODE, DEFAULT_RATIONALE
    return available[0], "This is the first available writing mode."


def _clean(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def fallback_intent(request: dict[str, Any], available: list[str]) -> dict[str, Any]:
    text = " ".join(str(request.get(k) or "") for k in ("topic", "objective", "notes"))
    slug, rationale = heuristic_mode(text, available)
    factual = bool(re.search(r"\d|percent|%|study|survey|data|report|market", text.lower()))
    return {
        "topic": _clean(request.get("topic"), 300),
        "objective": _clean(request.get("objective"), 400),
        "audience": _clean(request.get("audience"), 200),
        "tone": _clean(request.get("tone"), 100),
        "key_points": [],
        "research_need": "helpful" if factual else "none",
        "resource_needs": [],
        "suggested_mode": slug,
        "mode_rationale": rationale,
    }


def parse_intent(text: str, available: list[str]) -> dict[str, Any] | None:
    try:
        data = json.loads(text.strip().removeprefix("```json").removesuffix("```").strip())
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    topic = _clean(data.get("topic"), 300)
    mode = data.get("suggested_mode")
    need = data.get("research_need")
    if not topic or mode not in available or need not in RESEARCH_NEEDS:
        return None
    raw_points = data.get("key_points")
    raw_needs = data.get("resource_needs")
    points: list[Any] = raw_points if isinstance(raw_points, list) else []
    needs: list[Any] = raw_needs if isinstance(raw_needs, list) else []
    return {
        "topic": topic,
        "objective": _clean(data.get("objective"), 400),
        "audience": _clean(data.get("audience"), 200),
        "tone": _clean(data.get("tone"), 100),
        "key_points": [_clean(p, 300) for p in points if _clean(p, 300)][:5],
        "research_need": need,
        "resource_needs": [_clean(n, 100) for n in needs if _clean(n, 100)][:5],
        "suggested_mode": mode,
        "mode_rationale": _clean(data.get("mode_rationale"), 300) or "Suggested by the request's purpose.",
    }


def modes_list(modes: list[tuple[str, str]]) -> str:
    return "\n".join(f"- {slug}: {purpose}" for slug, purpose in modes)


def intent_prompt_values(request: dict[str, Any]) -> dict[str, str]:
    return {
        "topic": escape(_clean(request.get("topic"), 500)),
        "content_type": str(request.get("content_type") or "linkedin_post"),
        "audience": escape(_clean(request.get("audience"), 300)) or "not stated",
        "objective": escape(_clean(request.get("objective"), 500)) or "not stated",
        "tone": escape(_clean(request.get("tone"), 120)) or "not stated",
        "notes": escape(_clean(request.get("notes"), 2000)) or "none",
    }
