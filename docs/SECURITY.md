# Security and Privacy Model

**Status:** Phase 0 draft, awaiting approval
**Blueprint section covered:** 14 (Security and privacy model)
**Verification baseline:** OWASP ASVS 4.0 Level 2, OWASP Top 10 (2021) and OWASP Top 10 for LLM Applications (2025) as threat checklists.

---

## 1. Assets and trust boundaries

| Asset | Sensitivity | Why |
|---|---|---|
| User writing samples, drafts, notes, private resources | High | Unpublished thinking, business plans, personal stories |
| Writing DNA profile | High | A behavioural model of a person's writing |
| Credentials, sessions | Critical | Account takeover |
| Provider API keys | Critical | Financial abuse, data access |
| Global PWM knowledge | Medium | Integrity matters (poisoning would affect all users) |
| Audit logs | Medium | Forensics; must be tamper-resistant |

```mermaid
flowchart LR
  subgraph Untrusted
    U[Browser]
    UP[Uploaded files]
    WEB[External web pages]
    SR[Search results]
    LLMOUT[LLM outputs]
  end
  subgraph Trusted["Trusted zone"]
    API[API]
    WK[Workers]
    DB[(PostgreSQL)]
  end
  subgraph Isolated["Isolated egress zone"]
    F[Fetcher]
  end
  U -->|TB1: HTTPS, auth, CSRF| API
  UP -->|TB2: validation, sandboxed parsing| WK
  WEB -->|TB3: SSRF controls| F
  F --> WK
  SR --> WK
  LLMOUT -->|TB4: schema validation, never executed| WK
  API --> DB
  WK --> DB
```

Everything crossing a boundary is treated as untrusted data, including LLM output.

## 2. Threat model (STRIDE summary)

| Threat | Example | Primary controls |
|---|---|---|
| Spoofing | Credential stuffing, session theft | Argon2id hashing, breached-password check (k-anonymity HIBP range API, optional), rate limits and lockout, httpOnly cookies, refresh rotation with reuse detection, 2FA in V1 |
| Tampering | Modifying another user's resource via ID guessing; poisoning global knowledge | Workspace-scoped repositories + RLS, UUIDv7 IDs, PWM approval workflow with author ≠ approver, immutable versions |
| Repudiation | Disputed deletion or export | Append-only audit log with request ID, actor, IP |
| Information disclosure | Cross-tenant retrieval, logs containing content, prompt injection exfiltration | Retrieval gateway requires scope, RLS, log redaction, no LLM tools with data access, output encoding |
| Denial of service | Huge PDFs, zip bombs, expensive generation loops | Size/page limits, parser timeouts and memory limits, per-user quotas and concurrency caps, cost ceilings per request |
| Elevation of privilege | Calling admin endpoints, mass assignment | RBAC dependency on every admin route, explicit Pydantic input schemas (no ORM binding from raw input), server-side role checks only |

## 3. Authentication and sessions (decision D-05)

- **Passwords:** Argon2id (`argon2-cffi`, parameters per OWASP: memory ≥ 19 MiB, iterations ≥ 2, parallelism 1, tuned to ~200–400 ms on production hardware). Minimum 12 characters, no composition rules, block top common/breached passwords.
- **Tokens:**
  - Access token: signed JWT (EdDSA or HS256 with a 256-bit secret from the secret store), 10-minute lifetime, claims limited to `sub`, `ws`, `roles`, `sid`, `exp`, `jti`. Stored in `__Host-access` cookie (`Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`).
  - Refresh token: 256-bit random opaque value, stored hashed in `authentication_sessions`, 14-day sliding lifetime, 30-day absolute, rotated on every use; reuse of a rotated token revokes the entire family (theft detection).
  - Logout and password change revoke sessions server-side; access tokens are short enough that a denylist is only kept for the `sid` of revoked sessions until expiry.
