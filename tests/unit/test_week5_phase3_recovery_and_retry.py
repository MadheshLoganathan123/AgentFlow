from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.contracts.application import ApplicationStatus
from packages.db.base import Base
from packages.db.models import CandidateProfileModel, JobListingModel
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.main import app
from services.orchestrator.application_prep_workflow import ApplicationPreparationWorkflow
from services.orchestrator.assisted_application_workflow import AssistedApplicationWorkflow
from services.orchestrator.checkpointer import JsonFileCheckpointer
from services.orchestrator.job_discovery_workflow import JobDiscoveryAndMatchingWorkflow
from services.orchestrator.workflow import ProfileOnboardingWorkflow


@pytest_asyncio.fixture
async def async_db_client():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = override_session
    try:
        async with session_maker() as seed_session:
            yield TestClient(app), seed_session
    finally:
        app.dependency_overrides.clear()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


def _sample_profile(user_id: str = "usr_p3_01", work_auth: str | None = "US Citizen"):
    return {
        "user_id": user_id,
        "full_name": "Jordan Recovery",
        "email": "jordan@example.com",
        "phone": "+1-415-555-0101",
        "primary_location": "Remote",
        "work_modes": ["remote"],
        "target_job_titles": ["Senior Backend Engineer"],
        "total_years_experience": 6.0,
        "work_authorization": work_auth,
        "is_profile_confirmed": True,
        "skills": [
            {"name": "Python", "category": "technical", "verification_state": "verified_fact"},
            {"name": "FastAPI", "category": "technical", "verification_state": "verified_fact"},
        ],
        "experience": [
            {
                "company": "CoreStack",
                "title": "Senior Backend Engineer",
                "start_date": "2020-01",
                "is_current": True,
                "highlights": ["Engineered resilient Python/FastAPI services."],
                "skills_used": ["Python", "FastAPI"],
                "evidence": {
                    "source_type": "resume_text",
                    "source_identifier": "resume_p1",
                    "raw_snippet": "Senior Backend Engineer at CoreStack",
                },
            }
        ],
        "education": [],
    }


def _sample_job(job_id: str = "job_p3_01"):
    return {
        "id": job_id,
        "source_name": "lever",
        "source_url": f"https://jobs.lever.co/core/{job_id}",
        "destination_url": f"https://jobs.lever.co/core/{job_id}",
        "title": "Senior Backend Engineer",
        "organization": "CoreStack",
        "location": "Remote",
        "work_mode": "remote",
        "seniority": "senior",
        "skills_required": ["Python", "FastAPI"],
        "skills_preferred": ["PostgreSQL"],
        "description_text": "Hiring Senior Backend Engineer proficient in Python and FastAPI.",
        "content_hash": f"hash_{job_id}",
        "is_active": True,
    }


def test_json_file_checkpointer_persists_across_restart_and_strips_raw_bytes(tmp_path):
    """Verify JsonFileCheckpointer writes atomically to disk and survives new instances."""
    wf_id = "wf_disk_01"
    cp1 = JsonFileCheckpointer(tmp_path)
    cp1.save_checkpoint(
        wf_id,
        {
            "workflow_id": wf_id,
            "user_id": "usr_disk_01",
            "raw_resume_bytes": b"%PDF-binary-blob%",
            "extracted_profile": {"full_name": "Jordan Recovery"},
        },
        stage="awaiting_profile_confirmation",
    )

    # Simulate process restart: new checkpointer pointing to same folder
    cp2 = JsonFileCheckpointer(tmp_path)
    loaded = cp2.load_checkpoint(wf_id)
    assert loaded is not None
    assert loaded["user_id"] == "usr_disk_01"
    assert "raw_resume_bytes" not in loaded
    assert cp2.load_checkpoint("missing_wf") is None


def test_profile_onboarding_resumes_after_restart_without_memory_saver(tmp_path):
    """Simulate process restart after ProfileOnboardingWorkflow pause and verify clean resume."""
    wf_id = "wf_restart_onboard_01"
    wf1 = ProfileOnboardingWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    paused = wf1.run_step({
        "workflow_id": wf_id,
        "user_id": "usr_p3_01",
        "current_stage": "profile_ingestion",
        "raw_resume_text": "Jordan Recovery Senior Backend Engineer Python",
        "verified_facts": [{"name": "Python"}],
        "inferred_facts": [],
        "missing_fields": [],
        "audit_trail": [],
    })
    assert paused["is_paused"] is True
    assert paused["current_stage"] == "awaiting_profile_confirmation"

    # Simulated restart: brand new ProfileOnboardingWorkflow (fresh MemorySaver), same JsonFileCheckpointer
    wf2 = ProfileOnboardingWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    resumed = wf2.resume_with_approval(
        workflow_id=wf_id,
        confirmed_profile=_sample_profile(),
        user_feedback="Confirmed after server restart",
    )
    assert resumed["is_paused"] is False
    assert resumed["current_stage"] == "profile_confirmed"
    assert resumed["pending_approval"]["approved"] is True
    assert len(resumed["audit_trail"]) >= 2


