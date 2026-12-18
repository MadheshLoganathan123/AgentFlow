from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.db.base import Base
from packages.db.repositories import (
    ApplicationPackageRepository,
    ApplicationRepository,
    AuditEventRepository,
    EmailDraftRepository,
    InterviewRepository,
    JobRepository,
    ProfileRepository,
)
from packages.db.session import get_async_session
from scripts.seed_demo import DEMO_USER_ID, seed_demo_data
from services.api.main import app
from services.orchestrator.application_prep_workflow import ApplicationPreparationWorkflow
from services.orchestrator.assisted_application_workflow import AssistedApplicationWorkflow
from services.orchestrator.checkpointer import JsonFileCheckpointer


@pytest_asyncio.fixture
async def e2e_client_and_session():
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


@pytest.mark.asyncio
async def test_synthetic_demo_seeder_is_idempotent_and_populates_all_tabs(e2e_client_and_session):
    """Verify synthetic seeder populates all 5 workspace entities idempotently."""
    client, db_session = e2e_client_and_session

    first = await seed_demo_data(db_session, user_id=DEMO_USER_ID)
    second = await seed_demo_data(db_session, user_id=DEMO_USER_ID)

    assert first["synthetic_only"] is True
    assert first["profile_id"] == second["profile_id"]
    assert first["package_id"] == second["package_id"]
    assert first["application_id"] == second["application_id"]

    profile = await ProfileRepository(db_session).get_latest_profile_for_user(DEMO_USER_ID)
    assert profile is not None and profile.is_profile_confirmed is True

    matches = await JobRepository(db_session).list_matches_for_user(DEMO_USER_ID)
    assert len(matches) == 3

    pkgs = await ApplicationPackageRepository(db_session).list_packages_for_user(DEMO_USER_ID)
    assert len(pkgs) == 1

    emails = await EmailDraftRepository(db_session).list_drafts_for_user(DEMO_USER_ID)
    assert len(emails) == 1 and emails[0].is_approved_by_user is False

    plans = await InterviewRepository(db_session).list_plans(DEMO_USER_ID)
    assert len(plans) == 1

    apps = await ApplicationRepository(db_session).list_for_user(DEMO_USER_ID)
    assert len(apps) == 1 and apps[0].status == "ready_for_review"

    events = await AuditEventRepository(db_session).get_events_for_user(DEMO_USER_ID)
    assert len(events) >= 1

    # REST API visibility for seeded user
    apps_res = client.get(f"/api/v1/applications?user_id={DEMO_USER_ID}")
    assert apps_res.status_code == 200 and len(apps_res.json()) == 1


@pytest.mark.asyncio
async def test_phase5_e2e_matrix_happy_path_and_duplicate_click(e2e_client_and_session):
    """
    Covers Section 5 Matrix Cases 1 & 3:
      - Seeded profile -> confirm ready seeded application -> submit cleanly -> submitted
      - Duplicate click returns duplicate_prevented=True with single adapter invocation
    """
    client, db_session = e2e_client_and_session
    seeded = await seed_demo_data(db_session, user_id=DEMO_USER_ID)
    app_id = seeded["application_id"]

    detail = client.get(f"/api/v1/applications/{app_id}?user_id={DEMO_USER_ID}").json()
    idem_key = detail["idempotency_key"]

    conf = client.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": DEMO_USER_ID,
            "confirmed_job_id": "job_seed_lever_01",
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmation_note": "Confirmed seeded happy-path submit",
        },
    )
    assert conf.status_code == 200
    assert conf.json()["status"] == "user_confirmed"

    # First submit executes adapter once
    sub1 = client.post(
        f"/api/v1/applications/{app_id}/submit",
        json={"user_id": DEMO_USER_ID, "idempotency_key": idem_key},
    )
    assert sub1.status_code == 200
    assert sub1.json()["application"]["status"] == "submitted"
    assert sub1.json()["duplicate_prevented"] is False

    # Second click (duplicate submit) must replay idempotently and never re-run adapter
    with patch("services.api.services.application_adapters.DemoApplicationAdapter.submit") as spy_sub:
        sub2 = client.post(
            f"/api/v1/applications/{app_id}/submit",
            json={"user_id": DEMO_USER_ID, "idempotency_key": idem_key},
        )
        spy_sub.assert_not_called()
    assert sub2.status_code == 200
    assert sub2.json()["duplicate_prevented"] is True


