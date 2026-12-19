"""Load profiles for NFR-1 (CRUD latency) and NFR-2 (hybrid search latency). See docs/PERFORMANCE.md.

    # NFR-1: 50 signed-in people, about one request a second each (≈50 req/s), mixed reads and writes
    uvx locust -f tests/perf/locustfile.py --headless -H http://127.0.0.1:8200 \\
        -u 50 -r 10 -t 3m --csv tests/perf/results/crud CrudUser

    # NFR-2: hybrid search in the 100k-segment workspace
    uvx locust -f tests/perf/locustfile.py --headless -H http://127.0.0.1:8200 \\
        -u 4 -r 4 -t 2m --csv tests/perf/results/search SearchUser

Accounts come from tests/perf/seed.py; requests are named by route template so results group like the metrics.
"""

from __future__ import annotations

import itertools
import json
import random
from pathlib import Path

from locust import HttpUser, between, constant_throughput, task

ACCOUNTS = json.loads(Path(__file__).with_name(".accounts.json").read_text())
_next_account = itertools.cycle(ACCOUNTS[1:])  # perf-000 holds the 100k-segment library
QUERIES = [
    "trust in B2B buying",
    "how founders write about pricing",
    "proof beats claims",
    "storytelling for thought leadership",
    "audience research before writing",
    "clear calls to action",
    "editing for clarity and rhythm",
    "persuasive structure for a LinkedIn post",
]


class _SignedIn(HttpUser):
    abstract = True
    account: dict[str, str]

    def on_start(self) -> None:
        csrf = self.client.get("/api/v1/auth/csrf", name="/api/v1/auth/csrf").json()["csrf_token"]
        self.headers = {"X-CSRF-Token": csrf}
        r = self.client.post("/api/v1/auth/login", json=self.account, headers=self.headers, name="/api/v1/auth/login")
        r.raise_for_status()


class CrudUser(_SignedIn):
    """A person moving around the app: dashboard, library, drafts, Writing DNA, resources, settings."""

    wait_time = constant_throughput(1)

    def on_start(self) -> None:
        self.account = next(_next_account)
        super().on_start()
        drafts = self.client.get("/api/v1/library?type=draft", name="/api/v1/library").json()["items"]
        self.draft_ids = [d["id"] for d in drafts] or [None]

    @task(4)
    def dashboard(self) -> None:
        self.client.get("/api/v1/dashboard", name="/api/v1/dashboard")

    @task(3)
    def library(self) -> None:
        self.client.get("/api/v1/library", name="/api/v1/library")

    @task(2)
    def library_search(self) -> None:
        self.client.get("/api/v1/library?q=trust&type=draft", name="/api/v1/library")

    @task(3)
    def draft(self) -> None:
        draft_id = random.choice(self.draft_ids)
        if draft_id:
            self.client.get(f"/api/v1/content/{draft_id}", name="/api/v1/content/{draft_id}")

    @task(2)
    def me(self) -> None:
        self.client.get("/api/v1/auth/me", name="/api/v1/auth/me")

    @task(2)
    def dna(self) -> None:
        self.client.get("/api/v1/dna/profile", name="/api/v1/dna/profile")

    @task(2)
    def resources(self) -> None:
        self.client.get("/api/v1/resources", name="/api/v1/resources")

    @task(1)
    def usage(self) -> None:
        self.client.get("/api/v1/account/usage", name="/api/v1/account/usage")

    @task(1)
    def samples(self) -> None:
        self.client.get("/api/v1/dna/samples", name="/api/v1/dna/samples")

    @task(1)
    def save_defaults(self) -> None:
        body = {"default_audience": random.choice(["Founders", "Sales leaders", "Marketers"])}
        self.client.put("/api/v1/account/profile", json=body, headers=self.headers, name="/api/v1/account/profile")


class SearchUser(_SignedIn):
    """Hybrid search (keyword + vector, fused) in the 100k-segment library."""

    wait_time = between(0.5, 1.0)

    def on_start(self) -> None:
        self.account = ACCOUNTS[0]
        super().on_start()

    @task(3)
    def hybrid(self) -> None:
        body = {"query": random.choice(QUERIES), "mode": "hybrid", "limit": 20}
        r = self.client.post("/api/v1/resources/search", json=body, headers=self.headers, name="search hybrid")
        if r.ok and r.json()["mode_used"] != "hybrid":
            r.failure("search fell back to keyword")  # type: ignore[attr-defined]

    @task(1)
    def keyword(self) -> None:
        body = {"query": random.choice(QUERIES), "mode": "keyword", "limit": 20}
        self.client.post("/api/v1/resources/search", json=body, headers=self.headers, name="search keyword")
