# AgentFlow — Week 5 Phase Breakdown
## Security, Evaluation, Usability & Release Hardening

Target goal from [`AgentFlow-Job-Seeker-Implementation-Plan.pdf`]: make the MVP **dependable, explainable, and portfolio-ready** while completing remaining functional polish across frontend & backend.

---

### Phase 1 — Privacy, Log Redaction, Auth Isolation, Rate Limits & Model/Token Budgets *(Active)*
- **`services/api/services/security.py`**:
  - Recursive PII & secret redactor (`redact_sensitive_text`, `sanitize_for_log`) masking API tokens (`gsk_*`, `hf_*`, `tvly-*`, `Bearer *`), emails, phones, SSNs, and sensitive dict keys (`raw_resume_text`, `raw_text`, `password`, `token`, `secret`, `api_key`).
  - `PrivacyRedactionFilter` attached to root & `agentflow.*` loggers.
  - Sliding-window `RateLimiter` protecting API & LLM-intensive routes (`429 Too Many Requests` + `Retry-After`).
  - `ModelBudgetTracker` enforcing daily request and token budgets per user on live Groq calls.
- **`services/api/main.py` & `services/api/routers/audit.py`**:
  - Security headers middleware (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control`).
  - `X-User-Id` header consistency guard rejecting cross-user mismatch (`403 Forbidden`).
  - `GET /api/v1/audit/security-summary` reporting active redaction, rate-limit, and model-budget telemetry without secrets.

### Phase 2 — Remaining Frontend & Backend Functional Completion
- Wire the `Export Package (.zip)` button in `ApplicationPackagesView.tsx` to a real backend `.zip` / Markdown+TXT package exporter (`GET /api/v1/packages/{package_id}/export`).
- Auto-populate `ApplicationPackagesView` from the user's confirmed shortlist (`GET /api/v1/discovery/...` or saved/shortlisted jobs) instead of static sample cards alone.
- Preserve discovered job matches across tab switches in `apps/web/src/app/page.tsx` and surface a compact Security & Model Budget widget in `AuditRunsView.tsx`.

### Phase 3 — Retry Safety, Interrupted Workflow Recovery & Failure-State Testing
- Dedicated tests and hardening verifying safe retry of preparation steps without duplicate mutating submissions.
- Interrupted LangGraph checkpoint resume verification across restarts (profile onboarding, discovery shortlist gate, assisted application gate).

### Phase 4 — Multi-Sector Evaluation Dataset & Automated Metrics Harness
- Versioned evaluation fixture across >= 5 sectors (`tests/eval/`): extraction accuracy, job dedup precision, ranking relevance (`@5`, `@10`), match-explanation completeness, unsupported-claim rate, citation validity, readiness blocker accuracy, duplicate prevention, recovery rate, and latency/token stats.
- Recorded evaluation output artifact in `docs/EVALUATION_REPORT.md` (zero invented claims).

### Phase 5 — Synthetic Demo Seed & End-to-End Integration Matrix
- Idempotent synthetic-only demo data seeder script (`scripts/seed_demo.py`) for `usr_demo_01` covering all 5 UI tabs.
- End-to-end integration tests for: full happy path, rejected approval, duplicate-click prevention, unsupported-site handoff, and interrupted workflow resume.

### Phase 6 — Docker Compose Sync, Architecture/Threat Model/Limitations Docs & Final Audit
- Sync `docker-compose.yml` to Groq + Tavily defaults (replacing legacy HF env defaults).
- Finalize `docs/ARCHITECTURE.md`, threat model, known-limitations doc (what stays manual), short demo walkthrough script, full CI/Ruff/pytest/Next.js verification, and release checklist.
