import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.db.base import Base
from packages.db.models import CandidateProfileModel, JobListingModel
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.main import app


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


@pytest.mark.asyncio
async def test_week4_e2e_shortlist_to_package_confirm_submit_and_audit_notifications(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
):
    """
    Week 4 End-of-Week Demo Acceptance Test:
    Shortlist -> generate & approve package -> workflow readiness preview
    -> explicit confirm -> submit -> duplicate click prevented
    -> Status Board + Event Timeline + User Notifications + Audit Runs/Events visible.
    """
    user_repo = UserRepository(async_test_session)
    alice = await user_repo.create(email="e2e_alice@example.com", full_name="Alice E2E")
    bob = await user_repo.create(email="e2e_bob@example.com", full_name="Bob E2E")

    async_test_session.add(
        CandidateProfileModel(
            user_id=alice.id,
            full_name=alice.full_name,
            email=alice.email,
            phone="+1-415-555-0199",
            primary_location="San Francisco, CA",
            total_years_experience=6.0,
            work_authorization="US Citizen",
            is_profile_confirmed=True,
            structured_data={
                "skills": [
                    {
                        "name": "Python",
                        "category": "technical",
                        "verification_state": "verified_fact",
                    },
                    {
                        "name": "FastAPI",
                        "category": "technical",
                        "verification_state": "verified_fact",
                    },
                ],
                "experience": [
                    {
                        "company": "ScaleSystems",
                        "title": "Senior Backend Engineer",
                        "start_date": "2020-01",
                        "is_current": True,
                        "highlights": ["Built distributed Python/FastAPI microservices."],
                        "skills_used": ["Python", "FastAPI"],
                        "evidence": {
                            "source_type": "resume_text",
                            "source_identifier": "resume_p1",
                            "raw_snippet": "Senior Backend Engineer at ScaleSystems",
                        },
                    }
                ],
                "education": [],
            },
        )
    )
    job = JobListingModel(
        id="job_e2e_w4_01",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/e2e-backend",
        destination_url="https://jobs.lever.co/cloudscale/e2e-backend",
        title="Senior Backend Engineer",
        organization="CloudScale",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        skills_required=["Python", "FastAPI"],
        skills_preferred=[],
        description_text="Build Python and FastAPI backend services at CloudScale.",
        content_hash="hash_e2e_w4_01",
        is_active=True,
    )
    async_test_session.add(job)
    await async_test_session.commit()

    # 1. Shortlist role
    shortlist_resp = client_with_session.post(
        f"/api/v1/jobs/{job.id}/action",
        json={"user_id": alice.id, "status": "shortlisted", "notes": "Strong skill match"},
    )
    assert shortlist_resp.status_code == 200, shortlist_resp.text
    assert shortlist_resp.json()["status"] == "shortlisted"

    # 2. Generate tailored package & approve it
    pkg_prep = client_with_session.post(
        "/api/v1/packages/prepare",
        json={"user_id": alice.id, "job_id": job.id, "save_to_db": True},
    )
    assert pkg_prep.status_code == 200, pkg_prep.text
    pkg_id = pkg_prep.json()["package_id"]
    pkg_wf_id = pkg_prep.json()["workflow_id"]
    assert pkg_id is not None

    pkg_approve = client_with_session.post(
        f"/api/v1/packages/{pkg_id}/approve",
        json={"user_id": alice.id, "workflow_id": pkg_wf_id, "approved": True},
    )
    assert pkg_approve.status_code == 200, pkg_approve.text
    assert pkg_approve.json()["is_user_approved"] is True

    # 3. Start AssistedApplicationWorkflow -> readiness & preview -> pause at confirmation gate
    assist_start = client_with_session.post(
        "/api/v1/applications/workflow/start",
        json={"user_id": alice.id, "job_id": job.id, "package_id": pkg_id},
    )
    assert assist_start.status_code == 200, assist_start.text
    assist_data = assist_start.json()
    assist_wf_id = assist_data["workflow_id"]
    app_id = assist_data["application_id"]
    assert assist_data["is_paused"] is True
    assert assist_data["current_stage"] == "awaiting_submission_confirmation"
    assert assist_data["application"]["status"] == "ready_for_review"

    # Notification Center should show awaiting confirmation while paused
    notifs_pre = client_with_session.get(f"/api/v1/audit/notifications?user_id={alice.id}")
    assert notifs_pre.status_code == 200
    assert any(n["category"] == "confirmation_needed" for n in notifs_pre.json())

    # 4. Explicit per-job confirmation -> submits cleanly
    assist_confirm = client_with_session.post(
        f"/api/v1/applications/workflow/{assist_wf_id}/confirm",
        json={
            "user_id": alice.id,
            "confirmed_job_id": job.id,
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmed": True,
            "confirmation_note": "E2E verified exact role & destination",
        },
    )
    assert assist_confirm.status_code == 200, assist_confirm.text
    assert assist_confirm.json()["application"]["status"] == "submitted"

    # 5. Duplicate click prevention
    dup_confirm = client_with_session.post(
        f"/api/v1/applications/workflow/{assist_wf_id}/confirm",
        json={
            "user_id": alice.id,
            "confirmed_job_id": job.id,
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmed": True,
        },
    )
    assert dup_confirm.status_code == 200
    assert dup_confirm.json()["duplicate_prevented"] is True

    # 6. Status Board, Timeline, Notifications & Audit Telemetry visible for Alice
    apps_resp = client_with_session.get(f"/api/v1/applications?user_id={alice.id}")
    assert apps_resp.status_code == 200
    assert len(apps_resp.json()) == 1
    assert apps_resp.json()[0]["status"] == "submitted"

    events_resp = client_with_session.get(
        f"/api/v1/applications/{app_id}/events?user_id={alice.id}"
    )
    assert events_resp.status_code == 200
    assert [e["to_status"] for e in events_resp.json()] == [
        "ready_for_review",
        "user_confirmed",
        "submitted",
    ]

    notifs_post = client_with_session.get(f"/api/v1/audit/notifications?user_id={alice.id}")
    assert notifs_post.status_code == 200
    assert any(n["category"] == "application_submitted" for n in notifs_post.json())

    runs_resp = client_with_session.get(f"/api/v1/audit/runs?user_id={alice.id}")
    assert runs_resp.status_code == 200
    assert {r["agent_name"] for r in runs_resp.json()} >= {
        "application_readiness_agent",
        "application_agent",
    }

    audit_events_resp = client_with_session.get(f"/api/v1/audit/events?user_id={alice.id}")
    assert audit_events_resp.status_code == 200
    assert any(e["event_type"] == "assisted_workflow_submitted" for e in audit_events_resp.json())

    # 7. Cross-account isolation on audit runs, audit events, and notifications
    assert client_with_session.get(f"/api/v1/audit/runs?user_id={bob.id}").json() == []
    assert client_with_session.get(f"/api/v1/audit/events?user_id={bob.id}").json() == []
    assert client_with_session.get(f"/api/v1/audit/notifications?user_id={bob.id}").json() == []