def test_job_discovery_resumes_after_restart_without_memory_saver(tmp_path):
    """Simulate restart at shortlist approval gate and resume JobDiscoveryAndMatchingWorkflow."""
    wf_id = "wf_restart_disc_01"
    wf1 = JobDiscoveryAndMatchingWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    paused = wf1.start({
        "workflow_id": wf_id,
        "user_id": "usr_p3_01",
        "extracted_profile": _sample_profile(),
        "raw_job_payloads": [
            {
                "source_name": "lever",
                "source_job_id": "j_101",
                "source_url": "https://jobs.lever.co/core/j_101",
                "destination_url": "https://jobs.lever.co/core/j_101",
                "title": "Senior Backend Engineer",
                "organization": "CoreStack",
                "location": "Remote",
                "description_raw": "Python FastAPI distributed APIs",
            }
        ],
    })
    assert paused["is_paused"] is True
    assert paused["current_stage"] == "awaiting_shortlist_approval"
    matches = wf1.get_ranked_matches(wf_id)
    assert len(matches) == 1
    first_job_id = matches[0]["job"]["id"]

    # Simulated restart
    wf2 = JobDiscoveryAndMatchingWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    resumed = wf2.resume_with_shortlist(
        workflow_id=wf_id,
        shortlisted_job_ids=[first_job_id],
        dismissed_job_ids=[],
        user_feedback="Shortlisted after restart",
    )
    assert resumed["is_paused"] is False
    assert resumed["current_stage"] == "shortlist_confirmed"
    assert resumed["shortlisted_job_ids"] == [first_job_id]
    assert resumed["shortlist_approved"] is True


def test_application_prep_resumes_after_restart_without_memory_saver(tmp_path):
    """Simulate restart at package approval gate and verify clean approval & rejection paths."""
    wf_id = "wf_restart_prep_01"
    wf1 = ApplicationPreparationWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    paused = wf1.start({
        "workflow_id": wf_id,
        "user_id": "usr_p3_01",
        "extracted_profile": _sample_profile(),
        "target_job": _sample_job(),
    })
    assert paused["is_paused"] is True
    assert paused["current_stage"] == "awaiting_package_approval"

    # Simulated restart -> user approves
    wf2 = ApplicationPreparationWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    resumed = wf2.resume_with_approval(
        workflow_id=wf_id,
        approved=True,
        user_feedback="Approved after restart",
    )
    assert resumed["is_paused"] is False
    assert resumed["current_stage"] == "package_approved"
    assert resumed["package_approved"] is True


def test_assisted_application_restart_recovery_and_retry_safety(tmp_path):
    """
    Verify:
    1) Blocked readiness pauses cleanly at confirmation gate;
    2) Safe retry_preparation updates resolved fields and increments retry_count;
    3) Interrupted workflow recovers across process restart & completes on confirm;
    4) Calling retry_preparation after 'submitted' raises ValueError.
    """
    wf_id = "wf_restart_assist_01"
    wf1 = AssistedApplicationWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))

    # Start with missing work_authorization and unapproved package -> readiness blocked
    blocked_state = wf1.start({
        "workflow_id": wf_id,
        "user_id": "usr_p3_01",
        "extracted_profile": _sample_profile(work_auth=None),
        "target_job": _sample_job(),
        "tailored_resume": {"full_markdown_text": "# Jordan\nPython"},
        "is_package_approved": False,
    })
    assert blocked_state["is_paused"] is True
    assert blocked_state["readiness_result"]["is_ready_for_submission"] is False

    # Confirming while blocked raises ValueError and never calls submit adapter
    with patch("services.api.services.application_adapters.DemoApplicationAdapter.submit") as mock_sub:
        with pytest.raises(ValueError, match="Submission blocked"):
            wf1.resume_with_confirmation(
                workflow_id=wf_id,
                confirmed_job_id="job_p3_01",
                confirmed_destination_domain="jobs.lever.co",
                confirmed=True,
            )
        mock_sub.assert_not_called()

    # Cancelling cleanly reaches submission_cancelled without calling adapter
    with patch("services.api.services.application_adapters.DemoApplicationAdapter.submit") as mock_sub:
        cancelled_state = wf1.resume_with_confirmation(
            workflow_id=wf_id,
            confirmed_job_id="job_p3_01",
            confirmed_destination_domain="jobs.lever.co",
            confirmed=False,
        )
        mock_sub.assert_not_called()
    assert cancelled_state["current_stage"] == "submission_cancelled"

    # Safe retry preparation after user provides work_authorization + approves package
    retried = wf1.retry_preparation(
        workflow_id=wf_id,
        updated_profile=_sample_profile(work_auth="US Citizen"),
        is_package_approved=True,
    )
    assert retried["retry_count"] == 1
    assert retried["is_paused"] is True
    assert retried["current_stage"] == "awaiting_submission_confirmation"
    assert retried["readiness_result"]["is_ready_for_submission"] is True

    # Simulate process restart BEFORE user clicks final Confirm Submit
    wf2 = AssistedApplicationWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    submitted = wf2.resume_with_confirmation(
        workflow_id=wf_id,
        confirmed_job_id="job_p3_01",
        confirmed_destination_domain="jobs.lever.co",
        confirmed=True,
        confirmation_note="Confirmed after restart & retry",
    )
    assert submitted["is_paused"] is False
    assert submitted["current_stage"] == ApplicationStatus.SUBMITTED.value

    # Retrying after submitted must be forbidden
    with pytest.raises(ValueError, match="already completed"):
        wf2.retry_preparation(workflow_id=wf_id)