- **CSRF:** SameSite=Lax plus double-submit token (`X-CSRF-Token` header must match the `csrf` cookie) on every state-changing request; `Origin`/`Referer` check as a third layer.
- **Email verification** before AI features; **password reset** tokens hashed, 30-minute expiry, single use, generic responses.
- **Account enumeration:** identical responses and timing for existing and non-existing emails on register, login, and reset.

## 4. Authorization

- RBAC: `user`, `admin`, `support` with permission codes; checked by FastAPI dependencies on routers, never in the frontend only.
- Object-level authorization: every repository method takes a `WorkspaceScope` derived from the authenticated session; queries always include `workspace_id`; PostgreSQL RLS enforces the same rule (see DATABASE.md section 6).
- Cross-workspace access returns 404.
- Tenant-isolation test suite: for every endpoint, user B attempts to read, update, delete, search, and reference user A's objects; all must fail. This runs in CI and blocks merges.

## 5. Input, file, and URL safety

### 5.1 Input validation
Pydantic models with strict types, length limits, enum allowlists, and `extra="forbid"`. Rich text from the editor is stored as structured JSON (Tiptap schema), validated against an allowlist of node and mark types; HTML is never stored from the client.

### 5.2 Output encoding and XSS
React escapes by default; no `dangerouslySetInnerHTML` except through a single sanitizer component (DOMPurify with a strict allowlist) used for rendering extracted resource previews. Content-Security-Policy with nonces, `default-src 'self'`, no inline scripts, `frame-ancestors 'none'`.

### 5.3 File uploads
- Extension allowlist plus magic-byte detection must agree; reject polyglots and mismatches.
- Size and page limits; PDF parsing with time and memory limits in a subprocess (resource limits via `setrlimit`), killed on timeout.
- DOCX: reject macro-enabled formats (`.docm`), check uncompressed size and entry count before parsing (zip-bomb defence), use `defusedxml`.
- Files stored in a private bucket under random keys (`ws/{workspace_id}/{uuid}`), never served from our domain directly; downloads through presigned URLs (5-minute expiry) with `Content-Disposition: attachment`.
- Optional ClamAV scan stage (configurable; recommended once public sign-up opens).

### 5.4 SSRF-safe fetching (URL imports and research)
1. Allow only `http` and `https`; reject credentials in URLs, non-standard ports outside 80/443 (configurable allowlist), and IP-literal hosts in private ranges.
2. Resolve DNS in the fetcher; reject if **any** resolved address is loopback, private (RFC 1918), link-local (incl. `169.254.169.254` metadata), CGNAT (100.64/10), unique-local IPv6 (fc00::/7), IPv4-mapped IPv6, multicast, or reserved.
3. Connect to the validated IP (pinning) with the original Host/SNI to defeat DNS rebinding.
4. Follow redirects manually (max 5); re-run steps 1–3 for every hop.
5. Limits: connect timeout 5 s, total 20 s, response size 10 MB, content-type allowlist (HTML, PDF, plain text, Markdown).
6. Respect `robots.txt` for our declared user agent; no login, cookie, or paywall circumvention; a 401/402/403 or detected paywall yields `paywalled_or_login` failure.
7. The fetcher runs as a separate worker pool with egress through a proxy that also enforces the private-range denylist (defense in depth), and a database role limited to writing fetch results.

## 6. LLM-specific security (prompt injection and data leakage)

| Risk (OWASP LLM Top 10) | Control |
|---|---|
| LLM01 Prompt injection (direct and indirect via documents/web) | Orchestrator is code-driven; the model has no tools that access data, network, or other users. Retrieval scope is decided by code before the call. Untrusted content is delimited, labelled, escaped, and placed after instructions. System prompts instruct the model to treat source blocks as data. Hidden text, HTML comments, zero-width characters are stripped during cleaning. A lightweight injection detector flags suspicious passages (e.g. "ignore previous instructions") and down-ranks them; findings are logged, not silently dropped |
| LLM02 Sensitive information disclosure | Only the current workspace's data can be retrieved into a prompt; no cross-user context assembly is possible by construction. System prompts contain no secrets |
| LLM05 Improper output handling | LLM output is validated against Pydantic schemas, rendered as text or validated editor JSON, never executed, never used to build SQL or URLs. URLs in drafts must come from the claim ledger or resources |
| LLM06 Excessive agency | No autonomous actions; no write tools; publishing to external services is out of scope |
| LLM04 Data and model poisoning | Global PWM changes require review and approval; user content never flows into global knowledge |
| LLM10 Unbounded consumption | Token budgets per slot, per-request cost ceiling, per-user quotas and concurrency caps, max refinement cycles |
| LLM09 Misinformation | Claim ledger with verified quotes, critic claim check, unsupported claims flagged as blocking |

