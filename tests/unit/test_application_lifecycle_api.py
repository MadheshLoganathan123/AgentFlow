from unittest.mock import patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.db.base import Base
from packages.db.models import CandidateProfileModel, JobListingModel
from packages.db.repositories.audit_repo import AuditEventRepository
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.main import app
from services.api.services.application_adapters import DemoApplicationAdapter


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


async def _seed_user_profile_job_package(
    session: AsyncSession,
    email: str,
    full_name: str,
    job_id: str,
    destination_url: str,
    approve_package: bool = True,
):
    user_repo = UserRepository(session)
    user = await user_repo.create(email=email, full_name=full_name)

    session.add(
        CandidateProfileModel(
            user_id=user.id,
            full_name=full_name,
            email=email,
            phone="+1-415-555-0100",
            primary_location="San Francisco, CA",
            work_authorization="US Citizen",
            is_profile_confirmed=True,
            structured_data={"skills": [], "experience": [], "education": []},
        )
    )

    job_row = JobListingModel(
        id=job_id,
        source_name="lever" if "lever.co" in destination_url else "company_site",
        source_url=destination_url,
        destination_url=destination_url,
        title="Senior Backend Engineer",
        organization="CloudScale Labs",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        skills_required=["Python", "FastAPI"],
        skills_preferred=[],
        description_text="Build Python and FastAPI backend services.",
        content_hash=f"hash_{job_id}",
        is_active=True,
    )
    session.add(job_row)

    pkg_repo = ApplicationPackageRepository(session)
    pkg = await pkg_repo.save_package(
        user_id=user.id,
        job_id=job_row.id,
        tailored_resume={
            "title": "Tailored Resume",
            "full_markdown_text": f"# {full_name}\nSenior Backend Engineer",
            "unsupported_claim_warnings": [],
        },
        cover_letter={"full_text": "Dear Hiring Team, I am excited to apply."},
        form_answers={"Work authorization?": "US Citizen"},
    )
    if approve_package:
        await pkg_repo.update_approval(user_id=user.id, package_id=pkg.id, is_user_approved=True)
    await session.commit()
    return user, job_row, pkg


