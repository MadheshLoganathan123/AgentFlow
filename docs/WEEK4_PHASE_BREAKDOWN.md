# Week 4 — One-Click Assisted Application and End-to-End Workflow
## Detailed 6-Phase Implementation Breakdown

**Overall Goal of Week 4**: A user can prepare and submit one supported application safely, with deterministic readiness checks, destination preview, explicit per-job human confirmation, idempotent submission tracking, safe external handoff fallback (never bypassing CAPTCHA/login/anti-bot controls), safe retry guarantees, audit logs, and a live application status board.

---

### [x] Phase 1: Application Adapter Interface, Demo & Handoff Adapters, and Readiness Service (COMPLETED)
- **Goal**: Establish the pluggable `BaseApplicationAdapter` interface, a deterministic demonstration adapter, a safe external-handoff fallback adapter, and Agent Role 5 (`ApplicationReadinessService`) to validate blockers and build destination previews before any submission.
- **Scope**:
  - Extended application Pydantic contracts in [`packages/contracts/application.py`](../packages/contracts/application.py):
    - `AdapterSupportStatus` (`supported`, `handoff_required`, `blocked`), `ApplicationFieldMapping`, `ApplicationAttachment`, `AdapterDescriptor`, and `ApplicationPreview`.
  - Application Adapter module in `services/api/services/application_adapters/`:
    - `BaseApplicationAdapter` defining `supports_url()`, `prepare_fields()`, `submit()`, and strict safety guardrails (`never_bypass_captcha = True`).
    - `DemoApplicationAdapter` handling supported ATS/demo domains (`demo.agentflow.local`, `jobs.lever.co`, `boards.greenhouse.io`), requiring explicit confirmation (`user_confirmed=True`) and `idempotency_key`, and immediately halting with `handoff_required` upon CAPTCHA, login wall, or unsupported-field markers.
    - `ExternalHandoffAdapter` fallback for arbitrary/external sites, generating a prepared package payload, field copy summary, attachments list, destination URL, and manual completion instructions without attempting unsafe automation.
    - `ApplicationAdapterRegistry` (`default_application_adapter_registry`) selecting the safest adapter for a target URL and falling back to `ExternalHandoffAdapter`.
  - `ApplicationReadinessService` (Agent Role 5):
    - Evaluates candidate completeness (`full_name`, `email`, `work_authorization`), attachment formats and groundings, form answer consistency & `requires_user_input` flags, unsupported-claim warnings, destination domain verification, user excluded-company preferences, and duplicate submission collisions.
    - Enforces the default safety invariant: submission is blocked (`is_ready_for_submission=False`) until all blockers are resolved.
    - Generates deterministic SHA-256 `idempotency_key` tied to `(user_id, job_id, package_id, destination_domain)` and a full `ApplicationPreview`.
  - Initial REST integration under `/api/v1/applications` (`GET /adapters`, `POST /readiness-check`, `POST /preview`) and typed frontend `applicationsApi` client methods.
  - Unit and integration tests covering adapter selection, CAPTCHA/login safe handoff, blocker enforcement, duplicate checks, and REST integration.

---

### [x] Phase 2: Application Persistence, Idempotency Key & Lifecycle State Machine (COMPLETED)
- **Goal**: Implement authoritative DB persistence and atomic state transitions for `ApplicationModel` and `ApplicationEventModel` with duplicate-submission prevention.
- **Scope**:
  - `ApplicationRepository` in `packages/db/repositories/application_repo.py` strictly scoped to `user_id`.
  - Full lifecycle enforcement: `draft` -> `ready_for_review` -> `user_confirmed` -> `submitted` | `handoff_required` | `failed` | `withdrawn`.
  - Database-backed idempotency key enforcement so duplicate clicks/requests return the existing record without re-submitting or duplicating rows.
  - Append-only `ApplicationEventModel` timeline tracking every state transition and confirmation.
  - Strict multi-tenant isolation tests.

---

### [x] Phase 3: Confirmation, Assisted Submit, Handoff & Safe Retry API Layer (COMPLETED)
- **Goal**: Expose typed REST endpoints for the preview -> explicit per-job confirmation -> assisted submit / external handoff -> audit history -> withdraw flow, with safe-only retry semantics.
- **Scope**:
  - REST endpoints under `/api/v1/applications`: `POST /prepare`, `POST /{id}/confirm`, `POST /{id}/submit`, `POST /{id}/retry`, `POST /{id}/withdraw`, `GET /`, `GET /{id}`, `GET /{id}/events`.
  - Per-job confirmation check ensuring user confirms the exact job, destination domain, and final payload before `submit()` is permitted.
  - Safe retry policy: allows retrying safe preparation/readiness checks, strictly forbids blind automatic retries on mutating `submit` operations.

---

### [x] Phase 4: End-to-End LangGraph Assisted Application Workflow (COMPLETED)
- **Goal**: Integrate Week 1–4 workflows into a cohesive `AssistedApplicationWorkflow` StateGraph with a mandatory human confirmation gate (`interrupt_before=["awaiting_submission_confirmation"]`).
- **Scope**:
  - LangGraph workflow uniting package readiness check -> preview assembly -> `awaiting_submission_confirmation` *(interrupt_before)* -> `execute_submission_or_handoff` -> `record_audit_outcome`.
  - Durable checkpoint recovery and resume with per-job confirmation payload.
  - Audit trail recording in `AuditEventRepository` and `AgentRunModel`.

---

### [x] Phase 5: Interactive Application Preview Modal, Confirmation Gate & Status Board UI (COMPLETED)
- **Goal**: Build the Week 4 frontend workspace for reviewing final payload, attachments, destination domain, warnings, explicit confirmation control, and live application status board.
- **Scope**:
  - `ApplicationPreviewModal` showing exact destination domain, mapped fields, answers, attachments, readiness blockers/warnings, and explicit button labeled **"Review and submit application"** (never vague "Apply automatically").
  - `ApplicationStatusBoard` component displaying lifecycle statuses (`draft`, `ready_for_review`, `user_confirmed`, `submitted`, `handoff_required`, `failed`, `withdrawn`), handoff fallback links/instructions, and per-application event timeline.

---

### [x] Phase 6: User Notifications, Audit History Integration & Week 4 E2E Verification (COMPLETED)
- **Goal**: Complete dashboard notifications, audit-run cross-linking, and end-to-end verification of the full Week 4 demo path.
- **Scope**:
  - User notification center/banners for submission outcomes, handoff-required alerts, and readiness blockers.
  - Full audit log integration across `AuditRunsView.tsx` and `/api/v1/applications`.
  - End-to-end tests: Shortlist -> generate package -> readiness preview -> duplicate click idempotency -> explicit confirm -> submit OR CAPTCHA/login handoff -> audit record visible.