@pytest.mark.asyncio
async def test_week4_e2e_captcha_handoff_and_blocker_notifications(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
):
    """
    Verify CAPTCHA triggers safe handoff notification with portal URL,
    and readiness blockers trigger blocker notification while refusing confirmation.
    """
    user_repo = UserRepository(async_test_session)
    user = await user_repo.create(email="e2e_handoff@example.com", full_name="Handoff User")

    # Job 1: CAPTCHA-protected role
    job_captcha = JobListingModel(
        id="job_e2e_captcha_01",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/captcha-role",
        destination_url="https://jobs.lever.co/cloudscale/captcha-role",
        title="Platform Engineer",
        organization="CloudScale",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        skills_required=["Python"],
        skills_preferred=[],
        description_text="Platform role protected by interactive CAPTCHA.",
        content_hash="hash_e2e_captcha_01",
        is_active=True,
    )
    async_test_session.add(job_captcha)
    await async_test_session.commit()

    start_cap = client_with_session.post(
        "/api/v1/applications/workflow/start",
        json={
            "user_id": user.id,
            "job_id": job_captcha.id,
            "candidate_profile": {
                "user_id": user.id,
                "full_name": "Handoff User",
                "email": user.email,
                "work_authorization": "US Citizen",
                "is_profile_confirmed": True,
            },
            "tailored_resume": {"full_markdown_text": "# Handoff User\nPython"},
            "is_package_approved": True,
            "runtime_flags": {"captcha_detected": True},
        },
    )
    assert start_cap.status_code == 200
    wf_cap = start_cap.json()["workflow_id"]

    conf_cap = client_with_session.post(
        f"/api/v1/applications/workflow/{wf_cap}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": job_captcha.id,
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmed": True,
        },
    )
    assert conf_cap.status_code == 200
    assert conf_cap.json()["application"]["status"] == "handoff_required"

    # Job 2: Unapproved / blocked application
    start_blk = client_with_session.post(
        "/api/v1/applications/workflow/start",
        json={
            "user_id": user.id,
            "candidate_profile": {
                "user_id": user.id,
                "full_name": "Handoff User",
                "email": user.email,
                "work_authorization": None,
            },
            "job_listing": {
                "id": "job_e2e_blocked_02",
                "source_name": "greenhouse",
                "source_url": "https://boards.greenhouse.io/orbital/jobs/99",
                "destination_url": "https://boards.greenhouse.io/orbital/jobs/99",
                "title": "AI Architect",
                "organization": "Orbital",
                "location": "Remote",
                "description_text": "AI architecture role.",
                "content_hash": "hash_e2e_blocked_02",
            },
            "tailored_resume": {"full_markdown_text": "# Resume"},
            "is_package_approved": False,
        },
    )
    assert start_blk.status_code == 200
    assert start_blk.json()["application"]["status"] == "draft"
    wf_blk = start_blk.json()["workflow_id"]

    # Confirming blocked workflow must return 409
    conf_blk = client_with_session.post(
        f"/api/v1/applications/workflow/{wf_blk}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": "job_e2e_blocked_02",
            "confirmed_destination_domain": "boards.greenhouse.io",
            "confirmed": True,
        },
    )
    assert conf_blk.status_code == 409

    # Notifications surface BOTH handoff_required (with portal URL) and readiness_blocker
    notifs = client_with_session.get(f"/api/v1/audit/notifications?user_id={user.id}").json()
    categories = {n["category"]: n for n in notifs}
    assert "handoff_required" in categories
    assert categories["handoff_required"]["action_url"] == job_captcha.destination_url
    assert "readiness_blocker" in categories
