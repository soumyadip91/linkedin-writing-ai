"""Unit tests for research logic that does not need a database: tiers, clustering, status rules, brief, search."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from app.domain.research.analysis import (
    Evidence,
    build_claims,
    cluster,
    decide_status,
    parse_claims,
    sanity_flags,
    verify_quote,
)
from app.domain.research.brief import ClaimView, SourceView, deterministic_content, render_markdown, validate_synthesis
from app.domain.research.search import SearchError, SearchHit, TavilyProvider
from app.domain.research.service import fallback_plan, parse_plan, select_sources
from app.domain.research.sources import assess, owner_domain

TODAY = date(2026, 12, 16)


def ev(claim: str, owner: str, tier: int = 3, *, verified: bool = True, **kw: object) -> Evidence:
    return Evidence(
        source_key=hash(owner) % 1000,
        owner_domain=owner,
        tier=tier,
        published_at=kw.pop("published_at", None),  # type: ignore[arg-type]
        claim=claim,
        claim_type=str(kw.pop("claim_type", "fact")),
        quote="q" * 30,
        verified=verified,
        span=(0, 30) if verified else None,
        **kw,  # type: ignore[arg-type]
    )


# ------------------------------------------------------------------------------------------ sources


@pytest.mark.parametrize(
    ("url", "owner"),
    [
        ("https://www.bbc.co.uk/news/x", "bbc.co.uk"),
        ("https://news.example.com/a", "example.com"),
        ("https://example.com", "example.com"),
        ("https://data.gov.uk/dataset", "data.gov.uk"),
        ("https://WWW.Reuters.com/x", "reuters.com"),
    ],
)
def test_owner_domain(url: str, owner: str) -> None:
    assert owner_domain(url) == owner


@pytest.mark.parametrize(
    ("url", "tier"),
    [
        ("https://www.bls.gov/x", 1),
        ("https://stats.oecd.org/x", 1),
        ("https://www.cam.ac.uk/research", 1),
        ("https://cs.stanford.edu/paper", 1),
        ("https://www.reuters.com/x", 2),
        ("https://hbr.org/2025/article", 2),
        ("https://acme-software.com/blog", 3),
        ("https://medium.com/@me/post", 4),
        ("https://someone.substack.com/p/x", 4),
        ("https://www.reddit.com/r/x", 4),
    ],
)
def test_authority_tiers_carry_a_reason(url: str, tier: int) -> None:
    result = assess(url)
    assert result.tier == tier
    assert result.reason


# -------------------------------------------------------------------------------------------- claims


def test_parse_claims_validates_and_caps() -> None:
    raw = json.dumps(
        {
            "claims": [
                {"claim": "A fact.", "type": "fact", "quote": "the quote", "value": 3, "unit": "%", "entities": ["X"]},
                {"claim": "A stat.", "type": "statistic", "quote": "q", "value": "1,200", "unit": "%"},
                {"claim": "Bad type.", "type": "rumour", "quote": "q"},
                {"claim": "", "type": "fact", "quote": "q"},
                "not an object",
                {"claim": "Over cap.", "type": "fact", "quote": "q"},
            ]
        }
    )
    claims = parse_claims("Here you go: " + raw, max_claims=2)
    assert [c["claim"] for c in claims] == ["A fact.", "A stat."]
    assert claims[0]["value"] is None  # values only for statistics
    assert claims[1]["value"] == 1200.0 and claims[1]["unit"] == "percent"
    assert parse_claims("no json", 5) == []


def test_verify_quote_requires_exact_text_after_normalisation() -> None:
    body = "Revenue grew “faster than expected” — up 12% year on year, the company said."
    assert verify_quote(body, 'Revenue grew "faster than expected" - up 12% year on year') is not None
    assert verify_quote(body, "Revenue grew slower than expected, down 12% year on year") is None
    assert verify_quote(body, "up 12%") is None  # too short to prove anything


def test_clustering_groups_same_claim_and_separates_units() -> None:
    items = [
        ev("Most buyers read LinkedIn content weekly", "a.com"),
        ev("Most buyers read LinkedIn content every week", "b.com"),
        ev("Buyers share of budget on events", "c.com", claim_type="statistic", value=10.0, unit="percent"),
        ev("Buyers share of budget on events", "d.com", claim_type="statistic", value=10.0, unit="usd"),
        ev("A completely different statement about hiring", "e.com"),
    ]
    assert cluster(items) == [[0, 1], [2], [3], [4]]


def test_status_rules() -> None:
    assert decide_status([ev("x", "a.com", verified=False)], TODAY, 0.2)[0] == "unverified"
    assert decide_status([ev("x", "a.com"), ev("x", "b.com")], TODAY, 0.2)[0] == "supported"
    assert decide_status([ev("x", "a.com"), ev("x", "a.com")], TODAY, 0.2)[0] == "single_source"
    assert decide_status([ev("x", "bls.gov", tier=1)], TODAY, 0.2)[0] == "supported"
    # Unverified evidence never counts towards corroboration.
    assert decide_status([ev("x", "a.com"), ev("x", "b.com", verified=False)], TODAY, 0.2)[0] == "single_source"
    stats = [
        ev("s", "a.com", claim_type="statistic", value=40.0, unit="percent"),
        ev("s", "b.com", claim_type="statistic", value=44.0, unit="percent"),
    ]
    assert decide_status(stats, TODAY, 0.2)[0] == "supported"  # within tolerance
    stats.append(ev("s", "c.com", claim_type="statistic", value=75.0, unit="percent"))
    status, reason = decide_status(stats, TODAY, 0.2)
    assert status == "conflicting" and "75" in reason
    old = [ev("x", "a.com", published_at=date(2019, 1, 1)), ev("x", "b.com", published_at=date(2020, 1, 1))]
    assert decide_status(old, TODAY, 0.2)[0] == "outdated"


def test_sanity_flags() -> None:
    bad = ev("s", "a.com", claim_type="statistic", value=140.0, unit="percent", as_of="2031")
    assert sanity_flags(bad, TODAY) == ["percent_out_of_range", "future_date"]
    assert sanity_flags(ev("s", "a.com", claim_type="statistic"), TODAY) == ["value_missing", "unit_missing"]


def test_build_claims_orders_by_evidence_and_prefers_verified_authoritative_wording() -> None:
    items = [
        ev("Founders get more engagement than company pages", "blog.com", tier=3),
        ev("Founders get more engagement than company pages overall", "reuters.com", tier=2),
        ev("Invented claim", "x.com", verified=False),
    ]
    claims = build_claims(items, TODAY, 0.2)
    assert [c.status for c in claims] == ["supported", "unverified"]
    assert claims[0].statement.endswith("overall")  # from the T2 source
    assert claims[0].verified_count == 2


# --------------------------------------------------------------------------------------------- brief


def _views() -> list[ClaimView]:
    return [
        ClaimView(1, "Supported claim.", "fact", "supported", "r", None, None, None, (), (1, 2), (1, 2)),
        ClaimView(2, "A stat.", "statistic", "conflicting", "values differ", 42.0, "percent", "2025", (), (1,), (1,)),
        ClaimView(3, "Invented.", "fact", "unverified", "not found", None, None, None, (), (), (2,)),
    ]


def test_validate_synthesis_drops_unknown_and_unverified_references() -> None:
    raw = json.dumps(
        {
            "summary": {"text": "Summary.", "claim_ids": [1, 3, 99]},
            "key_findings": [
                {"text": "Good.", "claim_ids": [1]},
                {"text": "Cites only an unverified claim.", "claim_ids": [3]},
                {"text": "Cites nothing real.", "claim_ids": [42]},
                {"text": "Bool is not an id.", "claim_ids": [True]},
            ],
            "perspectives": [],
            "arguments": "not a list",
            "content_angles": [{"text": "Angle.", "claim_ids": [2]}],
            "gaps": ["Gap", 5],
        }
    )
    content, dropped = validate_synthesis(raw, _views())
    assert content is not None
    assert content["summary"]["claim_ids"] == [1]
    assert [i["text"] for i in content["key_findings"]] == ["Good."]
    assert dropped == 3
    assert content["arguments"] == []
    assert content["gaps"] == ["Gap"]
    assert validate_synthesis(json.dumps({"summary": None, "key_findings": []}), _views())[0] is None


def test_render_markdown_uses_only_stored_urls_and_labels_unverified() -> None:
    content = {
        "summary": {"text": "See [phish](http://evil.example) <script>x</script>", "claim_ids": [1]},
        "key_findings": [{"text": "Finding.", "claim_ids": [1, 2]}],
        "perspectives": [],
        "arguments": [],
        "content_angles": [],
        "gaps": ["Unknown size effect."],
    }
    sources = [
        SourceView(1, "Report [2025]", "https://www.bls.gov/report", "bls.gov", 1, date(2025, 5, 1)),
        SourceView(2, "Blog", "https://blog.example.com/p", "example.com", 3, None),
    ]
    md = render_markdown("Topic", content, _views(), sources, generated_by="ai")
    assert "](http://evil" not in md and "<script>" not in md
    assert "(<https://www.bls.gov/report>)" in md
    assert "| A stat. [C2] | 42% | 2025 | Conflicting | [1] |" in md
    assert "## Conflicting evidence" in md
    unverified = md.split("## Unverified (do not use as fact)")[1]
    assert "C3: Invented." in unverified
    assert "Invented." not in md.split("## Unverified")[0]
    assert "_(Conflicting, Supported)_" in md


def test_deterministic_content_never_cites_unverified_claims() -> None:
    content = deterministic_content(_views())
    cited = {i for item in content["key_findings"] for i in item["claim_ids"]}
    assert cited == {1}
    assert "without AI synthesis" in content["summary"]["text"]


# --------------------------------------------------------------------------------------- plan/select


def test_plans() -> None:
    plan = fallback_plan("  AI   in hiring ", ["Is it fair?", "Is it fair?"], 4)
    assert [p.query for p in plan] == [
        "AI in hiring",
        "Is it fair?",
        "AI in hiring statistics data",
        "AI in hiring research study",
    ]
    raw = json.dumps({"queries": [{"query": "ok query", "angle": "recent"}, {"query": "x"}, {"query": "OK QUERY"}]})
    assert [p.query for p in parse_plan(raw, 5)] == ["ok query"]


def test_select_sources_dedupes_caps_per_owner_and_rejects_unsafe_urls() -> None:
    urls = [
        "https://a.example.com/1",
        "https://b.example.com/2",
        "https://c.example.com/3",  # third from the same owner: capped
        "https://www.bls.gov/x",
        "https://www.bls.gov/x",  # duplicate
        "http://127.0.0.1/admin",  # private address
        "ftp://files.example.org/x",  # unsupported scheme
        "https://medium.com/@a/b",
    ]
    hits = [("q", SearchHit(url=u, title=None, snippet=None, published_at=None, rank=i)) for i, u in enumerate(urls, 1)]
    chosen = select_sources(hits, 10, TODAY)
    picked = [c.url for c in chosen]
    assert picked[0] == "https://www.bls.gov/x"  # T1 ranks first
    assert sum(1 for c in chosen if c.owner_domain == "example.com") == 2
    assert not any("127.0.0.1" in u or u.startswith("ftp") for u in picked)
    assert len(picked) == len(set(picked)) == 4
    assert len(select_sources(hits, 2, TODAY)) == 2


# -------------------------------------------------------------------------------------------- search


async def test_tavily_request_shape_and_parsing() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://a.com/x",
                        "title": "A",
                        "content": "snippet",
                        "score": 0.9,
                        "published_date": "2025-04-02",
                    },
                    {"url": 5},
                    {"title": "no url"},
                    {"url": "https://b.com/y", "published_date": "not a date"},
                ]
            },
        )

    provider = TavilyProvider("tvly-test", "https://api.tavily.test/", 5, transport=httpx.MockTransport(handler))
    hits = await provider.search("b2b buyers", max_results=50, recency_days=30)
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://api.tavily.test/search"
    assert seen[0].headers["authorization"] == "Bearer tvly-test"
    assert body["max_results"] == 20 and body["time_range"] == "month" and body["search_depth"] == "basic"
    assert body["include_raw_content"] is False
    assert [h.url for h in hits] == ["https://a.com/x", "https://b.com/y"]
    assert hits[0].published_at == date(2025, 4, 2) and hits[1].published_at is None


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "search_auth", False),
        (429, "search_rate_limited", True),
        (503, "search_unavailable", True),
        (400, "search_failed", False),
    ],
)
async def test_tavily_error_mapping(status: int, code: str, retryable: bool) -> None:
    provider = TavilyProvider(
        "k", "https://api.tavily.test", 5, transport=httpx.MockTransport(lambda r: httpx.Response(status))
    )
    with pytest.raises(SearchError) as info:
        await provider.search("q", max_results=5, recency_days=None)
    assert info.value.code == code and info.value.retryable is retryable