@pytest.mark.asyncio
async def test_phase3_prepare_confirm_submit_idempotent_and_audit_trail(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
):
    """
    End-to-end Phase 3 flow:
    prepare -> list/get -> confirm -> submit -> duplicate submit blocked idempotently
    -> chronological events + global audit log + unsafe retry rejected.
    """
    user, job_row, pkg = await _seed_user_profile_job_package(
        async_test_session,
        email="p3_happy@example.com",
        full_name="Nina Happy",
        job_id="job_p3_lever_01",
        destination_url="https://jobs.lever.co/cloudscale/senior-backend",
        approve_package=True,
    )

    # 1. Prepare application
    prep_resp = client_with_session.post(
        "/api/v1/applications/prepare",
        json={"user_id": user.id, "job_id": job_row.id, "package_id": pkg.id},
    )
    assert prep_resp.status_code == 200, prep_resp.text
    prep_data = prep_resp.json()
    assert prep_data["created"] is True
    app_rec = prep_data["application"]
    app_id = app_rec["id"]
    idem_key = app_rec["idempotency_key"]
    assert app_rec["status"] == "ready_for_review"
    assert prep_data["preview"]["is_supported_adapter"] is True

    # Cannot submit prior to explicit confirmation
    pre_submit = client_with_session.post(
        f"/api/v1/applications/{app_id}/submit",
        json={"user_id": user.id, "idempotency_key": idem_key},
    )
    assert pre_submit.status_code == 409

    # 2. Confirm exact job & destination mismatch checks
    bad_job_confirm = client_with_session.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": "wrong_job_id",
            "confirmed_destination_domain": "jobs.lever.co",
        },
    )
    assert bad_job_confirm.status_code == 400

    bad_domain_confirm = client_with_session.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "evil.example.com",
        },
    )
    assert bad_domain_confirm.status_code == 400

    # Valid confirmation
    confirm_resp = client_with_session.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "jobs.lever.co",
            "confirmation_note": "Verified destination and payload",
        },
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    assert confirm_resp.json()["status"] == "user_confirmed"
    assert confirm_resp.json()["user_confirmed_at"] is not None

    # 3. Submit once -> executes adapter
    submit_resp = client_with_session.post(
        f"/api/v1/applications/{app_id}/submit",
        json={"user_id": user.id, "idempotency_key": idem_key},
    )
    assert submit_resp.status_code == 200, submit_resp.text
    sub_data = submit_resp.json()
    assert sub_data["duplicate_prevented"] is False
    assert sub_data["application"]["status"] == "submitted"
    assert sub_data["result"]["status"] == "submitted"

    # 4. Duplicate click -> returns idempotently without re-invoking adapter.submit
    with patch.object(DemoApplicationAdapter, "submit") as mock_submit:
        dup_resp = client_with_session.post(
            f"/api/v1/applications/{app_id}/submit",
            json={"user_id": user.id, "idempotency_key": idem_key},
        )
        assert dup_resp.status_code == 200
        assert dup_resp.json()["duplicate_prevented"] is True
        assert dup_resp.json()["application"]["status"] == "submitted"
        mock_submit.assert_not_called()

    # 5. Unsafe retry on submitted application MUST return 409 Conflict
    unsafe_retry = client_with_session.post(
        f"/api/v1/applications/{app_id}/retry",
        json={"user_id": user.id, "reason": "Attempt blind retry"},
    )
    assert unsafe_retry.status_code == 409

    # 6. List, Get, Events & Global Audit Events
    list_resp = client_with_session.get(f"/api/v1/applications?user_id={user.id}&status=submitted")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    get_resp = client_with_session.get(f"/api/v1/applications/{app_id}?user_id={user.id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["id"] == app_id

    events_resp = client_with_session.get(
        f"/api/v1/applications/{app_id}/events?user_id={user.id}"
    )
    assert events_resp.status_code == 200
    event_types = [e["event_type"] for e in events_resp.json()]
    assert event_types == ["application_created", "user_confirmed", "submission_submitted"]

    audit_events = await AuditEventRepository(async_test_session).get_events_for_user(user.id)
    audit_types = {e.event_type for e in audit_events}
    assert {
        "application_prepared",
        "application_user_confirmed",
        "application_submitted",
        "duplicate_submission_prevented",
    }.issubset(audit_types)


@pytest.mark.asyncio
async def test_phase3_blocker_blocks_confirm_until_resolved(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
):
    """Unapproved package leaves status in `draft` and blocks confirmation until resolved."""
    user, job_row, pkg = await _seed_user_profile_job_package(
        async_test_session,
        email="p3_blocker@example.com",
        full_name="Blocker User",
        job_id="job_p3_blocker_01",
        destination_url="https://jobs.lever.co/cloudscale/blocker-role",
        approve_package=False,
    )

    prep_1 = client_with_session.post(
        "/api/v1/applications/prepare",
        json={"user_id": user.id, "job_id": job_row.id, "package_id": pkg.id},
    )
    assert prep_1.status_code == 200
    assert prep_1.json()["application"]["status"] == "draft"
    app_id = prep_1.json()["application"]["id"]

    # Attempting to confirm while drafted/blocked returns 409
    confirm_blocked = client_with_session.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": user.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "jobs.lever.co",
        },
    )
    assert confirm_blocked.status_code == 409

    # Resolve blocker by approving package and re-preparing idempotently
    pkg_repo = ApplicationPackageRepository(async_test_session)
    await pkg_repo.update_approval(user_id=user.id, package_id=pkg.id, is_user_approved=True)
    await async_test_session.commit()

    prep_2 = client_with_session.post(
        "/api/v1/applications/prepare",
        json={"user_id": user.id, "job_id": job_row.id, "package_id": pkg.id},
    )
    assert prep_2.status_code == 200
    assert prep_2.json()["created"] is False
    assert prep_2.json()["application"]["id"] == app_id
    assert prep_2.json()["application"]["status"] == "ready_for_review"


