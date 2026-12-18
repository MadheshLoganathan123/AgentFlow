"""
Week 5 Phase 5 — Idempotent Synthetic Demo Seeder (`usr_demo_01`).

Populates the AgentFlow database with realistic 100% synthetic candidate, job,
match, tailored package, email draft, allowlisted research, interview plan,
mock interview evaluation, application lifecycle, and audit records so every
UI tab can be exercised immediately without touching real personal data.

Usage:
    python -m scripts.seed_demo
"""
import asyncio
import hashlib
import os
from typing import Any, Dict

from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.application import ApplicationStatus
from packages.contracts.base import utc_now
from packages.contracts.interview import InterviewPlan
from packages.contracts.job import JobListing, JobSeniority, WorkMode
from packages.contracts.profile import (
    CandidateProfile,
    Education,
    SkillItem,
    VerificationState,
    WorkExperience,
    WorkModePreference,
)
from packages.db.repositories import (
    ApplicationPackageRepository,
    ApplicationRepository,
    AuditEventRepository,
    EmailDraftRepository,
    InterviewRepository,
    JobRepository,
    ProfileRepository,
    ResearchSourceRepository,
    UserRepository,
)
from packages.db.session import AsyncSessionLocal, init_db
from services.api.services.cover_letter_service import CoverLetterAndQuestionService
from services.api.services.email_writer import EmailWriterService
from services.api.services.interview_coach import InterviewCoachService
from services.api.services.matcher import MatchRankingService
from services.api.services.readiness_service import compute_application_idempotency_key
from services.api.services.tailoring import ResumeTailoringService

DEMO_USER_ID = "usr_demo_01"
DEMO_PROFILE_ID = "prof_demo_seed_01"

SYNTHETIC_RESUME_TEXT = (
    "Alex Rivera\n"
    "alex.rivera@example.com | +1-415-555-0142 | San Francisco, CA\n"
    "Work Authorization: US Citizen\n"
    "Summary: Senior Backend Engineer with 6 years building resilient Python, FastAPI, "
    "PostgreSQL, Kafka, and Docker distributed services.\n"
    "Work Experience:\n"
    "DataFlow Corp — Senior Backend Engineer (2021 - Present)\n"
    "- Architected asynchronous Python and FastAPI ingestion APIs backed by PostgreSQL.\n"
    "CloudLedger Inc — Backend Engineer (2019 - 2021)\n"
    "- Operated Docker and Kubernetes event pipelines with Kafka.\n"
    "Education:\n"
    "State University of Technology — BS Computer Science (2019)\n"
    "Skills: Python, FastAPI, PostgreSQL, Docker, Kubernetes, Kafka\n"
)


