from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.contracts.application import ApplicationStatus
from packages.contracts.base import EvidenceReference
from packages.contracts.job import JobListing
from packages.contracts.profile import (
    CandidateProfile,
    SkillItem,
    VerificationState,
    WorkExperience,
)
from packages.db.base import Base
from packages.db.models import AgentRunModel, CandidateProfileModel, JobListingModel
from packages.db.repositories.audit_repo import AuditEventRepository
from packages.db.repositories.checkpoint_repo import CheckpointRepository
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.main import app
from services.api.routers import applications as applications_router
from services.api.services.application_adapters import DemoApplicationAdapter
from services.orchestrator.assisted_application_workflow import (
    AssistedApplicationWorkflow,
    node_execute_submission_or_handoff,
)
from services.orchestrator.checkpointer import MemoryCheckpointer


@pytest.fixture
def verified_candidate() -> CandidateProfile:
    return CandidateProfile(
        user_id="usr_assist_01",
        full_name="Jordan Blake",
        email="jordan.blake@example.com",
        phone="+1-415-555-0188",
        primary_location="Seattle, WA",
        total_years_experience=6.0,
        work_authorization="US Citizen",
        is_profile_confirmed=True,
        skills=[
            SkillItem(
                name="Python",
                category="technical",
                verification_state=VerificationState.VERIFIED_FACT,
            )
        ],
        experience=[
            WorkExperience(
                company="CloudScale",
                title="Senior Backend Engineer",
                start_date="2021-01",
                is_current=True,
                evidence=EvidenceReference(
                    source_type="resume_text",
                    source_identifier="p1",
                    raw_snippet="Senior Backend Engineer at CloudScale",
                ),
            )
        ],
    )


@pytest.fixture
def lever_job() -> JobListing:
    return JobListing(
        id="job_assist_lever_01",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/staff-backend",
        destination_url="https://jobs.lever.co/cloudscale/staff-backend",
        title="Staff Backend Engineer",
        organization="CloudScale",
        location="Remote",
        work_mode="remote",
        seniority="staff",
        skills_required=["Python"],
        description_text="Build distributed Python backend systems.",
        content_hash="hash_assist_lever_01",
        is_active=True,
    )


@pytest.fixture
def approved_resume() -> dict:
    return {
        "title": "Tailored Resume",
        "full_markdown_text": "# Jordan Blake\nStaff Backend Engineer (Python)",
        "unsupported_claim_warnings": [],
    }


@pytest_asyncio.fixture
async def async_test_session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def client_with_session(async_test_session: AsyncSession):
    async def override_session():
        yield async_test_session

    app.dependency_overrides[get_async_session] = override_session
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_assisted_workflow_pauses_at_gate_and_executes_on_confirmation(
    verified_candidate: CandidateProfile,
    lever_job: JobListing,
    approved_resume: dict,
):
    wf = AssistedApplicationWorkflow()
    paused = wf.start({
        "user_id": verified_candidate.user_id,
        "extracted_profile": verified_candidate.model_dump(mode="json"),
        "target_job": lever_job.model_dump(mode="json"),
        "tailored_resume": approved_resume,
        "form_answers": {"Work auth": "US Citizen"},
        "is_package_approved": True,
    })

    assert paused["is_paused"] is True
    assert paused["current_stage"] == "awaiting_submission_confirmation"
    assert paused["submission_confirmed"] is False
    assert paused.get("application_result") is None
    assert paused["destination_domain"] == "jobs.lever.co"
    assert paused["readiness_result"]["is_ready_for_submission"] is True
    assert len(paused["agent_runs"]) == 1
    assert paused["agent_runs"][0]["agent_name"] == "application_readiness_agent"

    # Mismatched job_id / domain rejected
    with pytest.raises(ValueError, match="job_id mismatch"):
        wf.resume_with_confirmation(
            workflow_id=paused["workflow_id"],
            confirmed_job_id="wrong_job",
            confirmed_destination_domain="jobs.lever.co",
        )
    with pytest.raises(ValueError, match="destination_domain mismatch"):
        wf.resume_with_confirmation(
            workflow_id=paused["workflow_id"],
            confirmed_job_id=lever_job.id or "",
            confirmed_destination_domain="evil.example.com",
        )

    # Confirm exact job & domain -> executes submission
    completed = wf.resume_with_confirmation(
        workflow_id=paused["workflow_id"],
        confirmed_job_id=lever_job.id or "",
        confirmed_destination_domain="jobs.lever.co",
        confirmed=True,
        confirmation_note="Reviewed destination & attachments",
    )
    assert completed["is_paused"] is False
    assert completed["current_stage"] == ApplicationStatus.SUBMITTED.value
    assert completed["application_result"]["status"] == ApplicationStatus.SUBMITTED.value
    assert len(completed["agent_runs"]) == 2
    assert completed["agent_runs"][1]["agent_name"] == "application_agent"

    # Duplicate confirmation replay is idempotent and never re-calls adapter.submit
    with patch.object(DemoApplicationAdapter, "submit") as mock_submit:
        replayed = wf.resume_with_confirmation(
            workflow_id=paused["workflow_id"],
            confirmed_job_id=lever_job.id or "",
            confirmed_destination_domain="jobs.lever.co",
            confirmed=True,
        )
        assert replayed["current_stage"] == ApplicationStatus.SUBMITTED.value
        mock_submit.assert_not_called()