@pytest.mark.asyncio
async def test_phase3_external_handoff_safe_retry_and_withdraw_isolation(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
):
    """
    Verify CAPTCHA/external handoff path, safe preparation retry (from handoff_required),
    terminal withdraw lock, and strict cross-account user isolation.
    """
    alice, job_row, pkg_a = await _seed_user_profile_job_package(
        async_test_session,
        email="alice_p3@example.com",
        full_name="Alice P3",
        job_id="job_p3_ext_01",
        destination_url="https://careers.acme-robotics.com/apply/777",
        approve_package=True,
    )
    bob = await UserRepository(async_test_session).create(
        email="bob_p3@example.com", full_name="Bob P3"
    )
    await async_test_session.commit()

    prep = client_with_session.post(
        "/api/v1/applications/prepare",
        json={"user_id": alice.id, "job_id": job_row.id, "package_id": pkg_a.id},
    )
    assert prep.status_code == 200
    app_id = prep.json()["application"]["id"]
    idem_key = prep.json()["application"]["idempotency_key"]
    assert prep.json()["preview"]["adapter_name"] == "external_handoff_adapter"

    # Cross-tenant isolation: Bob cannot read, confirm, submit, retry, or withdraw Alice's app
    assert client_with_session.get(f"/api/v1/applications/{app_id}?user_id={bob.id}").status_code == 404
    assert client_with_session.get(f"/api/v1/applications/{app_id}/events?user_id={bob.id}").status_code == 404
    assert client_with_session.get(f"/api/v1/applications?user_id={bob.id}").json() == []
    assert client_with_session.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": bob.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "careers.acme-robotics.com",
        },
    ).status_code == 404
    assert client_with_session.post(
        f"/api/v1/applications/{app_id}/submit",
        json={"user_id": bob.id, "idempotency_key": idem_key},
    ).status_code == 404
    assert client_with_session.post(
        f"/api/v1/applications/{app_id}/retry",
        json={"user_id": bob.id},
    ).status_code == 404
    assert client_with_session.post(
        f"/api/v1/applications/{app_id}/withdraw",
        json={"user_id": bob.id},
    ).status_code == 404

    # Alice confirms and runs external handoff
    conf = client_with_session.post(
        f"/api/v1/applications/{app_id}/confirm",
        json={
            "user_id": alice.id,
            "confirmed_job_id": job_row.id,
            "confirmed_destination_domain": "careers.acme-robotics.com",
        },
    )
    assert conf.status_code == 200

    sub = client_with_session.post(
        f"/api/v1/applications/{app_id}/submit",
        json={"user_id": alice.id, "idempotency_key": idem_key},
    )
    assert sub.status_code == 200
    assert sub.json()["application"]["status"] == "handoff_required"
    assert sub.json()["result"]["handoff_url"] == "https://careers.acme-robotics.com/apply/777"

    # Safe preparation retry on handoff_required resets cleanly to ready_for_review without submitting
    retry_resp = client_with_session.post(
        f"/api/v1/applications/{app_id}/retry",
        json={"user_id": alice.id, "reason": "Refresh preview before manual completion"},
    )
    assert retry_resp.status_code == 200, retry_resp.text
    assert retry_resp.json()["application"]["status"] == "ready_for_review"

    # Withdraw locks the record terminally
    wd = client_with_session.post(
        f"/api/v1/applications/{app_id}/withdraw",
        json={"user_id": alice.id, "reason": "Accepted another offer"},
    )
    assert wd.status_code == 200
    assert wd.json()["status"] == "withdrawn"

    # Post-withdraw actions blocked
    assert (
        client_with_session.post(
            f"/api/v1/applications/{app_id}/confirm",
            json={
                "user_id": alice.id,
                "confirmed_job_id": job_row.id,
                "confirmed_destination_domain": "careers.acme-robotics.com",
            },
        ).status_code
        == 409
    )
