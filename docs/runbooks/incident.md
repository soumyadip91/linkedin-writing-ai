# Runbook: incidents and alerts

Each alert in [`infrastructure/monitoring/alerts.yml`](../../infrastructure/monitoring/alerts.yml) links to a
section here. Metrics come from the API's `/metrics` endpoint (bearer `METRICS_TOKEN`); the queries below are
run from the API service shell with `psql "$DATABASE_URL"` (strip `+asyncpg`), in a transaction with
`SET LOCAL app.rls_bypass = 'on';` because tables enforce row-level security.

**First five minutes, any incident:** acknowledge the alert; check the Render status page and the providers'
status pages; look at the last deploy (time and commit). If the incident started with a deploy, roll back first
and investigate second ([deploy.md](deploy.md) §6). Never paste user content, tokens or keys into tickets or chat.

**Severity:** SEV1 = users cannot sign in or lose data; SEV2 = a core workflow (drafting, research, uploads)
fails for many users; SEV3 = degraded or a single user. SEV1/SEV2 get a written post-incident review within
5 working days.

## api-down

`ApiDown`: Prometheus cannot scrape the API for 2 minutes.

1. Render → `writing-ai-api` → Events and Logs. Crash loop at start-up usually means configuration: the API
   refuses to start on unsafe production settings and says which (`Unsafe configuration: ...`).
2. A failed pre-deploy migration leaves the old version running; the alert then means the instances
   themselves died (out of memory: raise the plan; or a dependency down: see [database](#database)).
3. Roll back to the last good deploy if the last deploy is the cause.

## high-error-rate

`ApiHighErrorRate`: more than 2% of responses are 5xx for 5 minutes.

1. Find the route: `topk(5, sum by (route) (rate(wi_http_requests_total{status="5xx"}[5m])))`.
2. Sentry (if configured) groups the exceptions; reports carry the request id, never request bodies.
3. Match by request id in logs (`request_id` field). Logs never contain document content.
4. A single route failing after a deploy: roll back. Failing on provider calls: see [provider-outage](#provider-outage).

## slow-api

`ApiSlow`: p95 above 300 ms for 15 minutes (NFR-1), excluding streaming and file transfer routes.

1. Which routes: `histogram_quantile(0.95, sum by (le, route) (rate(wi_http_request_duration_seconds_bucket[5m])))`.
2. Database: `SELECT pid, now() - query_start AS age, state, left(query, 80) FROM pg_stat_activity
   WHERE state <> 'idle' ORDER BY age DESC LIMIT 10;` Long-running queries can be cancelled with
   `SELECT pg_cancel_backend(pid);`.
3. Search routes: the keyword and vector queries filter by an id array on purpose and plan with custom plans
   ([PERFORMANCE.md](../PERFORMANCE.md) §3). A regression there shows as `/api/v1/resources/search` latency.
4. CPU above 70% on the API: add an instance. On the database: scale the plan ([DEVELOPMENT.md §5.2](../DEVELOPMENT.md)).

## database

`DatabaseUnreadableFromApi`: the metrics scrape cannot read job and usage state (3 s statement timeout).

1. Render → database: status, connections, CPU, disk. A full disk stops writes: raise the disk size.
2. Too many connections: each API instance uses `DATABASE_POOL_SIZE` + overflow; workers add more. Reduce pool
   sizes or upgrade the plan.
3. If the database is lost or corrupt, follow [restore.md](restore.md).

## jobs-stuck

`JobsWaitingTooLong`: the oldest pending job on a queue has waited more than 2 minutes.

1. Is the worker for that queue running? (`ai,research,fetch` → `writing-ai-worker-ai`;
   `ingest,maintenance` → `writing-ai-worker-ingest`). Restart it if it is wedged.
2. Redis must be reachable and must not evict (`noeviction`); an evicting broker loses queued messages.
3. The scheduler re-enqueues stale outbox entries (`JOB_OUTBOX_STALE_SECONDS`) and recovers jobs whose heartbeat
   stopped (`JOB_HEARTBEAT_STALE_SECONDS`); confirm exactly one `writing-ai-scheduler` instance is running.
4. Backlog with healthy workers: add worker instances.

## dead-letters

`DeadLetterSpike` (5 or more jobs dead-lettered in an hour) and `JobFailureRate` (over 10% of finished jobs
failed, with at least 20 finished).

```sql
SELECT type, error_code, count(*) FROM background_jobs
WHERE dead_lettered AND finished_at > now() - interval '1 hour' GROUP BY 1, 2 ORDER BY 3 DESC;
```

`error_code` says why without exposing content. Provider codes point to [provider-outage](#provider-outage);
parser codes on uploads usually mean hostile or broken files and are expected in small numbers. A new code after
a deploy is a regression: roll back. Users retry their own work from the app; there is deliberately no bulk
re-run tool, because re-running AI jobs spends money on users' behalf.

## cost-spike

`AiCostPerHourHigh`: AI spend in the last hour above $25 (adjust the threshold to the plan's budget).

```sql
SELECT workspace_id, task, count(*), sum(cost_usd) FROM ai_usage
WHERE created_at > now() - interval '1 hour' GROUP BY 1, 2 ORDER BY 4 DESC LIMIT 10;
```

One workspace dominating: check for abuse (scripted generation). Monthly per-workspace limits
(`GENERATION_MAX_RUNS_PER_MONTH`, `RESEARCH_MAX_RUNS_PER_MONTH`) and the per-request ceiling
(`AI_REQUEST_COST_CEILING_USD`) bound the damage; lower them and redeploy if needed. Spend spread across all
users after a deploy: a prompt or retry regression; roll back. The provider-side monthly limit is the backstop.

## provider-outage

`AiProviderErrors`: more than 2% of AI calls to one provider failed in the last hour.

1. Check the provider's status page (Anthropic, Voyage, Tavily).
2. The product degrades honestly: semantic search falls back to keyword with a notice; generation and research
   report the provider as unavailable rather than producing fake output. No action is needed to keep that
   behaviour.
3. Authentication errors (`error_code` like `auth`): the key was revoked or rotated; update it in the
   `writing-ai-backend` environment group and redeploy.
4. Rate limits: lower worker concurrency for the `ai` queue or raise the provider tier.

## security-incident

Suspected account takeover, leaked key or data exposure.

1. Rotate the affected secret (provider key, `JWT_SECRET`, `METRICS_TOKEN`, storage credentials). Rotating
   `JWT_SECRET` signs every user out.
2. End a user's sessions: the user can sign out other devices in *Account → Sessions*. To do it for them
   (there is no admin endpoint for this yet), in the API shell:
   `UPDATE authentication_sessions SET revoked_at = now(), revoked_reason = 'incident' WHERE user_id = '<id>' AND revoked_at IS NULL;`
   Refresh then fails; an access token already issued stays valid until it expires (`ACCESS_TOKEN_TTL_SECONDS`).
   Rotating `JWT_SECRET` ends those too, for every user.
3. Preserve evidence: `audit_logs` is append-only (a trigger rejects updates and deletes). Export the relevant window before anything else.
4. Personal data breach: the owner decides on notification within 72 hours (GDPR Art. 33) and records the decision.