def test_assisted_workflow_blocks_submission_on_unresolved_blockers_and_allows_safe_retry(
    verified_candidate: CandidateProfile,
    lever_job: JobListing,
    approved_resume: dict,
):
    wf = AssistedApplicationWorkflow()
    paused = wf.start({
        "user_id": verified_candidate.user_id,
        "extracted_profile": verified_candidate.model_dump(mode="json"),
        "target_job": lever_job.model_dump(mode="json"),
        "tailored_resume": approved_resume,
        "is_package_approved": False,  # Blocker!
    })
    assert paused["readiness_result"]["is_ready_for_submission"] is False

    # Confirming while blockers remain must be refused
    with pytest.raises(ValueError, match="unresolved readiness blockers"):
        wf.resume_with_confirmation(
            workflow_id=paused["workflow_id"],
            confirmed_job_id=lever_job.id or "",
            confirmed_destination_domain="jobs.lever.co",
            confirmed=True,
        )

    # Defense-in-depth node guard if called unconfirmed directly
    unconfirmed_out = node_execute_submission_or_handoff(paused)
    assert unconfirmed_out["current_stage"] == "submission_cancelled"

    # Safe preparation retry resolves blocker without auto-submitting
    retried = wf.retry_preparation(
        workflow_id=paused["workflow_id"],
        is_package_approved=True,
    )
    assert retried["is_paused"] is True
    assert retried["retry_count"] == 1
    assert retried["readiness_result"]["is_ready_for_submission"] is True

    completed = wf.resume_with_confirmation(
        workflow_id=paused["workflow_id"],
        confirmed_job_id=lever_job.id or "",
        confirmed_destination_domain="jobs.lever.co",
        confirmed=True,
    )
    assert completed["current_stage"] == ApplicationStatus.SUBMITTED.value

    # Safe retry MUST fail once submitted
    with pytest.raises(ValueError, match="mutating submission already completed"):
        wf.retry_preparation(workflow_id=paused["workflow_id"])


def test_assisted_workflow_restart_recovery_and_cancel_and_captcha_handoff(
    verified_candidate: CandidateProfile,
    lever_job: JobListing,
    approved_resume: dict,
):
    shared_checkpointer = MemoryCheckpointer()
    wf_before_restart = AssistedApplicationWorkflow(checkpointer=shared_checkpointer)

    paused = wf_before_restart.start({
        "user_id": verified_candidate.user_id,
        "extracted_profile": verified_candidate.model_dump(mode="json"),
        "target_job": lever_job.model_dump(mode="json"),
        "tailored_resume": approved_resume,
        "is_package_approved": True,
        "runtime_flags": {"captcha_detected": True},
    })

    # Simulate process restart: new workflow controller with fresh LangGraph MemorySaver
    wf_after_restart = AssistedApplicationWorkflow(checkpointer=shared_checkpointer)
    handoff = wf_after_restart.resume_with_confirmation(
        workflow_id=paused["workflow_id"],
        confirmed_job_id=lever_job.id or "",
        confirmed_destination_domain="jobs.lever.co",
        confirmed=True,
    )
    assert handoff["current_stage"] == ApplicationStatus.HANDOFF_REQUIRED.value
    assert handoff["application_result"]["handoff_url"] == lever_job.destination_url

    # Cancellation branch (confirmed=False)
    paused_cancel = wf_after_restart.start({
        "user_id": verified_candidate.user_id,
        "extracted_profile": verified_candidate.model_dump(mode="json"),
        "target_job": lever_job.model_dump(mode="json"),
        "tailored_resume": approved_resume,
        "is_package_approved": True,
    })
    cancelled = wf_after_restart.resume_with_confirmation(
        workflow_id=paused_cancel["workflow_id"],
        confirmed_job_id=lever_job.id or "",
        confirmed_destination_domain="jobs.lever.co",
        confirmed=False,
    )
    assert cancelled["current_stage"] == "submission_cancelled"
    assert cancelled["is_paused"] is False
    assert cancelled.get("application_result") is None


