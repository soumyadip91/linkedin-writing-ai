"""Test doubles for generation tests.

`GenerationWriter` answers the generation tasks the way a careful model would, plus deliberate mistakes that code
must catch: the plan names an evidence id that was never given, and the draft cites one too. It streams the draft
through the request's sink in small pieces, like the real adapter. Writing DNA and research tasks are delegated to
their own doubles, so a test can build a profile and a research session through the real pipelines first.
Every call goes through the real metering path, so costs and per-step accounting are real arithmetic.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import pytest
from pydantic import SecretStr

from app.ai import registry
from app.ai.types import AIUnavailable, GenerationRequest, GenerationResult, Usage
from app.core.config import get_settings
from app.domain.research import pipeline as research_pipeline
from app.domain.research import search as search_mod
from app.domain.resources import pipeline as resource_pipeline
from tests.dna_support import FakeWriter
from tests.research_support import FakeResearchWriter, FakeSearch, fake_fetcher

API = "/api/v1"
INVENTED_MARKER = "C99"


@dataclass
class GenerationWriter:
    name: str = "anthropic"
    dna: FakeWriter = field(default_factory=FakeWriter)
    research: FakeResearchWriter = field(default_factory=FakeResearchWriter)
    prompts: dict[str, list[str]] = field(default_factory=dict)
    systems: dict[str, list[str]] = field(default_factory=dict)
    fail_tasks: set[str] = field(default_factory=set)
    bad_json_tasks: set[str] = field(default_factory=set)
    suggested_mode: str = "analytical"
    streamed: list[str] = field(default_factory=list)
    reset_mid_stream: bool = False
    # Critic: "auto" fails the first criterion while the stock reveal is in the draft, "pass" passes everything,
    # "fail_blocking" fails every criterion.
    critic_mode: str = "auto"
    # Refiner: "good" makes targeted edits; "sprawl_once" first rewrites an untouched sentence (rejected by the
    # diff guard), then edits properly; "sprawl" always rewrites untouched text; "worse" adds a cliche.
    refine_mode: str = "good"
    refine_calls: int = 0

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        task = request.config.task
        if task.startswith("dna_"):
            return await self.dna.generate(request)
        if task in ("research_plan", "extract_claims", "research_synthesis"):
            return await self.research.generate(request)
        if task in self.fail_tasks:
            raise AIUnavailable("provider down")
        prompt = request.messages[-1].content
        self.prompts.setdefault(task, []).append(prompt)
        self.systems.setdefault(task, []).append(request.system or "")
        markers = re.findall(r'<source id="([CR]\d+)"', prompt)
        if task in self.bad_json_tasks:
            text = "not json"
        elif task == "classify_intent":
            text = json.dumps(
                {
                    "topic": "LinkedIn content and B2B buying",
                    "objective": "Show why B2B marketers should invest in founder-led LinkedIn content.",
                    "audience": "B2B marketing leaders",
                    "tone": "direct, evidence-led",
                    "key_points": ["buyers use LinkedIn", "founder voice"],
                    "research_need": "helpful",
                    "resource_needs": ["case study"],
                    "suggested_mode": self.suggested_mode,
                    "mode_rationale": "The piece interprets evidence about buyer behaviour.",
                }
            )
        elif task == "idea_development":
            cited = [*markers[:2], "R77"]
            angles = [
                {
                    "title": f"Angle {n}",
                    "thesis": f"Thesis {n}: founder-led content moves B2B buyers more than brand pages.",
                    "perspective": "Evidence over intuition",
                    "hook": "Most B2B brands post from the wrong account.",
                    "arguments": ["Buyers trust people", "Founders carry context"],
                    "counterargument": "Brand pages scale; but trust does not.",
                    "examples": cited,
                    "implication": "Move budget to founder content.",
                    "sections": [
                        {"purpose": "Observation", "guidance": "Open with the buyer data.", "evidence": cited},
                        {"purpose": "Interpretation", "guidance": "Explain why people beat pages.", "evidence": []},
                        {"purpose": "Conclusion", "guidance": "Say what to change.", "evidence": []},
                    ],
                }
                for n in range(3)
            ]
            text = json.dumps({"angles": angles, "recommended": 1, "rationale": "Angle 1 is the most specific."})
        elif task == "draft":
            claims = [m for m in markers if m.startswith("C")]
            res = [m for m in markers if m.startswith("R")]
            lines = ["Most B2B brands post from the wrong account."]
            if claims:
                lines.append(f"Buyers say LinkedIn content shapes what they buy [{claims[0]}].")
            if res:
                lines.append(f"Our own launch notes point the same way [{res[0]}].")
            lines.append(f"A study proves founders always win [{INVENTED_MARKER}].")
            lines.append(
                "Here's the thing: people trust people, and a founder carries the context a page never will. "
                "Plain and simple. Move one budget line from the brand page to the founder's voice this quarter."
            )
            text = "\n\n".join(lines)
            if request.stream is not None:
                if self.reset_mid_stream:
                    await request.stream.text("Refused partial text that must be discarded. ")
                    await request.stream.reset()
                for i in range(0, len(text), 25):
                    piece = text[i : i + 25]
                    self.streamed.append(piece)
                    await request.stream.text(piece)
        elif task == "critique":
            text = self._critique(request, prompt)
        elif task == "refine":
            text = self._refine(prompt)
        else:  # pragma: no cover
            text = "{}"
        return GenerationResult(
            text=text,
            model=request.config.model,
            usage=Usage(input_tokens=len(prompt) // 4 + len(request.system or "") // 4, output_tokens=len(text) // 4),
            latency_ms=7,
            stop_reason="end_turn",
        )


def _draft_of(prompt: str) -> str:
    m = re.search(r"<draft>\n(.*)\n</draft>", prompt, re.S)
    return m.group(1) if m else ""


def _critique_text(self: GenerationWriter, request: GenerationRequest, prompt: str) -> str:
    schema = request.json_schema or {}
    keys = schema["properties"]["criteria"]["items"]["properties"]["criterion"]["enum"]
    draft = _draft_of(prompt)
    weak = "Here's the thing" in draft
    criteria = []
    for n, key in enumerate(keys):
        if self.critic_mode == "fail_blocking":
            verdict = "fail"
        elif self.critic_mode == "auto" and n == 0 and weak:
            verdict = "needs_work"
        else:
            verdict = "pass"
        quotes = (
            ["Here's the thing: people trust people", "a sentence that is not in the draft"]
            if verdict != "pass"
            else []
        )
        criteria.append(
            {
                "criterion": key,
                "verdict": verdict,
                "quotes": quotes,
                "explanation": "The reveal is a stock phrase that delays the point." if quotes else "Holds up.",
                "direction": "State the point directly." if quotes else "",
            }
        )
    status = "ready" if all(c["verdict"] == "pass" for c in criteria) else "revise_recommended"
    return json.dumps(
        {
            "overall_assessment": "A clear argument with a weak middle.",
            "strengths": ["Specific opening"],
            "weaknesses": ["Stock reveal"] if status != "ready" else [],
            "revision_status": status,
            "criteria": criteria,
        }
    )


GOOD_EDITS = [
    (
        "Here's the thing: people trust people, and a founder carries the context a page never will.",
        "People trust people, and a founder carries the context a page never will.",
    ),
    ("Plain and simple. Move", "Move"),
    ("A study proves founders always win.", "In my experience, founders earn trust faster than pages do."),
]


def _refine_text(self: GenerationWriter, prompt: str) -> str:
    self.refine_calls += 1
    draft = _draft_of(prompt)
    strict = "changed too much text" in prompt
    edits = []
    if self.refine_mode == "sprawl" or (self.refine_mode == "sprawl_once" and not strict):
        edits.append(
            {
                "find": "Most B2B brands post from the wrong account.",
                "replace": "Most B2B brands, in my long and varied experience across many markets and many "
                "different teams, post from the wrong account entirely and keep doing it every quarter.",
                "issues": ["I1"],
                "rationale": "Rewrote the opening.",
            }
        )
    else:
        for find, replace in GOOD_EDITS:
            if find in draft:
                edits.append({"find": find, "replace": replace, "issues": ["I1"], "rationale": "Targeted fix."})
        if self.refine_mode == "worse":
            edits = [
                {
                    "find": "Here's the thing: people trust people",
                    "replace": "Here's the thing: it's a game-changer, people trust people",
                    "issues": ["I1"],
                    "rationale": "Emphasis.",
                }
            ]
    edits.append({"find": "text that does not exist", "replace": "x", "issues": ["I2"], "rationale": "Bogus."})
    return json.dumps({"edits": edits})


GenerationWriter._critique = _critique_text  # type: ignore[attr-defined]
GenerationWriter._refine = _refine_text  # type: ignore[attr-defined]


@dataclass
class GenerationEnv:
    writer: GenerationWriter
    search: FakeSearch


@pytest.fixture
def gen_env(monkeypatch: pytest.MonkeyPatch) -> GenerationEnv:
    writer = GenerationWriter()
    search = FakeSearch()
    monkeypatch.setattr(registry, "_providers", {})
    registry.register_text_provider(writer)  # type: ignore[arg-type]
    s = get_settings()
    monkeypatch.setattr(s, "anthropic_api_key", SecretStr("test-key"))
    monkeypatch.setattr(s, "dna_min_words", 150)
    monkeypatch.setattr(s, "dna_established_words", 300)
    monkeypatch.setattr(search_mod, "_provider", None)
    search_mod.register_search_provider(search)
    monkeypatch.setattr(research_pipeline, "fetcher_factory", fake_fetcher)
    monkeypatch.setattr(resource_pipeline, "fetcher_factory", fake_fetcher)
    return GenerationEnv(writer, search)


async def generate(account, **body: object) -> dict:  # type: ignore[no-untyped-def]
    payload = {"topic": "LinkedIn content and B2B buying", "content_type": "linkedin_post", **body}
    r = await account.client.post(f"{API}/content/generate", json=payload, headers=account.headers)
    assert r.status_code == 202, r.text
    return r.json()
