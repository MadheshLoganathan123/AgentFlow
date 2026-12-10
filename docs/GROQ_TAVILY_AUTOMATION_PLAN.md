# AgentFlow — Groq LLM + Tavily Auto-Discovery & Open-Source Automation Plan

## 1. Architecture Overview (100% Open-Source Stack)

| Layer | Technology | Purpose | Cost / Control |
|---|---|---|---|
| **LLM Inference** | **Groq API** (`llama-3.3-70b-versatile` / `llama-3.1-8b-instant`) | Open-weight Llama models for resume extraction, search query synthesis, resume tailoring, cover letters, email drafting, interview coaching | Fast inference, OpenAI-compatible HTTP via `httpx`, deterministic offline fallback |
| **Live Web Job & Company Search** | **Tavily Search API** (`TAVILY_API_KEY`) | Live web search for job postings (`TavilyJobSourceAdapter`) and allowlisted company research (`WebResearchTool`) | Grounded URLs, excerpts, publish dates, SHA-256 hashes |
| **Orchestration** | **LangGraph StateGraph** | Single workflow authority with durable checkpoints and `interrupt_before` human approval gates | 100% Python open-source |
| **API & DB** | **FastAPI + PostgreSQL (`pgvector`) / SQLite** | Typed REST endpoints, multi-tenant `user_id` isolation, audit logs | 100% open-source |
| **Frontend** | **Next.js 14 + Tailwind CSS + Lucide** | Evidence review UI, automated job matches, package workspace, status board, audit telemetry | 100% open-source |

---

## 2. Implemented Pipeline: Groq + Tavily Automated Job Discovery

### 2.1 Security & Configuration
- `GROQ_API_KEY` and `TAVILY_API_KEY` reside strictly in `.env` (`.gitignore`-excluded — never committed in source code or logs).
- `services/api/config.py` exposes `llm_provider="groq"`, `groq_api_key`, `groq_model_name="llama-3.3-70b-versatile"`, and `tavily_api_key`.

### 2.2 `GroqClient` Replacing HuggingFace Across Backend Services
- [`services/api/services/groq_client.py`](../services/api/services/groq_client.py):
  - `extract_structured_resume(raw_text)` -> JSON-mode Llama 3.3 extraction.
  - `generate_text(prompt, system_prompt, max_tokens, temperature)` -> general completions.
  - `generate_job_search_queries(profile)` -> synthesizes 2–3 targeted web search queries from confirmed candidate skills, `target_job_titles`, `work_modes`, and `primary_location`.
- Integrated across:
  - `ResumeExtractorService` (`extractor.py`)
  - `ResumeTailoringService` (`tailoring.py`)
  - `CoverLetterAndQuestionService` (`cover_letter_service.py`)
  - `EmailWriterService` (`email_writer.py`)
  - `InterviewCoachService` (`interview_coach.py`)
  - `HuggingFaceClient` retained solely as backwards-compatible shim when explicitly injected in legacy unit tests.

### 2.3 Automatic Job Discovery on Resume Confirmation ("Proceed")
1. User uploads/pastes resume in **Profile & Onboarding** (`ResumeUploader.tsx`).
2. User reviews verified vs. inferred facts and clicks **Confirm Extracted Facts & Proceed to Job Discovery** (`ProfileReviewCard.tsx`).
3. Frontend immediately switches to **Job Matches** (`page.tsx` -> `JobMatchesView.tsx`) and launches `POST /api/v1/discovery/start` **without manual search forms**.
4. Inside `JobDiscoveryAndMatchingWorkflow` (`node_job_discovery`):
   - **Groq** crafts profile-tailored search queries from confirmed `extracted_profile`.
   - **Tavily** (`TavilyJobSourceAdapter`) searches live web job postings (alongside Greenhouse/RemoteOK adapters) across those queries, preserving source URLs, titles, locations, and descriptions.
   - `MatchRankingService` scores and ranks results across 6 transparent dimensions and pauses at `awaiting_shortlist_approval`.
5. `WebResearchTool` (`services/api/services/web_research.py`) also queries **Tavily + Groq** (strictly domain-allowlisted) when researching companies for Interview Prep & Application Packages.

---

## 3. What You Can Safely Automate in the Other Two Web UI Tabs (Open-Source Stack)