@pytest.mark.asyncio
async def test_phase4_workflow_rest_endpoints_db_telemetry_recovery_and_isolation(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
    approved_resume: dict,
):
    """
    Full REST + DB audit verification:
    - /workflow/start persists ApplicationModel, WorkflowCheckpointModel, AgentRunModel, AuditEventModel
    - Restart recovery clears in-memory checkpointer and recovers via DB CheckpointRepository
    - Cross-tenant access blocked with 404
    - /workflow/{id}/confirm commits submission outcome and blocks duplicate confirm & unsafe retry
    """
    user_repo = UserRepository(async_test_session)
    alice = await user_repo.create(email="alice_wf4@example.com", full_name="Alice WF4")
    bob = await user_repo.create(email="bob_wf4@example.com", full_name="Bob WF4")

    async_test_session.add(
        CandidateProfileModel(
            user_id=alice.id,
            full_name=alice.full_name,
            email=alice.email,
            work_authorization="US Citizen",
            is_profile_confirmed=True,
            structured_data={"skills": [], "experience": [], "education": []},
        )
    )
    job_row = JobListingModel(
        id="job_wf4_db_01",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/wf4",
        destination_url="https://jobs.lever.co/cloudscale/wf4",
        title="Staff Backend Engineer",
        organization="CloudScale",
        location="Remote",
        work_mode="remote",
        seniority="staff",
        skills_required=["Python"],
        skills_preferred=[],
        description_text="Distributed systems role.",
        content_hash="hash_wf4_db_01",
        is_active=True,
    )
    async_test_session.add(job_row)

    pkg_repo = ApplicationPackageRepository(async_test_session)
    pkg = await pkg_repo.save_package(
        user_id=alice.id,
        job_id=job_row.id,
        tailored_resume=approved_resume,
        cover_letter={"full_text": "Dear CloudScale Hiring Team..."},
        form_answers={"Work auth?": "US Citizen"},
    )
    await pkg_repo.update_approval(user_id=alice.id, package_id=pkg.id, is_user_approved=True)
    await async_test_session.commit()

    # 1. Start workflow via REST
    start_resp = client_with_session.post(
        "/api/v1/applications/workflow/start",
        json={"user_id": alice.id, "job_id": job_row.id, "package_id": pkg.id},
    )
    assert start_resp.status_code == 200, start_resp.text
    start_data = start_resp.json()
    wf_id = start_data["workflow_id"]
    app_id = start_data["application_id"]
    assert start_data["is_paused"] is True
    assert start_data["current_stage"] == "awaiting_submission_confirmation"
    assert start_data["application"]["status"] == "ready_for_review"
    assert len(start_data["agent_runs"]) == 1

    # 2. Cross-tenant isolation check
    assert (
        client_with_session.get(
            f"/api/v1/applications/workflow/{wf_id}?user_id={bob.id}"
        ).status_code
        == 404
    )
    assert (
        client_with_session.post(
            f"/api/v1/applications/workflow/{wf_id}/confirm",
            json={
                "user_id": bob.id,
                "confirmed_job_id": job_row.id,
                "confirmed_destination_domain": "jobs.lever.co",
            },
        ).status_code
        == 404
    )

    # 3. Simulate full server restart (fresh controller with empty MemoryCheckpointer & MemorySaver)
    #    and verify durable recovery via DB CheckpointRepository
    applications_router._assisted_workflow = AssistedApplicationWorkflow()
    recovered_get = client_with_session.get(
        f"/api/v1/applications/workflow/{wf_id}?user_id={alice.id}"
    )
    assert recovered_get.status_code == 200
    assert recovered_get.json()["workflow_id"] == wf_id
    assert recovered_get.json()["application_id"] == app_id

    # 4. Confirm & resume recovered workflow
    confirm_resp = client_with_session.post(
        f"/api/v1/applications/workflow/{wf_id}/confirm",
        json={
            "user_id": alice.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmed": True,
            "confirmation_note": "Confirmed after restart",
        },
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    conf_data = confirm_resp.json()
    assert conf_data["is_paused"] is False
    assert conf_data["current_stage"] == "submitted"
    assert conf_data["application"]["status"] == "submitted"
    assert len(conf_data["agent_runs"]) == 2

    # 5. Duplicate confirm blocked cleanly & unsafe retry returns 409
    dup_resp = client_with_session.post(
        f"/api/v1/applications/workflow/{wf_id}/confirm",
        json={
            "user_id": alice.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmed": True,
        },
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["duplicate_prevented"] is True

    retry_resp = client_with_session.post(
        f"/api/v1/applications/workflow/{wf_id}/retry",
        json={"user_id": alice.id, "reason": "Try illegal retry"},
    )
    assert retry_resp.status_code == 409

    # 6. Verify DB CheckpointRepository, AgentRunModel & AuditEventRepository rows
    checkpoints = await CheckpointRepository(async_test_session).list_checkpoints(wf_id, alice.id)
    assert len(checkpoints) == 2
    assert checkpoints[-1].current_stage == "submitted"

    agent_runs = list(
        (
            await async_test_session.execute(
                select(AgentRunModel).where(AgentRunModel.workflow_id == wf_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(agent_runs) == 2
    assert {r.agent_name for r in agent_runs} == {
        "application_readiness_agent",
        "application_agent",
    }

    audit_events = await AuditEventRepository(async_test_session).get_events_for_user(alice.id)
    audit_types = {e.event_type for e in audit_events}
    assert {
        "assisted_workflow_started",
        "assisted_workflow_submitted",
        "duplicate_workflow_confirm_prevented",
    }.issubset(audit_types)


@pytest.mark.asyncio
async def test_frontend_demo_payload_and_contract_alignment(
    client_with_session: TestClient,
):
    """
    Verify exact Next.js frontend payloads (`usr_demo_01`, inline candidate_profile &
    job_listing without pre-seeded User rows) round-trip cleanly with all TS schema fields.
    """
    demo_candidate = {
        "user_id": "usr_demo_01",
        "full_name": "Alex Rivera",
        "email": "alex.rivera@example.com",
        "phone": "+1-415-555-0142",
        "primary_location": "San Francisco, CA",
        "total_years_experience": 6,
        "work_authorization": "US Citizen",
        "is_profile_confirmed": True,
        "skills": [{"name": "Python", "category": "technical", "verification_state": "verified_fact"}],
        "experience": [
            {
                "company": "DataFlow Corp",
                "title": "Senior Backend Engineer",
                "location": "San Francisco, CA",
                "start_date": "2021-01",
                "is_current": True,
                "highlights": ["Built async Python ingestion pipelines."],
                "skills_used": ["Python"],
                "evidence": {
                    "source_type": "resume_text",
                    "source_identifier": "resume_page_1",
                    "raw_snippet": "Senior Backend Engineer at DataFlow Corp",
                },
            }
        ],
    }

    # 1. Clean card (`pkg_01`) starts workflow -> ready_for_review -> confirm -> submitted
    start_resp = client_with_session.post(
        "/api/v1/applications/workflow/start",
        json={
            "user_id": "usr_demo_01",
            "job_id": "job_cloudscale_01",
            "candidate_profile": demo_candidate,
            "job_listing": {
                "id": "job_cloudscale_01",
                "source_name": "lever",
                "source_url": "https://jobs.lever.co/cloudscale/senior-backend",
                "destination_url": "https://jobs.lever.co/cloudscale/senior-backend",
                "title": "Senior Backend Engineer",
                "organization": "CloudScale Data Technologies",
                "location": "San Francisco, CA",
                "work_mode": "hybrid",
                "seniority": "senior",
                "skills_required": ["Python"],
                "description_text": "Python backend role.",
                "content_hash": "sample_hash_pkg_01",
                "is_active": True,
            },
            "tailored_resume": {"full_markdown_text": "# Alex Rivera\nPython Engineer"},
            "cover_letter": {"full_text": "Dear CloudScale Hiring Team..."},
            "form_answers": {},
            "is_package_approved": True,
        },
    )
    assert start_resp.status_code == 200, start_resp.text
    wf = start_resp.json()
    for key in (
        "workflow_id",
        "user_id",
        "application_id",
        "current_stage",
        "is_paused",
        "application",
        "preview",
        "readiness",
        "audit_trail",
        "agent_runs",
    ):
        assert key in wf
    assert wf["application"]["status"] == "ready_for_review"
    assert wf["preview"]["readiness"]["is_ready_for_submission"] is True

    confirm_resp = client_with_session.post(
        f"/api/v1/applications/workflow/{wf['workflow_id']}/confirm",
        json={
            "user_id": "usr_demo_01",
            "confirmed_job_id": wf["preview"]["job_id"],
            "confirmed_destination_domain": wf["preview"]["destination_domain"],
            "confirmed": True,
            "confirmation_note": "Confirmed from ApplicationPreviewModal",
        },
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    assert confirm_resp.json()["application"]["status"] == "submitted"

    # 2. Status Board list & timeline match TS ApplicationRecord & ApplicationEventRecord contracts
    board_resp = client_with_session.get("/api/v1/applications?user_id=usr_demo_01")
    assert board_resp.status_code == 200
    rows = board_resp.json()
    assert len(rows) == 1
    assert rows[0]["status"] == "submitted"

    events_resp = client_with_session.get(
        f"/api/v1/applications/{rows[0]['id']}/events?user_id=usr_demo_01"
    )
    assert events_resp.status_code == 200
    assert len(events_resp.json()) >= 3

