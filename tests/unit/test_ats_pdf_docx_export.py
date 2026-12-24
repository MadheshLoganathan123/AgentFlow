import hashlib
import io
import json
import zipfile

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from pypdf import PdfReader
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
from services.api.services.ats_exporter import ATSResumeExporter
from services.api.services.extractor import ResumeExtractorService


def _sample_tailored_resume():
    return {
        "job_id": "job_ats_01",
        "job_title": "Staff Backend Engineer",
        "organization": "CloudScale",
        "candidate_name": "Alex Rivera",
        "professional_summary": "Senior Python and FastAPI architect with 7 years scaling distributed APIs.",
        "emphasized_skills": ["Python", "FastAPI", "PostgreSQL"],
        "other_skills": ["Docker", "Kafka"],
        "experience_entries": [
            {
                "company": "DataFlow Corp",
                "title": "Senior Backend Engineer",
                "location": "San Francisco, CA",
                "start_date": "2021-01",
                "end_date": "Present",
                "is_current": True,
                "highlights": [
                    "Designed idempotent payment ingestion endpoints with FastAPI and PostgreSQL.",
                    "Reduced tail latency by 42% across high-throughput Kafka consumers.",
                ],
            }
        ],
        "education_entries": [
            {
                "institution": "UC Berkeley",
                "degree": "BS Computer Science",
                "field_of_study": "Computer Science",
                "graduation_year": 2018,
            }
        ],
        "full_markdown_text": "# Alex Rivera\nStaff Backend Engineer — CloudScale",
    }


def _sample_candidate_profile():
    return {
        "user_id": "usr_ats_01",
        "full_name": "Alex Rivera",
        "email": "alex.rivera@example.com",
        "phone": "+1-415-555-0142",
        "primary_location": "San Francisco, CA",
    }


def test_ats_resume_pdf_typst_and_reportlab_round_trip():
    """Verify both Typst and ReportLab produce ATS-parseable single-column PDFs."""
    resume = _sample_tailored_resume()
    profile = _sample_candidate_profile()

    # Typst (primary) and ReportLab (fallback)
    for prefer_typst, expected_engine in [(True, "typst"), (False, "reportlab")]:
        pdf_bytes, engine = ATSResumeExporter.export_resume_pdf(
            resume,
            job_title="Staff Backend Engineer",
            company="CloudScale",
            candidate_profile=profile,
            prefer_typst=prefer_typst,
        )
        assert pdf_bytes.startswith(b"%PDF-")
        if not prefer_typst:
            assert engine == expected_engine

        reader = PdfReader(io.BytesIO(pdf_bytes))
        extracted = "\n".join((p.extract_text() or "") for p in reader.pages)
        assert "Alex Rivera" in extracted
        assert "alex.rivera@example.com" in extracted
        assert "Python" in extracted
        assert "DataFlow Corp" in extracted
        assert "UC Berkeley" in extracted


def test_ats_resume_and_cover_letter_docx_round_trip():
    """Verify python-docx produces OOXML files readable by standard DOCX extractors."""
    resume = _sample_tailored_resume()
    profile = _sample_candidate_profile()

    docx_bytes = ATSResumeExporter.export_resume_docx(
        resume,
        job_title="Staff Backend Engineer",
        company="CloudScale",
        candidate_profile=profile,
    )
    assert docx_bytes.startswith(b"PK")

    extracted = ResumeExtractorService.extract_text_from_docx(docx_bytes)
    assert "Alex Rivera" in extracted
    assert "DataFlow Corp" in extracted
    assert "FastAPI" in extracted

    cl_docx = ATSResumeExporter.export_cover_letter_docx(
        {
            "candidate_name": "Alex Rivera",
            "job_title": "Staff Backend Engineer",
            "organization": "CloudScale",
            "salutation": "Dear CloudScale Engineering Team,",
            "paragraphs": [
                {"text": "I have architected FastAPI systems cleanly at DataFlow Corp."},
            ],
        },
        contact_line="alex.rivera@example.com",
    )
    assert cl_docx.startswith(b"PK")
    cl_extracted = ResumeExtractorService.extract_text_from_docx(cl_docx)
    assert "Dear CloudScale Engineering Team," in cl_extracted
    assert "FastAPI systems cleanly" in cl_extracted