async def seed_demo_data(
    session: AsyncSession,
    user_id: str = DEMO_USER_ID,
) -> Dict[str, Any]:
    """
    Idempotently seed a full synthetic AgentFlow dataset for `user_id`.
    Safe to re-run repeatedly without creating duplicate users, jobs, packages, or apps.
    """
    user_repo = UserRepository(session)
    existing_user = await user_repo.get_by_id(user_id)
    if not existing_user:
        await user_repo.create(
            user_id=user_id,
            email=f"{user_id}@example.com",
            full_name="Alex Rivera",
        )

    # 1. Synthetic Confirmed Candidate Profile
    profile_repo = ProfileRepository(session)
    profile_model = await profile_repo.get_latest_profile_for_user(user_id)
    skills = [
        SkillItem(name="Python", category="programming", verification_state=VerificationState.VERIFIED_FACT),
        SkillItem(name="FastAPI", category="framework", verification_state=VerificationState.VERIFIED_FACT),
        SkillItem(name="PostgreSQL", category="database", verification_state=VerificationState.VERIFIED_FACT),
        SkillItem(name="Docker", category="devops", verification_state=VerificationState.VERIFIED_FACT),
        SkillItem(name="Kubernetes", category="devops", verification_state=VerificationState.VERIFIED_FACT),
        SkillItem(name="Kafka", category="data_storage", verification_state=VerificationState.VERIFIED_FACT),
    ]
    experiences = [
        WorkExperience(
            company="DataFlow Corp",
            title="Senior Backend Engineer",
            location="San Francisco, CA",
            start_date="2021-01",
            end_date="Present",
            is_current=True,
            highlights=[
                "Architected asynchronous Python and FastAPI ingestion APIs backed by PostgreSQL.",
                "Reduced API p95 latency by introducing Redis caching and batched SQL queries.",
            ],
            skills_used=["Python", "FastAPI", "PostgreSQL"],
        ),
        WorkExperience(
            company="CloudLedger Inc",
            title="Backend Engineer",
            location="Remote",
            start_date="2019-06",
            end_date="2020-12",
            is_current=False,
            highlights=[
                "Built fault-tolerant Kafka consumers running on Docker and Kubernetes.",
            ],
            skills_used=["Python", "Kafka", "Docker", "Kubernetes"],
        ),
    ]
    education = [
        Education(
            institution="State University of Technology",
            degree="Bachelor of Science",
            field_of_study="Computer Science",
            graduation_year=2019,
        )
    ]

    candidate_contract = CandidateProfile(
        id=profile_model.id if profile_model else DEMO_PROFILE_ID,
        user_id=user_id,
        full_name="Alex Rivera",
        email=f"{user_id}@example.com",
        phone="+1-415-555-0142",
        primary_location="San Francisco, CA",
        work_modes=[WorkModePreference.REMOTE, WorkModePreference.HYBRID],
        target_job_titles=["Senior Backend Engineer", "Platform Engineer"],
        total_years_experience=6.0,
        work_authorization="US Citizen",
        notice_period_days=14,
        preferred_sectors=["Fintech", "Developer Tools"],
        skills=skills,
        experience=experiences,
        education=education,
        is_profile_confirmed=True,
        raw_resume_text=SYNTHETIC_RESUME_TEXT,
    )

    if not profile_model:
        profile_model = await profile_repo.create_profile(
            profile_id=DEMO_PROFILE_ID,
            user_id=user_id,
            full_name=candidate_contract.full_name,
            email=candidate_contract.email,
            phone=candidate_contract.phone,
            primary_location=candidate_contract.primary_location,
            total_years_experience=candidate_contract.total_years_experience,
            work_authorization=candidate_contract.work_authorization,
            notice_period_days=candidate_contract.notice_period_days,
            raw_resume_text=SYNTHETIC_RESUME_TEXT,
            structured_data=candidate_contract.model_dump(mode="json"),
        )
        await profile_repo.confirm_profile(
            profile_id=profile_model.id,
            user_id=user_id,
            updated_fields={"work_authorization": "US Citizen"},
        )

    # 2. Synthetic Normalized Jobs + Explainable Matches
    job_specs = [
        {
            "job_id": "job_seed_lever_01",
            "title": "Senior Backend Engineer (Distributed APIs)",
            "organization": "CloudScale Systems",
            "location": "Remote",
            "work_mode": WorkMode.REMOTE,
            "seniority": JobSeniority.SENIOR,
            "salary_min": 175000,
            "salary_max": 205000,
            "skills_required": ["Python", "FastAPI", "PostgreSQL"],
            "skills_preferred": ["Kafka", "Docker"],
            "source_name": "lever",
            "source_url": "https://jobs.lever.co/cloudscale-demo/senior-backend",
            "destination_url": "https://jobs.lever.co/cloudscale-demo/senior-backend",
            "description_text": "Synthetic role building Python, FastAPI, PostgreSQL, and Kafka APIs.",
            "shortlist_status": "shortlisted",
        },
        {
            "job_id": "job_seed_greenhouse_02",
            "title": "Staff Platform Engineer (Kubernetes)",
            "organization": "GridForge Cloud",
            "location": "San Francisco, CA (Hybrid)",
            "work_mode": WorkMode.HYBRID,
            "seniority": JobSeniority.STAFF,
            "salary_min": 190000,
            "salary_max": 225000,
            "skills_required": ["Python", "Kubernetes", "Docker"],
            "skills_preferred": ["PostgreSQL"],
            "source_name": "greenhouse",
            "source_url": "https://boards.greenhouse.io/gridforge-demo/jobs/202",
            "destination_url": "https://boards.greenhouse.io/gridforge-demo/jobs/202",
            "description_text": "Synthetic platform engineering role running Kubernetes and Python.",
            "shortlist_status": "saved",
        },
        {
            "job_id": "job_seed_external_03",
            "title": "Principal Infrastructure Engineer (External Portal)",
            "organization": "OrbitWorks",
            "location": "Remote",
            "work_mode": WorkMode.REMOTE,
            "seniority": JobSeniority.PRINCIPAL,
            "salary_min": 210000,
            "salary_max": 240000,
            "skills_required": ["Python", "Kafka", "Kubernetes"],
            "skills_preferred": ["FastAPI"],
            "source_name": "tavily",
            "source_url": "https://careers.orbitworks.example.org/jobs/principal-infra",
            "destination_url": "https://careers.orbitworks.example.org/jobs/principal-infra",
            "description_text": "Synthetic external-portal role demonstrating safe manual handoff fallback.",
            "shortlist_status": "saved",
        },
    ]

    job_repo = JobRepository(session)
    job_contracts: Dict[str, JobListing] = {}
    for spec in job_specs:
        c_hash = hashlib.sha256(
            f"{spec['organization']}::{spec['title']}::{spec['description_text']}".encode("utf-8")
        ).hexdigest()
        await job_repo.upsert_job(
            job_id=spec["job_id"],
            title=spec["title"],
            organization=spec["organization"],
            location=spec["location"],
            work_mode=spec["work_mode"].value,
            seniority=spec["seniority"].value,
            salary_min=spec["salary_min"],
            salary_max=spec["salary_max"],
            skills_required=spec["skills_required"],
            skills_preferred=spec["skills_preferred"],
            source_name=spec["source_name"],
            source_url=spec["source_url"],
            destination_url=spec["destination_url"],
            content_hash=c_hash,
            description_text=spec["description_text"],
            posted_at=utc_now(),
        )
        jl = JobListing(
            id=spec["job_id"],
            title=spec["title"],
            organization=spec["organization"],
            location=spec["location"],
            work_mode=spec["work_mode"],
            seniority=spec["seniority"],
            salary_min=spec["salary_min"],
            salary_max=spec["salary_max"],
            skills_required=spec["skills_required"],
            skills_preferred=spec["skills_preferred"],
            description_text=spec["description_text"],
            destination_url=spec["destination_url"],
            source_name=spec["source_name"],
            source_url=spec["source_url"],
            content_hash=c_hash,
        )
        job_contracts[spec["job_id"]] = jl

        expl = MatchRankingService.evaluate_match(candidate_contract, jl)
        existing_match = await job_repo.get_match(user_id=user_id, job_id=spec["job_id"])
        if not existing_match:
            await job_repo.save_match(
                user_id=user_id,
                profile_id=profile_model.id,
                job_id=spec["job_id"],
                composite_score=expl.composite_score,
                score_breakdown=expl.score_breakdown.model_dump(mode="json"),
                strengths=expl.strengths,
                gaps=expl.gaps,
                uncertainties=expl.uncertainties,
                matched_requirements=[m.model_dump(mode="json") for m in expl.matched_requirements],
                recommendation=expl.recommendation,
            )
        await job_repo.save_or_shortlist_job(
            user_id=user_id,
            job_id=spec["job_id"],
            status=spec["shortlist_status"],
            notes="Seeded synthetic match",
        )

    # 3. Synthetic Tailored Application Package + Draft Email
    primary_job = job_contracts["job_seed_lever_01"]
    tailoring_svc = ResumeTailoringService()
    cover_svc = CoverLetterAndQuestionService()
    email_svc = EmailWriterService()

    tailored = await tailoring_svc.tailor_resume(candidate_contract, primary_job)
    cover = await cover_svc.generate_cover_letter(candidate_contract, primary_job)
    email_draft = await email_svc.generate_draft(candidate_contract, primary_job)

    pkg_repo = ApplicationPackageRepository(session)
    pkg_model = await pkg_repo.save_package(
        user_id=user_id,
        job_id=primary_job.id or "job_seed_lever_01",
        tailored_resume=tailored.model_dump(mode="json"),
        cover_letter=cover.model_dump(mode="json"),
        form_answers={"Work authorization status": "US Citizen — Authorized"},
        unsupported_claim_warnings=tailored.unsupported_claim_warnings,
        package_id="pkg_seed_01",
    )
    await pkg_repo.update_approval(user_id=user_id, package_id=pkg_model.id, is_user_approved=True)

    email_repo = EmailDraftRepository(session)
    existing_emails = await email_repo.list_drafts_for_user(user_id=user_id, job_id=primary_job.id)
    if not existing_emails:
        await email_repo.save_draft(
            user_id=user_id,
            job_id=primary_job.id,
            email_type=getattr(email_draft.email_type, "value", str(email_draft.email_type)),
            subject=email_draft.subject,
            body=email_draft.body,
            call_to_action=email_draft.call_to_action,
            recipient_name=email_draft.recipient_name,
            tone=getattr(email_draft.tone, "value", str(email_draft.tone)),
            variants=list(email_draft.variants or []),
            personalization_evidence=[
                e.model_dump(mode="json") for e in email_draft.personalization_evidence
            ],
            missing_recipient_warnings=list(email_draft.missing_recipient_warnings or []),
        )

    # 4. Synthetic Cited Interview Plan & Evaluated Mock Session
    interview_repo = InterviewRepository(session)
    existing_plans = await interview_repo.list_plans(user_id=user_id, job_id=primary_job.id)
    if not existing_plans:
        coach = InterviewCoachService(research_repo=ResearchSourceRepository(session))
        plan: InterviewPlan = await coach.generate_interview_plan(
            company_name=primary_job.organization,
            role_title=primary_job.title,
            seniority="senior",
            user_id=user_id,
            job_id=primary_job.id,
            skills_required=primary_job.skills_required,
            candidate_profile=candidate_contract,
        )
        saved_plan = await interview_repo.save_plan(
            user_id=user_id,
            role_title=plan.role_title,
            company_name=plan.company_name,
            seniority=plan.seniority,
            company_research_summary=plan.company_research_summary,
            curriculum={
                "focus_areas": plan.focus_areas,
                "study_timeline": plan.study_timeline,
                "citations": [c.model_dump(mode="json") for c in plan.citations],
                "sources": [s.model_dump(mode="json") for s in plan.sources],
                "question_sets": [qs.model_dump(mode="json") for qs in plan.question_sets],
                "questions": [q.model_dump(mode="json") for q in plan.questions],
            },
            job_id=primary_job.id,
            plan_id="plan_seed_01",
        )
        if plan.questions:
            q0 = plan.questions[0]
            sample_answer = (
                "At DataFlow Corp, our team faced p95 spikes above 900ms during burst ingestion "
                "(Situation/Task). I designed async FastAPI batching with PostgreSQL connection pooling "
                "and Kafka dead-letter retries (Action), lowering p95 latency cleanly by 45% (Result)."
            )
            feedback = coach.evaluate_mock_answer(
                question_id=q0.id,
                question_text=q0.question,
                answer_text=sample_answer,
                category=q0.category,
                recommended_framing=q0.recommended_framing,
                rubric_points=q0.rubric_points,
                plan_id=saved_plan.id,
            )
            await interview_repo.save_mock_interview(
                user_id=user_id,
                plan_id=saved_plan.id,
                question_text=q0.question,
                category=q0.category,
                recommended_framing=q0.recommended_framing,
                rubric={"question_id": q0.id, "rubric_points": q0.rubric_points},
                user_answer=sample_answer,
                rubric_score=feedback.rubric_score,
                feedback=feedback.model_dump(mode="json"),
            )

    # 5. Seed one ready_for_review Application record (never auto-submitted!)
    app_repo = ApplicationRepository(session)
    idem_key = compute_application_idempotency_key(
        user_id=user_id,
        job_id=primary_job.id or "job_seed_lever_01",
        destination_domain="jobs.lever.co",
        package_id=pkg_model.id,
    )
    app_row, _created = await app_repo.create_or_get_application(
        user_id=user_id,
        job_id=primary_job.id or "job_seed_lever_01",
        package_id=pkg_model.id,
        destination_domain="jobs.lever.co",
        destination_url=primary_job.destination_url,
        idempotency_key=idem_key,
        initial_status=ApplicationStatus.READY_FOR_REVIEW,
        submitted_payload={"seeded_synthetic": True, "destination_domain": "jobs.lever.co"},
        application_id="app_seed_01",
    )

    audit_repo = AuditEventRepository(session)
    existing_events = await audit_repo.get_events_for_user(user_id=user_id, limit=5)
    if not existing_events:
        await audit_repo.log_event(
            user_id=user_id,
            workflow_id="wf_seed_01",
            event_type="demo_seed_initialized",
            actor="system",
            details={
                "profile_id": profile_model.id,
                "jobs_seeded": len(job_specs),
                "package_id": pkg_model.id,
                "application_id": app_row.id,
                "synthetic_only": True,
            },
        )

    await session.commit()
    return {
        "user_id": user_id,
        "profile_id": profile_model.id,
        "jobs_count": len(job_specs),
        "package_id": pkg_model.id,
        "application_id": app_row.id,
        "synthetic_only": True,
    }


async def _cli_main() -> None:
    if os.getenv("ENVIRONMENT") == "testing":
        os.environ["ENVIRONMENT"] = "development"
    await init_db()
    async with AsyncSessionLocal() as session:
        summary = await seed_demo_data(session, user_id=DEMO_USER_ID)
    print("Seeded synthetic AgentFlow demo workspace:", summary)


if __name__ == "__main__":
    asyncio.run(_cli_main())
