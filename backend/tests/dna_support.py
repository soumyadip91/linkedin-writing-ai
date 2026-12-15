"""Test doubles and fixtures for Writing DNA tests.

`FakeWriter` is a deterministic text-generation provider. It answers the DNA prompts the way a well-behaved
model would (quotes copied from the prompt), plus one invented quote per answer, so tests prove that the
validator drops fabricated evidence. It goes through the real metering path.
"""

from __future__ import annotations

import json
import re

import pytest
from pydantic import SecretStr

from app.ai import registry
from app.ai.types import GenerationRequest, GenerationResult, Usage
from app.core.config import get_settings

API = "/api/v1"

POSTS = [
    (
        "Most advice about hiring is wrong.\n\n"
        "I learned this after making 30 bad hires in two years.\n\n"
        "Here's the thing: speed matters more than polish.\n\n"
        "Plain and simple.\n\nWhat would you add?"
    ),
    (
        "Nobody tells you that pricing is a product decision.\n\n"
        "We raised prices twice last year and churn went down.\n\n"
        "Here's the thing: customers pay for outcomes, not features.\n\n"
        "Plain and simple.\n\nWhat do you think?"
    ),
    (
        "Meetings are not work.\n\n"
        "I cancelled every recurring meeting for a month and shipped twice as much.\n\n"
        "> Culture eats strategy for breakfast, and meetings eat culture.\n— A former boss\n\n"
        "Here's the thing: calendars are budgets.\n\nPlain and simple."
    ),
    (
        "Your first product will probably fail.\n\n"
        "Mine did, and I recieve messages about it every week from founders.\n\n"
        "Here's the thing: failure is data, not a verdict.\n\n"
        "Plain and simple.\n\nWould you agree?"
    ),
    (
        "Remote work did not kill culture.\n\n"
        "Bad managers did, long before anyone worked from home.\n\n"
        "Here's the thing: culture is what you reward.\n\n"
        "Plain and simple.\n\nTell me where I'm wrong."
    ),
    (
        "Stop writing strategy documents nobody reads.\n\n"
        "I replaced ours with a one-page memo and decisions got faster.\n\n"
        "Here's the thing: clarity is a kindness.\n\n"
        "Plain and simple."
    ),
]
NEWSLETTERS = [
    (
        "This week I want to look at why most onboarding flows lose half their users on day one. "
        "I spent the last month reviewing forty products, and the pattern is consistent: too many steps, "
        "too little value, and no moment where the user feels progress. The fix is rarely more features. "
        "It is fewer steps and a faster first win. Here's the thing: people forgive a missing feature, "
        "they do not forgive wasted time."
    ),
    (
        "In this issue I am covering pricing experiments that small teams can run safely. "
        "I have run eleven of them across three companies, and the lesson is the same every time: test one "
        "variable, give it four weeks, and write down what you expect before you look at the numbers. "
        "Here's the thing: an experiment without a prediction is just a story you tell afterwards."
    ),
]


class FakeWriter:
    name = "anthropic"

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        task = request.config.task
        self.calls.append(task)
        prompt = request.messages[-1].content
        if task == "dna_sample_analysis":
            payload = self._sample(prompt)
        elif task == "dna_synthesis":
            payload = self._synthesis(prompt)
        elif task == "dna_test":
            payload = self._test(prompt)
        else:  # pragma: no cover - other tasks are not used here
            payload = {}
        return GenerationResult(
            text=json.dumps(payload),
            model=request.config.model,
            usage=Usage(input_tokens=len(prompt) // 4, output_tokens=200),
            latency_ms=5,
            stop_reason="end_turn",
        )

    @staticmethod
    def _sample(prompt: str) -> dict[str, object]:
        text = prompt.split("<sample>\n", 1)[1].rsplit("\n</sample>", 1)[0]
        lines = [
            line.strip() for line in text.split("\n") if len(line.split()) >= 4 and "[quoted text removed]" not in line
        ]
        observations = [{"key": "hooks", "statement": "Opens with a blunt, contrarian claim.", "quote": lines[0]}]
        if len(lines) > 1:
            observations.append(
                {"key": "storytelling", "statement": "Backs claims with a personal result.", "quote": lines[1]}
            )
        observations.append(
            {
                "key": "humour",
                "statement": "Uses self-deprecating jokes.",
                "quote": "A joke that never appears anywhere",
            }
        )
        errors = [{"text": "recieve", "suggestion": "receive"}] if "recieve" in text else []
        return {
            "observations": observations,
            "positions": [{"topic": "the main claim", "stance": "The author holds this view.", "quote": lines[0]}],
            "likely_errors": errors,
        }

    @staticmethod
    def _synthesis(prompt: str) -> dict[str, object]:
        rows = [
            json.loads(line)
            for line in prompt.split("Per-sample observations:\n", 1)[1].split("\n")
            if line.startswith("{")
        ]
        grouped: dict[str, list[dict[str, str]]] = {}
        for row in rows:
            grouped.setdefault(row["key"], []).append(row)
        observations: list[dict[str, object]] = [
            {
                "key": key,
                "statement": f"Synthesised pattern for {key}.",
                "evidence": [{"sample": r["sample"], "quote": r["quote"]} for r in items[:3]],
                "supporting_samples": [r["sample"] for r in items],
                "applies_to": [],
            }
            for key, items in grouped.items()
        ]
        observations.append(
            {
                "key": "framing",
                "statement": "An invented pattern.",
                "evidence": [{"sample": "S1", "quote": "This sentence is not in any sample at all."}],
                "supporting_samples": ["S1"],
                "applies_to": [],
            }
        )
        return {"observations": observations}

    @staticmethod
    def _test(prompt: str) -> dict[str, object]:
        keys = re.findall(r"^- \[([^\]]+)\]", prompt, re.M)
        return {
            "draft": "Most launch plans are wrong.\n\nHere's the thing: ship smaller.\n\nPlain and simple.",
            "applied": [{"key": k, "how": "Followed it."} for k in keys[:2]] + [{"key": "made.up", "how": "x"}],
        }


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> FakeWriter:
    fake = FakeWriter()
    monkeypatch.setattr(registry, "_providers", {})
    registry.register_text_provider(fake)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", SecretStr("test-key"))
    return fake


async def paste(account, body: str, **extra: object) -> dict:  # type: ignore[no-untyped-def]
    r = await account.client.post(f"{API}/dna/samples", json={"body": body, **extra}, headers=account.headers)
    assert r.status_code == 201, r.text
    return r.json()


async def seed_samples(account, *, newsletters: bool = True) -> list[dict]:  # type: ignore[no-untyped-def]
    created = [await paste(account, body, content_type="linkedin_post") for body in POSTS]
    if newsletters:
        created += [await paste(account, body, content_type="newsletter") for body in NEWSLETTERS]
    return created
