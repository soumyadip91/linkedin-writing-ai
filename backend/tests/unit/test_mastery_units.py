"""Pure functions of the PWM publish gate, and the integrity of the seed corpus files."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.intelligence.professional_mastery.publish import chunk_text, decide, per_query_regressions
from app.intelligence.professional_mastery.seeding import SEED_DIR
from app.models.mastery import KNOWLEDGE_KINDS, KnowledgeItemVersion


def _run(mean: float | None, recalls: dict[str, float] | None = None) -> dict:
    recalls = recalls or {}
    return {
        "mean_recall": mean,
        "queries": [
            {"id": k, "query": k, "status": "evaluated", "recall": v, "missing": []} for k, v in recalls.items()
        ],
    }


def test_chunk_text_is_self_contained() -> None:
    v = KnowledgeItemVersion(
        title="Lead with the answer",
        principle="Put the conclusion first.",
        explanation="Busy readers stop early.",
        application="Write the ask in the first sentence.",
        examples=["We need a decision by Friday."],
        limitations="Not for bad news without context.",
    )
    text = chunk_text(v)
    for part in (
        "Lead with the answer",
        "Principle: Put",
        "Explanation:",
        "Application:",
        "Examples: We need",
        "Limitations:",
    ):
        assert part in text


def test_chunk_text_omits_empty_sections() -> None:
    v = KnowledgeItemVersion(title="T", principle="P", explanation="E", application="A", examples=[], limitations="")
    assert "Examples" not in chunk_text(v) and "Limitations" not in chunk_text(v)


def test_decide_allows_first_publication_above_floor() -> None:
    assert decide(_run(0.9), None) is None


def test_decide_blocks_below_floor() -> None:
    reason = decide(_run(0.4), None)
    assert reason and "below the minimum" in reason


def test_decide_blocks_regression_beyond_tolerance() -> None:
    reason = decide(_run(0.8), _run(0.9))
    assert reason and "fell from 0.90 to 0.80" in reason


def test_decide_tolerates_small_dips_and_no_evaluable_queries() -> None:
    assert decide(_run(0.87), _run(0.9)) is None
    assert decide(_run(None), _run(0.9)) is None


def test_per_query_regressions_lists_only_drops() -> None:
    out = per_query_regressions(_run(0.5, {"a": 0.5, "b": 1.0}), _run(1.0, {"a": 1.0, "b": 1.0}))
    assert [r["query"] for r in out] == ["a"]
    assert per_query_regressions(_run(0.5, {"a": 0.5}), None) == []


def _load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


def test_seed_corpus_is_consistent() -> None:
    taxonomy = _load(SEED_DIR / "taxonomy.yaml")
    skills = {f"{d['slug']}/{s['slug']}" for d in taxonomy["domains"] for s in d["skills"]}
    assert len(taxonomy["domains"]) == 10
    modes = _load(SEED_DIR / "modes.yaml")["modes"]
    mode_slugs = {m["slug"] for m in modes}
    assert len(modes) == 10
    for m in modes:
        for ref in m["skills"]["required"] + m["skills"].get("optional", []):
            assert ref in skills, (m["slug"], ref)
        assert any(c.get("blocking") for c in m["rubric"]["criteria"]), m["slug"]
    slugs: set[str] = set()
    for path in sorted((SEED_DIR / "knowledge").glob("*.yaml")):
        data = _load(path)
        for item in data["items"]:
            assert item["slug"] not in slugs, item["slug"]
            slugs.add(item["slug"])
            assert item["slug"].startswith(data["domain"] + ".")
            assert f"{data['domain']}/{item['skill']}" in skills, item["slug"]
            assert item["kind"] in KNOWLEDGE_KINDS and item["kind"] != "research_finding"
            for key in ("title", "principle", "explanation", "application", "limitations"):
                assert isinstance(item.get(key, ""), str), (item["slug"], key)
            assert all(isinstance(e, str) for e in item.get("examples", []))
            assert set(item.get("modes", [])) <= mode_slugs
    golden = _load(SEED_DIR / "golden.yaml")["queries"]
    for q in golden:
        assert set(q["expect"]) <= slugs, q["query"]
        assert q.get("mode") is None or q["mode"] in mode_slugs


@pytest.mark.parametrize("domain", ["copywriting", "storytelling", "linkedin-writing", "business-writing"])
def test_every_listed_domain_has_knowledge(domain: str) -> None:
    assert _load(SEED_DIR / "knowledge" / f"{domain}.yaml")["items"]


def _nulls(node: object, path: str = "") -> list[str]:
    """YAML flow mappings split unquoted commas into extra keys with null values; none may exist."""
    if isinstance(node, dict):
        return [f"{path}/{k}" for k, v in node.items() if v is None and k != "mode"] + [
            p for k, v in node.items() for p in _nulls(v, f"{path}/{k}")
        ]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in _nulls(v, f"{path}[{i}]")]
    return []


def test_seed_files_have_no_values_split_by_commas() -> None:
    files = [SEED_DIR / "taxonomy.yaml", SEED_DIR / "modes.yaml", SEED_DIR / "golden.yaml"]
    files += sorted((SEED_DIR / "knowledge").glob("*.yaml"))
    for path in files:
        assert _nulls(_load(path)) == [], path.name
    taxonomy = _load(SEED_DIR / "taxonomy.yaml")
    for d in taxonomy["domains"]:
        for s in d["skills"]:
            assert set(s) == {"slug", "name", "description"}, s
    for m in _load(SEED_DIR / "modes.yaml")["modes"]:
        for c in m["rubric"]["criteria"]:
            assert set(c) <= {"key", "name", "description", "guidance", "blocking"}, c