Per AgentFlow's safety rules (**never auto-submit without explicit per-job confirmation, never auto-send emails, never bypass CAPTCHAs**):

### Tab 3 — Application Packages & Status Board (`ApplicationPackagesView` + `ApplicationStatusBoard`)
1. **Auto-Prepare Packages on Shortlist Confirmation** *(100% Automatable — Zero Risk)*
   - **How**: On `POST /api/v1/discovery/{wf_id}/approve-shortlist`, automatically enqueue/trigger `ApplicationPreparationWorkflow.start()` (backed by **Groq Llama 3.3 70B**) for each shortlisted job so tailored resumes, cover letters, Q&A drafts, outreach emails, and policy checks are already waiting when the user opens the Packages tab.
   - **Open-Source Stack**: FastAPI `BackgroundTasks` (or **Celery / ARQ + Redis** for multi-worker queues) + LangGraph + Groq.
2. **Automated PDF & ZIP Bundle Export** *(100% Automatable)*
   - **How**: Wire the `Export Package (.zip)` button in `ApplicationPackagesView.tsx` to generate ATS-clean PDF resumes & cover letters from Markdown/JSON and stream a `.zip` archive.
   - **Open-Source Stack**: **WeasyPrint** or **ReportLab** (Python PDF generation) + built-in Python `zipfile`.
3. **Pre-Submission Browser Form Pre-Fill Adapter (Allowlisted Portals Only)** *(Automatable up to Human Gate)*
   - **How**: Upgrade `DemoApplicationAdapter` with an open-source **Playwright** browser adapter targeting allowlisted ATS portals (Greenhouse/Lever). Playwright opens the form, fills verified contact fields/answers, attaches the generated PDF resume, captures a screenshot/field summary into `ApplicationPreviewModal`, and **halts** on any CAPTCHA/login wall (`HANDOFF_REQUIRED`) or right before the Submit click until the user confirms.
   - **Open-Source Stack**: **Playwright** (Python, MIT/Apache-2.0) + Chromium.
4. **Automated Post-Submission Draft Reminders & Follow-Up Scheduling** *(Automatable Draft-Only)*
   - **How**: After `submitted` timestamp + 7 days with no status update, auto-generate a `follow_up` email draft in `EmailDraftRepository` and surface a notification in `NotificationCenter` for one-click copy or `mailto:` launch.
   - **Open-Source Stack**: **APScheduler** (open-source Python scheduler) + existing `EmailWriterService` (Groq).

### Tab 4 — Interview Prep & Mock Coaching (`InterviewPrepView`)
1. **Auto-Build Company & Role Study Plans on Package/Shortlist Selection** *(100% Automatable)*
   - **How**: Automatically run `WebResearchTool.research_company` (Tavily live allowlisted search + Groq synthesis) and `InterviewCoachService.generate_interview_plan` whenever a role is shortlisted, so citation cards, engineering blog summaries, and seniority-calibrated questions are pre-loaded without typing company/role inputs manually.
   - **Open-Source Stack**: Tavily + Groq + `ResearchSourceRepository`.
2. **Dynamic Follow-Up Drill & Adaptive Mock Questioning** *(100% Automatable)*
   - **How**: After scoring each mock answer with Groq + deterministic rubric bounds (`Clarity`, `Relevance`, `Depth`, `Evidence`), automatically generate a targeted follow-up probe focused specifically on the lowest-scoring rubric dimension and save progress across sessions.
   - **Open-Source Stack**: Groq (Llama 3.3 70B) + PostgreSQL `MockInterviewModel`.
3. **Open-Source Voice Mock Interview Practice** *(100% Automatable, Local/Browser)*
   - **How**: Record spoken answers in the browser, transcribe with local open-source **Faster-Whisper** (or browser Web Speech API), evaluate via `InterviewCoachService`, and optionally read questions aloud using open-source **Piper TTS**.
   - **Open-Source Stack**: **Faster-Whisper** (CTranslate2, MIT) + **Piper TTS** (MIT) + Web Audio API.
4. **Flashcard / Anki Deck Export for Study Topics** *(100% Automatable)*
   - **How**: One-click export of curated `questions`, `star_stories`, and `focus_areas` to Markdown/CSV/Anki `.apkg`.
   - **Open-Source Stack**: **genanki** (open-source Python library).
