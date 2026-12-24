import hashlib
import io
import json
import zipfile

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.db.base import Base
from packages.db.repositories import (
    ApplicationPackageRepository,
    JobRepository,
    UserRepository,
)
from packages.db.session import get_async_session
from services.api.main import app


@pytest_asyncio.fixture
async def isolated_db_client():
    """Provide a TestClient backed by an isolated in-memory SQLite async session."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_async_session] = _override_session
    try:
        async with session_maker() as seed_session:
            yield TestClient(app), seed_session
    finally:
        app.dependency_overrides.clear()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


def test_export_bundle_zip_contains_valid_artifacts_and_sha256_manifest():
    """Verify inline/prepared bundle ZIP export builds valid files and matching SHA-256 hashes."""
    client = TestClient(app)
    res = client.post(
        "/api/v1/packages/export-bundle",
        json={
            "user_id": "usr_demo_01",
            "package_id": "pkg_integrity_01",
            "job_id": "job_acme_99",
            "job_title": "Staff Backend Engineer",
            "company": "Acme Cloud",
            "tailored_resume": {
                "full_markdown_text": "# Alex Rivera\nBuilt Python FastAPI microservices.",
            },
            "cover_letter": {
                "full_text": "Dear Acme Team, I am excited to contribute to your Python backend.",
            },
            "form_answers": {
                "Work authorization?": "Authorized without sponsorship",
            },
            "email_drafts": [
                {
                    "subject": "Application: Staff Backend Engineer — Acme Cloud",
                    "tone": "concise",
                    "body": "Hello Hiring Team, sharing my application materials for review.",
                }
            ],
            "unsupported_claim_warnings": ["Confirm Kubernetes cluster scale metrics before submit."],
            "is_user_approved": True,
        },
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    assert "agentflow_pkg_integrity_01.zip" in res.headers.get("content-disposition", "")

    with zipfile.ZipFile(io.BytesIO(res.content), mode="r") as zf:
        names = set(zf.namelist())
        assert names == {
            "tailored_resume.pdf",
            "tailored_resume.docx",
            "tailored_resume.md",
            "cover_letter.pdf",
            "cover_letter.docx",
            "cover_letter.txt",
            "application_answers.json",
            "outreach_emails.txt",
            "package_manifest.json",
        }
        manifest = json.loads(zf.read("package_manifest.json").decode("utf-8"))
        assert manifest["package_id"] == "pkg_integrity_01"
        assert manifest["is_user_approved"] is True
        assert manifest["unsupported_claim_warnings"] == [
            "Confirm Kubernetes cluster scale metrics before submit."
        ]

        for filename, expected_hash in manifest["file_sha256"].items():
            actual_hash = hashlib.sha256(zf.read(filename)).hexdigest()
            assert actual_hash == expected_hash

        assert "Alex Rivera" in zf.read("tailored_resume.md").decode("utf-8")
        assert "Acme Team" in zf.read("cover_letter.txt").decode("utf-8")
        assert "NEVER AUTO-SENT" in zf.read("outreach_emails.txt").decode("utf-8")


@pytest.mark.asyncio
async def test_persisted_package_export_enforces_user_isolation(isolated_db_client):
    """Verify GET /packages/{id}/export succeeds for owner and blocks other users."""
    client, db_session = isolated_db_client
    user_repo = UserRepository(db_session)
    job_repo = JobRepository(db_session)
    pkg_repo = ApplicationPackageRepository(db_session)

    await user_repo.create(user_id="usr_owner_01", email="owner01@example.com", full_name="Owner One")
    await user_repo.create(user_id="usr_attacker_02", email="attacker02@example.com", full_name="Attacker Two")
    job = await job_repo.upsert_job(
        source_name="lever",
        source_url="https://jobs.lever.co/iso/backend",
        destination_url="https://jobs.lever.co/iso/backend",
        title="Backend Engineer",
        organization="IsoTech",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        content_hash="hash_iso_01",
        description_text="Build Python and SQLAlchemy APIs cleanly.",
    )
    saved_pkg = await pkg_repo.save_package(
        user_id="usr_owner_01",
        job_id=job.id,
        tailored_resume={
            "job_title": "Backend Engineer",
            "organization": "IsoTech",
            "full_markdown_text": "# Owner Resume\nPython + SQLAlchemy",
        },
        cover_letter={"full_text": "Owner grounded cover letter."},
        form_answers={"Years of Python": "6"},
        unsupported_claim_warnings=[],
    )
    await db_session.commit()

    # Owner download succeeds
    ok_res = client.get(
        f"/api/v1/packages/{saved_pkg.id}/export?user_id=usr_owner_01",
        headers={"X-User-Id": "usr_owner_01"},
    )
    assert ok_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(ok_res.content), mode="r") as zf:
        manifest = json.loads(zf.read("package_manifest.json").decode("utf-8"))
        assert manifest["user_id"] == "usr_owner_01"
        assert "Owner Resume" in zf.read("tailored_resume.md").decode("utf-8")

    # Cross-user access fails with 404 (not leaked) and mismatched X-User-Id fails with 403
    wrong_owner = client.get(
        f"/api/v1/packages/{saved_pkg.id}/export?user_id=usr_attacker_02",
        headers={"X-User-Id": "usr_attacker_02"},
    )
    assert wrong_owner.status_code == 404

    mismatch = client.get(
        f"/api/v1/packages/{saved_pkg.id}/export?user_id=usr_owner_01",
        headers={"X-User-Id": "usr_attacker_02"},
    )
    assert mismatch.status_code == 403


def test_audit_security_summary_exposes_redaction_and_budget_fields():
    """Verify security summary telemetry aligns with frontend SecuritySummaryResponse."""
    client = TestClient(app)
    res = client.get("/api/v1/audit/security-summary?user_id=usr_demo_01")
    assert res.status_code == 200
    data = res.json()
    expected_keys = {
        "user_id",
        "log_redaction_active",
        "cross_user_header_guard_active",
        "security_headers_active",
        "rate_limit_enabled",
        "general_rpm_limit",
        "llm_rpm_limit",
        "budget",
    }
    assert expected_keys.issubset(data.keys())
    assert {
        "requests_used",
        "daily_request_limit",
        "total_tokens_used",
        "daily_token_limit",
        "remaining_tokens",
    }.issubset(data["budget"].keys())