## 7. Secrets and configuration

- Secrets only in environment variables injected by the platform's secret store (e.g. Render/Railway secret env, AWS Secrets Manager or SSM in V2). `.env` files are git-ignored; `.env.example` contains names and safe placeholders only.
- `gitleaks` pre-commit hook and CI scan; GitHub secret scanning and push protection enabled on the repository.
- Separate keys per environment; provider keys scoped to minimal permissions where the provider supports it; rotation procedure documented; spend limits set at each AI provider.
- The frontend never receives provider keys; all AI calls are server-side.

## 8. Transport and headers

- HTTPS only (HSTS `max-age=31536000; includeSubDomains`, preload after stabilization). TLS terminated at the platform edge; internal traffic on private networks.
- Headers: CSP (above), `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` minimal, `Cross-Origin-Opener-Policy: same-origin`.
- CORS: explicit allowlist of the frontend origin(s), credentials allowed only for those origins, no wildcard.

## 9. Logging, audit, and monitoring

- Structured logs with redaction (passwords, tokens, cookies, `Authorization`, document text, prompts, completions). Prompts and completions are stored only in the database records that the user owns (e.g. `generation_steps.output`), not in logs.
- Audit events: login success/failure, password change/reset, session revocation, role change, data export, account deletion, DNA deletion, PWM approvals, admin break-glass access.
- Alerts: spikes in 401/403/404 per user (enumeration), refresh-token reuse, SSRF-blocked attempts, dead-letter rate, AI cost anomalies per user.

## 10. Privacy

| Principle | Implementation |
|---|---|
| Data minimisation | Collect email, display name, optional headline/industry; no LinkedIn scraping |
| Purpose limitation | User content used only to serve that user; never for shared model training unless `ai_training_opt_in = true` (default false), and even then only after a separate consent flow (not built in MVP) |
| Third-party processors | AI providers, embedding provider, search provider, email, hosting, error tracking listed in the privacy policy; provider API terms reviewed for training and retention (commercial APIs typically do not train on API data by default; retention windows differ by provider and are documented per provider in decision D-02) |
| Access and portability | Full export (JSON, Markdown, originals) |
| Erasure | DNA deletion, resource deletion, account deletion with defined timelines; backups expire within 35 days |
| Search queries | Research queries sent to the search provider contain the user's topic; the UI states this; no personal identifiers are added |
| Data residency | Single region in MVP (decision D-08); EU region option evaluated before EU marketing |

## 11. Backup and recovery (security view)

- Managed PostgreSQL with point-in-time recovery (7–14 days) plus daily encrypted logical dumps to a separate bucket/account with 35-day retention and object lock (ransomware resistance).
- Object storage versioning enabled with lifecycle expiry; deletion purges respect user deletion requests (purge job also deletes non-current versions).
- Quarterly restore drill into an isolated environment; results recorded.

## 12. Secure development lifecycle

- Branch protection, mandatory review (human or AI-assisted plus owner approval), CI gates: lint, type-check, tests, tenant-isolation suite, `pip-audit`, `pnpm audit`, `bandit`, `semgrep` (OWASP rules), `gitleaks`, container image scan (`trivy`).
- Dependabot/Renovate for dependency updates with lockfiles.
- Threat model reviewed at each phase gate; penetration test before paid launch (V1).
