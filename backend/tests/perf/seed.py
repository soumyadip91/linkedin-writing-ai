"""Seed realistic accounts for the load test, through the real API (docs/PERFORMANCE.md).

Run against the E2E API server (deterministic writer, in-process jobs, its own `writing_ai_e2e` database):
    uv run python -m tests.e2e.server &          # port 8100
    uv run python -m tests.perf.seed --users 50  # writes tests/perf/.accounts.json (git-ignored)

Each account: verified email, 3 writing samples, 2 note resources, 2 drafts written by the full pipeline (fake
model). Nothing is inserted behind the API's back, so the data has the same shape as production data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx

API = "http://127.0.0.1:8100"
PASSWORD = "perf-test-password-0001"
ACCOUNTS_FILE = Path(__file__).with_name(".accounts.json")
SAMPLE = (
    "I write about selling to people who are tired of being sold to. Last quarter we stopped sending sequences "
    "and started answering the questions buyers actually asked. Replies went up, and so did trust. "
)
NOTE = "# Why founders post\n\nBuyers trust people more than brands. Proof beats claims. " * 12


async def _wait_for_jobs(client: httpx.AsyncClient, run_id: str, timeout: float = 120) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = (await client.get(f"{API}/api/v1/content/runs/{run_id}")).json()
        if run["status"] in ("completed", "failed", "cancelled"):
            return str(run["status"])
        await asyncio.sleep(0.5)
    raise TimeoutError(run_id)


async def make_account(index: int, drafts: int) -> dict[str, str]:
    email = f"perf-{index:03d}@example.com"
    async with httpx.AsyncClient(timeout=60) as client:
        csrf = (await client.get(f"{API}/api/v1/auth/csrf")).json()["csrf_token"]
        headers = {"X-CSRF-Token": csrf}
        login = {"email": email, "password": PASSWORD}
        r = await client.post(f"{API}/api/v1/auth/login", json=login, headers=headers)
        fresh = r.status_code != 200
        if fresh:
            # Registration answers 202 whether or not the address exists, so sign-in decides what to do.
            r = await client.post(
                f"{API}/api/v1/auth/register",
                json={"email": email, "password": PASSWORD, "display_name": f"Perf {index}"},
                headers=headers,
            )
            r.raise_for_status()
            link = (await client.get(f"{API}/__e2e__/email-link", params={"to": email})).json()["url"]
            token = link.split("token=", 1)[1]
            (
                await client.post(f"{API}/api/v1/auth/verify-email", json={"token": token}, headers=headers)
            ).raise_for_status()
            (await client.post(f"{API}/api/v1/auth/login", json=login, headers=headers)).raise_for_status()
        samples = (await client.get(f"{API}/api/v1/dna/samples")).json()
        resources = (await client.get(f"{API}/api/v1/resources")).json()
        have = (await client.get(f"{API}/api/v1/library", params={"type": "draft"})).json()["total"]
        n_samples = len(samples["items"] if isinstance(samples, dict) else samples)
        n_resources = (
            resources.get("total", len(resources.get("items", []))) if isinstance(resources, dict) else len(resources)
        )
        # Top up whatever an earlier, interrupted run left out.
        for i in range(n_samples, 3):
            body = {"body": f"Sample {i}. " + SAMPLE * 4, "content_type": "linkedin_post", "authorship": "me"}
            (await client.post(f"{API}/api/v1/dna/samples", json=body, headers=headers)).raise_for_status()
        for i in range(n_resources, 2):
            note = {"title": f"Notes {index}-{i}", "body": f"Note {index}-{i}. " + NOTE}
            (await client.post(f"{API}/api/v1/resources/notes", json=note, headers=headers)).raise_for_status()
        for i in range(have, drafts):
            payload = {
                "topic": f"Trust in B2B buying, part {i + 1}",
                "content_type": "linkedin_post",
                "max_refinement_cycles": 0,
            }
            r = await client.post(f"{API}/api/v1/content/generate", json=payload, headers=headers)
            r.raise_for_status()
            await _wait_for_jobs(client, r.json()["run"]["id"])
    return {"email": email, "password": PASSWORD}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--drafts", type=int, default=2)
    args = parser.parse_args()
    started = time.monotonic()
    accounts = []
    # A few at a time: the E2E server runs jobs one by one.
    for batch in range(0, args.users, 5):
        accounts += await asyncio.gather(
            *(make_account(i, args.drafts) for i in range(batch, min(batch + 5, args.users)))
        )
        print(f"seeded {len(accounts)}/{args.users}", flush=True)
    ACCOUNTS_FILE.write_text(json.dumps(accounts, indent=1))
    print(f"done in {time.monotonic() - started:.0f}s -> {ACCOUNTS_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