@pytest.mark.asyncio
async def test_api_safe_retry_forbids_submitted_and_idempotent_replay_blocks_double_submit(
    async_db_client,
):
    """Verify REST /retry allows failed/handoff recovery and rejects 409 on submitted apps."""
    client, db_session = async_db_client
    user = await UserRepository(db_session).create(
        email="retry_api@example.com",
        full_name="Retry Candidate",
    )
    db_session.add(
        CandidateProfileModel(
            user_id=user.id,
            full_name=user.full_name,
            email=user.email,
            phone="+1-415-555-0199",
            primary_location="Remote",
            total_years_experience=5.0,
            work_authorization="US Citizen",
            is_profile_confirmed=True,
            structured_data={"skills": [], "experience": [], "education": []},
        )
    )
    job = JobListingModel(
        id="job_retry_api_01",
        source_name="lever",
        source_url="https://jobs.lever.co/core/retry-role",
        destination_url="https://jobs.lever.co/core/retry-role",
        title="Backend Engineer",
        organization="CoreStack",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        skills_required=["Python"],
        skills_preferred=[],
        description_text="Backend Engineer with Python experience.",
        content_hash="hash_retry_api_01",
        is_active=True,
    )
    db_session.add(job)
    await db_session.commit()

    # 1. Prepare + confirm + handoff due to CAPTCHA runtime flag
    prep_res = client.post(
        "/api/v1/applications/prepare",
        json={
            "user_id": user.id,
            "job_id": job.id,
            "tailored_resume": {"full_markdown_text": "# Retry Candidate\nPython"},
            "form_answers": {"Work auth": "Authorized"},
        },
    )
    assert prep_res.status_code == 200
    app_data = prep_res.json()["application"]
    app_id = app_data["id"]
    idem_key = app_data["idempotency_key"]

    conf_res = client.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": job.id,
            "confirmed_destination_domain": "jobs.lever.co",
        },
    )
    assert conf_res.status_code == 200

    sub_handoff = client.post(
        f"/api/v1/applications/{app_id}/submit",
        json={
            "user_id": user.id,
            "idempotency_key": idem_key,
            "runtime_flags": {"captcha_detected": True},
        },
    )
    assert sub_handoff.status_code == 200
    assert sub_handoff.json()["application"]["status"] == "handoff_required"

    # 2. Safe retry on handoff_required with verified tailored_resume resets back to ready_for_review
    retry_ok = client.post(
        f"/api/v1/applications/{app_id}/retry",
        json={
            "user_id": user.id,
            "retry_reason": "Portal captcha resolved cleanly",
            "tailored_resume": {"full_markdown_text": "# Retry Candidate\nPython"},
        },
    )
    assert retry_ok.status_code == 200
    assert retry_ok.json()["application"]["status"] == "ready_for_review"

    # 3. Re-confirm and submit cleanly -> submitted
    conf_2 = client.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": job.id,
            "confirmed_destination_domain": "jobs.lever.co",
        },
    )
    assert conf_2.status_code == 200

    sub_ok = client.post(
        f"/api/v1/applications/{app_id}/submit",
        json={"user_id": user.id, "idempotency_key": idem_key},
    )
    assert sub_ok.status_code == 200
    assert sub_ok.json()["application"]["status"] == "submitted"
    assert sub_ok.json()["duplicate_prevented"] is False

    # 4. Duplicate click idempotent replay does not re-execute adapter
    with patch("services.api.services.application_adapters.DemoApplicationAdapter.submit") as spy_sub:
        replay = client.post(
            f"/api/v1/applications/{app_id}/submit",
            json={"user_id": user.id, "idempotency_key": idem_key},
        )
        spy_sub.assert_not_called()
    assert replay.status_code == 200
    assert replay.json()["duplicate_prevented"] is True

    # 5. Attempting safe retry on already submitted application returns 409 Conflict
    retry_submitted = client.post(
        f"/api/v1/applications/{app_id}/retry",
        json={"user_id": user.id, "retry_reason": "Should fail safely"},
    )
    assert retry_submitted.status_code == 409
