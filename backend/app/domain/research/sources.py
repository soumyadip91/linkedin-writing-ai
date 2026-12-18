"""Source evaluation: owner domain (for independence) and authority tier (for weighting).

Tiers are a transparent heuristic, not a truth score. Every source carries the reason for its tier so the user can
see why it was ranked as it was.

- T1 primary/official: government, intergovernmental bodies, universities, central banks, regulators, statistical
  agencies, peer-reviewed publishers and established research institutes.
- T2 established editorial: major news organisations and professional publications with editorial standards.
- T3 general: company sites, trade press, blogs of known organisations (the default).
- T4 user-generated: forums, Q&A, social platforms and self-publishing platforms.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

# Second-level public suffixes we see often. A full public-suffix list is not needed: getting the registrable
# domain slightly wrong only weakens the "independent sources" check, and it errs towards treating two hosts as
# the same owner (the conservative direction) for unknown multi-label suffixes.
MULTI_LABEL_SUFFIXES = frozenset(
    {
        "co.uk", "ac.uk", "gov.uk", "org.uk", "nhs.uk", "ltd.uk", "plc.uk",
        "com.au", "net.au", "org.au", "edu.au", "gov.au",
        "co.nz", "govt.nz", "ac.nz", "org.nz",
        "co.in", "gov.in", "ac.in", "nic.in", "org.in",
        "co.jp", "ac.jp", "go.jp", "or.jp",
        "com.br", "gov.br", "org.br",
        "com.cn", "gov.cn", "edu.cn",
        "co.za", "gov.za", "ac.za",
        "com.sg", "gov.sg", "edu.sg",
        "com.mx", "gob.mx",
        "co.kr", "go.kr", "ac.kr",
        "gc.ca", "europa.eu",
    }
)  # fmt: skip

T1_DOMAINS = frozenset(
    {
        "who.int", "un.org", "oecd.org", "worldbank.org", "imf.org", "wto.org", "ilo.org", "europa.eu",
        "census.gov", "bls.gov", "sec.gov", "nih.gov", "cdc.gov", "federalreserve.gov", "ons.gov.uk",
        "nber.org", "pewresearch.org", "brookings.edu", "rand.org", "nature.com", "science.org",
        "thelancet.com", "nejm.org", "bmj.com", "jamanetwork.com", "arxiv.org", "ssrn.com", "doi.org",
        "ncbi.nlm.nih.gov", "pubmed.ncbi.nlm.nih.gov", "ecb.europa.eu", "bis.org",
    }
)  # fmt: skip
T2_DOMAINS = frozenset(
    {
        "reuters.com", "apnews.com", "bbc.co.uk", "bbc.com", "ft.com", "economist.com", "nytimes.com",
        "wsj.com", "bloomberg.com", "theguardian.com", "washingtonpost.com", "hbr.org", "mckinsey.com",
        "sloanreview.mit.edu", "forbes.com", "fortune.com", "cnbc.com", "axios.com", "theatlantic.com",
        "npr.org", "techcrunch.com", "wired.com", "gartner.com", "deloitte.com", "pwc.com", "bcg.com",
    }
)  # fmt: skip
T4_DOMAINS = frozenset(
    {
        "medium.com", "quora.com", "reddit.com", "substack.com", "blogspot.com", "wordpress.com",
        "tumblr.com", "x.com", "twitter.com", "facebook.com", "instagram.com", "tiktok.com", "youtube.com",
        "linkedin.com", "pinterest.com", "answers.com", "wikihow.com", "fandom.com", "stackexchange.com",
    }
)  # fmt: skip
T1_SUFFIXES = (".gov", ".mil", ".edu", ".int", ".gov.uk", ".ac.uk", ".gov.au", ".edu.au", ".gc.ca", ".europa.eu")


@dataclass(frozen=True)
class TierAssessment:
    tier: int
    reason: str


def host_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def owner_domain(url: str) -> str:
    """Registrable domain of a URL (e.g. news.bbc.co.uk -> bbc.co.uk)."""
    host = host_of(url)
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    if ".".join(labels[-2:]) in MULTI_LABEL_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _matches(host: str, domains: frozenset[str]) -> str | None:
    for domain in domains:
        if host == domain or host.endswith("." + domain):
            return domain
    return None


def assess(url: str) -> TierAssessment:
    host = host_of(url)
    if domain := _matches(host, T4_DOMAINS):
        return TierAssessment(4, f"User-generated or self-published platform ({domain})")
    if domain := _matches(host, T1_DOMAINS):
        return TierAssessment(1, f"Primary or official source ({domain})")
    for suffix in T1_SUFFIXES:
        if host.endswith(suffix):
            return TierAssessment(1, f"Government, academic or intergovernmental domain ({suffix})")
    if domain := _matches(host, T2_DOMAINS):
        return TierAssessment(2, f"Established publication or research firm ({domain})")
    return TierAssessment(3, "General web source (no authority signal)")