@pytest.mark.asyncio
async def test_phase5_e2e_matrix_rejected_approval_prevents_submission(e2e_client_and_session):
    """
    Covers Section 5 Matrix Case 2 (Rejected Approval):
      - Package rejection marks revision_requested cleanly
      - Application workflow decline (`confirmed=False`) stops at `submission_cancelled`
        and NEVER executes submission adapter
    """
    prep = ApplicationPreparationWorkflow()
    paused_prep = prep.start({
        "user_id": "usr_reject_01",
        "extracted_profile": {
            "user_id": "usr_reject_01",
            "full_name": "Morgan Reject",
            "email": "morgan@example.com",
            "skills": [],
            "experience": [],
            "education": [],
        },
        "target_job": {
            "id": "job_reject_01",
            "source_name": "lever",
            "source_url": "https://jobs.lever.co/test/role",
            "destination_url": "https://jobs.lever.co/test/role",
            "title": "Backend Engineer",
            "organization": "TestOrg",
            "location": "Remote",
            "description_text": "Python backend role.",
            "content_hash": "hash_reject_01",
        },
    })
    rejected_prep = prep.resume_with_approval(
        workflow_id=paused_prep["workflow_id"],
        approved=False,
        user_feedback="Need stronger PostgreSQL highlight",
    )
    assert rejected_prep["current_stage"] == "revision_requested"
    assert rejected_prep["package_approved"] is False

    # Application workflow declined at confirmation gate
    client, db_session = e2e_client_and_session
    await seed_demo_data(db_session, user_id=DEMO_USER_ID)
    start_res = client.post(
        "/api/v1/applications/workflow/start",
        json={
            "user_id": DEMO_USER_ID,
            "job_id": "job_seed_greenhouse_02",
            "tailored_resume": {"full_markdown_text": "# Alex Rivera\nPython Kubernetes"},
            "cover_letter": {"full_text": "Grounded cover letter"},
            "form_answers": {"Work authorization": "US Citizen"},
            "is_package_approved": True,
        },
    )
    assert start_res.status_code == 200
    wf_id = start_res.json()["workflow_id"]

    with patch("services.api.services.application_adapters.DemoApplicationAdapter.submit") as spy_sub:
        declined = client.post(
            f"/api/v1/applications/workflow/{wf_id}/confirm",
            json={
                "user_id": DEMO_USER_ID,
                "confirmed_job_id": "job_seed_greenhouse_02",
                "confirmed_destination_domain": "boards.greenhouse.io",
                "confirmed": False,
                "confirmation_note": "User opted out before submission",
            },
        )
        spy_sub.assert_not_called()

    assert declined.status_code == 200
    assert declined.json()["current_stage"] == "submission_cancelled"


@pytest.mark.asyncio
async def test_phase5_e2e_matrix_unsupported_site_triggers_safe_handoff(e2e_client_and_session):
    """
    Covers Section 5 Matrix Case 4 (Unsupported Site Handoff):
      - External portal (`careers.orbitworks.example.org`) pauses at gate, then
        routes safely to `ExternalHandoffAdapter` -> `handoff_required` + portal URL
    """
    client, db_session = e2e_client_and_session
    await seed_demo_data(db_session, user_id=DEMO_USER_ID)

    start_res = client.post(
        "/api/v1/applications/workflow/start",
        json={
            "user_id": DEMO_USER_ID,
            "job_id": "job_seed_external_03",
            "tailored_resume": {"full_markdown_text": "# Alex Rivera\nPython Kafka"},
            "cover_letter": {"full_text": "Grounded cover letter"},
            "form_answers": {"Work auth": "US Citizen"},
            "is_package_approved": True,
        },
    )
    assert start_res.status_code == 200
    wf_id = start_res.json()["workflow_id"]
    assert start_res.json()["preview"]["adapter_name"] == "external_handoff_adapter"
    assert start_res.json()["preview"]["is_supported_adapter"] is False

    with patch("services.api.services.application_adapters.DemoApplicationAdapter.submit") as spy_demo:
        handoff_res = client.post(
            f"/api/v1/applications/workflow/{wf_id}/confirm",
            json={
                "user_id": DEMO_USER_ID,
                "confirmed_job_id": "job_seed_external_03",
                "confirmed_destination_domain": "careers.orbitworks.example.org",
                "confirmed": True,
                "confirmation_note": "Confirm safe external handoff",
            },
        )
        spy_demo.assert_not_called()

    assert handoff_res.status_code == 200
    body = handoff_res.json()
    assert body["application"]["status"] == "handoff_required"
    assert body["application"]["handoff_url"] == "https://careers.orbitworks.example.org/jobs/principal-infra"


def test_phase5_e2e_matrix_interrupted_workflow_resume_after_restart(tmp_path):
    """
    Covers Section 5 Matrix Case 5 (Interrupted Workflow Resume):
      - Starts AssistedApplicationWorkflow, pauses at human gate, persists via JsonFileCheckpointer,
        tears down instance, recovers with a fresh workflow, and completes submission.
    """
    wf_id = "wf_phase5_interrupted_01"
    wf_before_crash = AssistedApplicationWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    paused = wf_before_crash.start({
        "workflow_id": wf_id,
        "user_id": DEMO_USER_ID,
        "extracted_profile": {
            "user_id": DEMO_USER_ID,
            "full_name": "Alex Rivera",
            "email": "alex@example.com",
            "work_authorization": "US Citizen",
            "is_profile_confirmed": True,
        },
        "target_job": {
            "id": "job_interrupted_01",
            "source_name": "lever",
            "source_url": "https://jobs.lever.co/cloudscale/interrupted",
            "destination_url": "https://jobs.lever.co/cloudscale/interrupted",
            "title": "Senior Backend Engineer",
            "organization": "CloudScale",
            "location": "Remote",
            "description_text": "Python backend role.",
            "content_hash": "hash_interrupted_01",
        },
        "tailored_resume": {"full_markdown_text": "# Alex Rivera\nPython FastAPI"},
        "cover_letter": {"full_text": "Grounded cover letter."},
        "form_answers": {"Work auth": "US Citizen"},
        "is_package_approved": True,
    })
    assert paused["is_paused"] is True

    # Simulate complete process loss before creating new workflow controller
    del wf_before_crash
    wf_after_restart = AssistedApplicationWorkflow(checkpointer=JsonFileCheckpointer(tmp_path))
    resumed = wf_after_restart.resume_with_confirmation(
        workflow_id=wf_id,
        confirmed_job_id="job_interrupted_01",
        confirmed_destination_domain="jobs.lever.co",
        confirmed=True,
        confirmation_note="Resumed cleanly after restart",
    )
    assert resumed["is_paused"] is False
    assert resumed["current_stage"] == "submitted"
