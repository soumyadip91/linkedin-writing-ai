# Launch checklist

Sign-off for the ROADMAP Phase 9 exit ("launch checklist signed off"). **Done** items are verified in this
repository (link to the evidence). **At deploy** items can only be done in the hosting accounts and are owned by
the person deploying; each links to the runbook step. Launch when every row is Done or explicitly accepted.

## Product and quality

| Item | Status | Evidence |
|---|---|---|
| Workflows A–H pass end to end in a browser | Done | `frontend/e2e/workflows.spec.ts` (CI `e2e`) |
| WCAG 2.2 AA automated checks on every page | Done | axe in `frontend/e2e/` |
| Backend coverage ≥ 80% (NFR-14) | Done | [phase-9 report](phase-reports/phase-9.md) §2 |
| NFR-1 CRUD latency | Done | p95 110 ms, p99 300 ms at 50 req/s ([PERFORMANCE.md](PERFORMANCE.md)) |
| NFR-2 search latency at 100k passages | Done | hybrid p95 300 ms ([PERFORMANCE.md](PERFORMANCE.md)) |
| Repeat both load tests on staging | At deploy | [PERFORMANCE.md](PERFORMANCE.md) §5–6 |
| Browsers: Chrome/Edge (Chromium) tested; Firefox and Safari (NFR-11) | At deploy | Manual pass on staging; only Chromium runs in CI |

## Security (ASVS L2, [SECURITY.md §13](SECURITY.md))

| Item | Status | Evidence |
|---|---|---|
| Dependency, static-analysis, secret and image scans in CI | Done | `.github/workflows/ci.yml` |
| ZAP baseline scan in CI, findings triaged | Done when the Phase 9 PR's CI is green | `infrastructure/security/zap-baseline.conf` |
| Nonce CSP, HSTS, COOP, COEP, CORP, frame protections | Done | `frontend/src/proxy.ts`, `frontend/next.config.ts` |
| Production config refuses unsafe settings | Done | `app/core/config.py` (`_validate_production_safety`) |
| `TRUSTED_PROXY_HOPS` measured; forged header ignored | At deploy | [deploy.md §3](runbooks/deploy.md) |
| Secrets set only in Render; provider spend limits set | At deploy | [deploy.md §2](runbooks/deploy.md) |
| GitHub: branch protection on `main`, secret scanning and push protection on | At deploy | Repository settings |
| ZAP active (authenticated) scan against staging | At deploy | [SECURITY.md §13.3](SECURITY.md) |
| MFA for admin accounts; external penetration test | Accepted for MVP, before paid launch | [SECURITY.md §13.3](SECURITY.md) |

## Operations

| Item | Status | Evidence |
|---|---|---|
| Metrics endpoint and alert rules with unit tests | Done | `app/core/metrics.py`, `infrastructure/monitoring/` |
| Alert routing to the owner (Grafana Cloud or Prometheus + Alertmanager) | At deploy | `infrastructure/monitoring/prometheus.yml` |
| Error reporting without user content | Done; DSN at deploy | `app/core/error_reporting.py` |
| Runbooks: deploy, incident, restore | Done | [runbooks/](runbooks/) |
| Backup job, encrypted, separate account, object lock, heartbeat | Done (code); at deploy (accounts) | `infrastructure/backup/`, [restore.md](runbooks/restore.md) |
| Restore drill | Done locally (1.6 GB in ≤ 94 s, 3 of 3 identical); repeat on staging | [restore.md §5](runbooks/restore.md) |
| PITR enabled and retention noted | At deploy | [restore.md §2](runbooks/restore.md) |
| Two holders of the backup decryption key | At deploy | [restore.md §1](runbooks/restore.md) |
| Staging deployed from `render.yaml`, post-deploy checks pass | At deploy | [deploy.md §4](runbooks/deploy.md) |

## Privacy and legal

| Item | Status | Evidence |
|---|---|---|
| Export and account deletion | Done | Phase 8 |
| Learning only from the user's own writing (default) | Done | Phase 7/8 decision |
| Privacy policy listing processors (Anthropic, Voyage, Tavily, email, hosting, Sentry) and the 35-day backup window | At deploy (owner) | [SECURITY.md §10](SECURITY.md) |
| Terms of service, rights to uploaded content | At deploy (owner) | — |

**Sign-off:** _name, date_ (owner) · _name, date_ (engineering)