def test_ats_preview_and_single_document_export_endpoints():
    """Verify POST /export-document and POST /ats-preview stream valid PDF/DOCX and diagnostics."""
    client = TestClient(app)
    resume = _sample_tailored_resume()
    profile = _sample_candidate_profile()

    # 1. ATS round-trip preview endpoint
    preview_res = client.post(
        "/api/v1/packages/ats-preview",
        json={
            "user_id": "usr_demo_01",
            "job_title": "Staff Backend Engineer",
            "company": "CloudScale",
            "candidate_profile": profile,
            "tailored_resume": resume,
        },
    )
    assert preview_res.status_code == 200
    preview_data = preview_res.json()
    assert preview_data["ats_safe_single_column"] is True
    assert preview_data["pdf_parseable"] is True
    assert preview_data["docx_parseable"] is True
    assert preview_data["pdf_word_count"] >= 20
    assert "Alex Rivera" in preview_data["pdf_extracted_preview"]
    assert "Alex Rivera" in preview_data["docx_extracted_preview"]

    # 2. Direct single-file PDF & DOCX downloads
    for doc_type, fmt, magic, expected_ct in [
        ("resume", "pdf", b"%PDF-", "application/pdf"),
        ("resume", "docx", b"PK", "wordprocessingml.document"),
        ("cover_letter", "pdf", b"%PDF-", "application/pdf"),
        ("cover_letter", "docx", b"PK", "wordprocessingml.document"),
    ]:
        dl = client.post(
            "/api/v1/packages/export-document",
            json={
                "user_id": "usr_demo_01",
                "doc_type": doc_type,
                "format": fmt,
                "job_title": "Staff Backend Engineer",
                "company": "CloudScale",
                "candidate_profile": profile,
                "tailored_resume": resume,
                "cover_letter": {"full_text": "Grounded application cover letter for CloudScale."},
            },
        )
        assert dl.status_code == 200
        assert dl.content.startswith(magic)
        assert expected_ct in dl.headers["content-type"]

    bad_fmt = client.post(
        "/api/v1/packages/export-document",
        json={
            "user_id": "usr_demo_01",
            "doc_type": "resume",
            "format": "exe",
            "tailored_resume": resume,
        },
    )
    assert bad_fmt.status_code == 400


def test_export_bundle_zip_includes_verified_pdf_and_docx_files():
    """Verify ZIP bundle includes ATS PDFs & DOCXs with valid SHA-256 manifest & report."""
    client = TestClient(app)
    res = client.post(
        "/api/v1/packages/export-bundle",
        json={
            "user_id": "usr_demo_01",
            "package_id": "pkg_zip_ats_01",
            "job_id": "job_ats_01",
            "job_title": "Staff Backend Engineer",
            "company": "CloudScale",
            "candidate_profile": _sample_candidate_profile(),
            "tailored_resume": _sample_tailored_resume(),
            "cover_letter": {"full_text": "Dear CloudScale Team, applying with Python/FastAPI experience."},
        },
    )
    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content), mode="r") as zf:
        expected_entries = {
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
        assert set(zf.namelist()) == expected_entries
        assert zf.read("tailored_resume.pdf").startswith(b"%PDF-")
        assert zf.read("tailored_resume.docx").startswith(b"PK")
        assert zf.read("cover_letter.pdf").startswith(b"%PDF-")
        assert zf.read("cover_letter.docx").startswith(b"PK")

        manifest = json.loads(zf.read("package_manifest.json").decode("utf-8"))
        assert manifest["ats_parse_report"]["ats_safe_single_column"] is True
        for fname, digest in manifest["file_sha256"].items():
            assert hashlib.sha256(zf.read(fname)).hexdigest() == digest


@pytest_asyncio.fixture
async def db_client():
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
async def test_persisted_package_download_enforces_user_isolation(db_client):
    """Verify GET /packages/{id}/download serves PDF/DOCX to owner only."""
    client, db_session = db_client
    await UserRepository(db_session).create(
        user_id="usr_ats_owner", email="ats_owner@example.com", full_name="Alex Rivera"
    )
    await UserRepository(db_session).create(
        user_id="usr_ats_other", email="ats_other@example.com", full_name="Other User"
    )
    job = await JobRepository(db_session).upsert_job(
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/staff-backend",
        destination_url="https://jobs.lever.co/cloudscale/staff-backend",
        title="Staff Backend Engineer",
        organization="CloudScale",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        content_hash="hash_ats_iso_01",
        description_text="Staff Backend Engineer role.",
    )
    pkg = await ApplicationPackageRepository(db_session).save_package(
        user_id="usr_ats_owner",
        job_id=job.id,
        tailored_resume=_sample_tailored_resume(),
        cover_letter={"full_text": "Grounded cover letter for CloudScale."},
    )
    await db_session.commit()

    ok_pdf = client.get(
        f"/api/v1/packages/{pkg.id}/download?user_id=usr_ats_owner&doc_type=resume&format=pdf",
        headers={"X-User-Id": "usr_ats_owner"},
    )
    assert ok_pdf.status_code == 200 and ok_pdf.content.startswith(b"%PDF-")

    ok_docx = client.get(
        f"/api/v1/packages/{pkg.id}/download?user_id=usr_ats_owner&doc_type=resume&format=docx",
        headers={"X-User-Id": "usr_ats_owner"},
    )
    assert ok_docx.status_code == 200 and ok_docx.content.startswith(b"PK")

    wrong_user = client.get(
        f"/api/v1/packages/{pkg.id}/download?user_id=usr_ats_other&doc_type=resume&format=pdf",
        headers={"X-User-Id": "usr_ats_other"},
    )
    assert wrong_user.status_code == 404

    mismatch = client.get(
        f"/api/v1/packages/{pkg.id}/download?user_id=usr_ats_owner&doc_type=resume&format=pdf",
        headers={"X-User-Id": "usr_ats_other"},
    )
    assert mismatch.status_code == 403
