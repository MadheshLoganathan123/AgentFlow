import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.contracts.application import AdapterSupportStatus, ApplicationStatus
from packages.contracts.base import EvidenceReference
from packages.contracts.job import JobListing
from packages.contracts.profile import (
    CandidateProfile,
    SkillItem,
    VerificationState,
    WorkExperience,
)
from packages.db.base import Base
from packages.db.models import (
    ApplicationModel,
    CandidateProfileModel,
    JobListingModel,
    PreferenceModel,
)
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.main import app
from services.api.services.application_adapters import (
    ApplicationAdapterRegistry,
    DemoApplicationAdapter,
    ExternalHandoffAdapter,
)
from services.api.services.readiness_service import (
    ApplicationReadinessService,
    compute_application_idempotency_key,
)


@pytest.fixture
def verified_candidate() -> CandidateProfile:
    return CandidateProfile(
        user_id="usr_w4_01",
        full_name="Maya Lin",
        email="maya.lin@example.com",
        phone="+1-415-555-0192",
        primary_location="San Francisco, CA",
        total_years_experience=6.0,
        work_authorization="US Citizen",
        is_profile_confirmed=True,
        skills=[
            SkillItem(
                name="Python",
                category="technical",
                verification_state=VerificationState.VERIFIED_FACT,
            ),
            SkillItem(
                name="FastAPI",
                category="technical",
                verification_state=VerificationState.VERIFIED_FACT,
            ),
        ],
        experience=[
            WorkExperience(
                company="VectorScale Inc",
                title="Senior Backend Engineer",
                location="San Francisco, CA",
                start_date="2021-02",
                end_date="Present",
                is_current=True,
                highlights=["Built async Python services with PostgreSQL."],
                skills_used=["Python", "FastAPI"],
                evidence=EvidenceReference(
                    source_type="resume_text",
                    source_identifier="resume_p1",
                    raw_snippet="Senior Backend Engineer at VectorScale Inc",
                ),
            )
        ],
    )


@pytest.fixture
def supported_job() -> JobListing:
    return JobListing(
        id="job_lever_01",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/senior-backend",
        destination_url="https://jobs.lever.co/cloudscale/senior-backend",
        title="Senior Backend Engineer",
        organization="CloudScale Data",
        location="San Francisco, CA",
        work_mode="hybrid",
        seniority="senior",
        skills_required=["Python", "FastAPI"],
        description_text="Build high-throughput Python and FastAPI backend microservices.",
        content_hash="hash_w4_lever_01",
        is_active=True,
    )


@pytest.fixture
def external_job() -> JobListing:
    return JobListing(
        id="job_ext_01",
        source_name="company_site",
        source_url="https://careers.acme-robotics.com/apply/123",
        destination_url="https://careers.acme-robotics.com/apply/123",
        title="Staff Platform Engineer",
        organization="Acme Robotics",
        location="Remote",
        work_mode="remote",
        seniority="staff",
        skills_required=["Python"],
        description_text="Own robotics cloud infrastructure.",
        content_hash="hash_w4_ext_01",
        is_active=True,
    )


@pytest.fixture
def approved_tailored_resume() -> dict:
    return {
        "title": "Tailored Resume - Senior Backend Engineer",
        "full_markdown_text": "# Maya Lin\nSenior Backend Engineer with 6 years Python/FastAPI.",
        "unsupported_claim_warnings": [],
    }


@pytest.fixture
def sample_cover_letter() -> dict:
    return {
        "full_text": "Dear CloudScale Hiring Team, I am excited to apply for Senior Backend Engineer.",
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


@pytest.mark.asyncio
async def test_demo_adapter_requires_explicit_confirmation_and_submits_cleanly(
    verified_candidate: CandidateProfile,
    supported_job: JobListing,
    approved_tailored_resume: dict,
    sample_cover_letter: dict,
):
    adapter = DemoApplicationAdapter()
    assert adapter.supports_url(supported_job.destination_url) is True
    assert adapter.never_bypass_captcha is True

    # Must block submission if user_confirmed is False
    unconfirmed = await adapter.submit(
        application_id="app_01",
        candidate=verified_candidate,
        job=supported_job,
        destination_url=supported_job.destination_url,
        idempotency_key="idem_key_01",
        user_confirmed=False,
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
    )
    assert unconfirmed.status == ApplicationStatus.FAILED
    assert "confirmation is required" in (unconfirmed.failure_reason or "").lower()

    # Must succeed deterministically when confirmed with valid fields & key
    confirmed = await adapter.submit(
        application_id="app_01",
        candidate=verified_candidate,
        job=supported_job,
        destination_url=supported_job.destination_url,
        idempotency_key="idem_key_01",
        user_confirmed=True,
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
        form_answers={"Notice period?": "2 weeks"},
    )
    assert confirmed.status == ApplicationStatus.SUBMITTED
    assert confirmed.destination == supported_job.destination_url
    assert confirmed.idempotency_key == "idem_key_01"
    assert confirmed.submitted_fields["full_name"] == "Maya Lin"
    assert "Resume_CloudScale_Data.md" in confirmed.submitted_artifacts


@pytest.mark.asyncio
async def test_captcha_login_and_antibot_trigger_safe_handoff_without_bypass(
    verified_candidate: CandidateProfile,
    supported_job: JobListing,
    approved_tailored_resume: dict,
):
    adapter = DemoApplicationAdapter()

    for flags in [
        {"captcha_detected": True},
        {"login_required": True},
        {"anti_bot_detected": True},
        {"unsupported_fields": True},
    ]:
        status_eval = adapter.evaluate_support_status(
            supported_job.destination_url, job=supported_job, runtime_flags=flags
        )
        assert status_eval == AdapterSupportStatus.HANDOFF_REQUIRED

        res = await adapter.submit(
            application_id="app_captcha",
            candidate=verified_candidate,
            job=supported_job,
            destination_url=supported_job.destination_url,
            idempotency_key="idem_captcha",
            user_confirmed=True,
            tailored_resume=approved_tailored_resume,
            runtime_flags=flags,
        )
        assert res.status == ApplicationStatus.HANDOFF_REQUIRED
        assert res.handoff_url == supported_job.destination_url
        assert "manual handoff" in (res.handoff_instructions or "").lower()


@pytest.mark.asyncio
async def test_registry_falls_back_to_external_handoff_adapter(
    verified_candidate: CandidateProfile,
    supported_job: JobListing,
    external_job: JobListing,
    approved_tailored_resume: dict,
    sample_cover_letter: dict,
):
    registry = ApplicationAdapterRegistry()

    lever_adapter = registry.select_adapter(supported_job.destination_url)
    assert isinstance(lever_adapter, DemoApplicationAdapter)

    ext_adapter = registry.select_adapter(external_job.destination_url)
    assert isinstance(ext_adapter, ExternalHandoffAdapter)

    handoff_res = await ext_adapter.submit(
        application_id="app_ext_01",
        candidate=verified_candidate,
        job=external_job,
        destination_url=external_job.destination_url,
        idempotency_key="idem_ext_01",
        user_confirmed=True,
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
    )
    assert handoff_res.status == ApplicationStatus.HANDOFF_REQUIRED
    assert handoff_res.handoff_url == external_job.destination_url
    assert "Acme Robotics" in (handoff_res.handoff_instructions or "")
    assert "Resume_Acme_Robotics.md" in handoff_res.submitted_artifacts


@pytest.mark.asyncio
async def test_readiness_service_blocks_missing_fields_duplicates_and_excluded_orgs(
    verified_candidate: CandidateProfile,
    supported_job: JobListing,
    approved_tailored_resume: dict,
):
    svc = ApplicationReadinessService()

    # 1. Clean candidate & approved package -> ready
    ready = await svc.check_readiness(
        candidate=verified_candidate,
        job=supported_job,
        tailored_resume=approved_tailored_resume,
        form_answers={"Years of Python?": "6 years"},
        is_package_approved=True,
    )
    assert ready.is_ready_for_submission is True
    assert ready.blockers == []

    # 2. Missing email & work authorization + unapproved package + unresolved answer -> blocked
    incomplete_cand = verified_candidate.model_copy(
        update={"email": None, "work_authorization": None}
    )
    blocked = await svc.check_readiness(
        candidate=incomplete_cand,
        job=supported_job,
        tailored_resume=approved_tailored_resume,
        form_answers={"Salary expectation?": "[USER INPUT REQUIRED]"},
        is_package_approved=False,
    )
    assert blocked.is_ready_for_submission is False
    blocker_rules = {b.field_or_rule for b in blocked.blockers}
    assert "candidate.email" in blocker_rules
    assert "candidate.work_authorization" in blocker_rules
    assert "package_approval" in blocker_rules
    assert any(r.startswith("form_answer:") for r in blocker_rules)

    # 3. Duplicate submission & excluded org -> blocked
    dup_and_excl = await svc.check_readiness(
        candidate=verified_candidate,
        job=supported_job,
        tailored_resume=approved_tailored_resume,
        is_package_approved=True,
        excluded_organizations=["CloudScale Data"],
        existing_submitted_job_ids=[supported_job.id],
    )
    assert dup_and_excl.is_ready_for_submission is False
    rules = {b.field_or_rule for b in dup_and_excl.blockers}
    assert "duplicate_application" in rules
    assert "user_preference.excluded_organization" in rules


@pytest.mark.asyncio
async def test_readiness_build_preview_and_deterministic_idempotency(
    verified_candidate: CandidateProfile,
    supported_job: JobListing,
    approved_tailored_resume: dict,
    sample_cover_letter: dict,
):
    svc = ApplicationReadinessService()
    preview_1 = await svc.build_preview(
        candidate=verified_candidate,
        job=supported_job,
        package_id="pkg_100",
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
        form_answers={"Work auth": "US Citizen"},
        is_package_approved=True,
    )
    preview_2 = await svc.build_preview(
        candidate=verified_candidate,
        job=supported_job,
        package_id="pkg_100",
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
        form_answers={"Work auth": "US Citizen"},
        is_package_approved=True,
    )

    expected_key = compute_application_idempotency_key(
        verified_candidate.user_id,
        supported_job.id or "",
        "pkg_100",
        "jobs.lever.co",
    )
    assert preview_1.idempotency_key == expected_key
    assert preview_1.idempotency_key == preview_2.idempotency_key
    assert preview_1.support_status == AdapterSupportStatus.SUPPORTED
    assert preview_1.is_supported_adapter is True
    assert preview_1.destination_domain == "jobs.lever.co"
    assert len(preview_1.attachments) == 2


@pytest.mark.asyncio
async def test_applications_rest_api_readiness_preview_and_user_isolation(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
    approved_tailored_resume: dict,
    sample_cover_letter: dict,
):
    # 1. GET /api/v1/applications/adapters
    adapters_resp = client_with_session.get("/api/v1/applications/adapters")
    assert adapters_resp.status_code == 200
    names = {a["adapter_name"] for a in adapters_resp.json()}
    assert "demo_assisted_adapter" in names
    assert "external_handoff_adapter" in names
    assert all(a["never_bypass_captcha"] is True for a in adapters_resp.json())

    # 2. Seed DB entities for user A and user B
    user_repo = UserRepository(async_test_session)
    user_a = await user_repo.create(email="user_a_w4@example.com", full_name="Alice A")
    user_b = await user_repo.create(email="user_b_w4@example.com", full_name="Bob B")

    for u in (user_a, user_b):
        async_test_session.add(
            CandidateProfileModel(
                user_id=u.id,
                full_name=u.full_name,
                email=u.email,
                work_authorization="US Citizen",
                is_profile_confirmed=True,
                structured_data={"skills": [], "experience": [], "education": []},
            )
        )

    job_row = JobListingModel(
        id="job_db_w4_01",
        source_name="greenhouse",
        source_url="https://boards.greenhouse.io/orbital/jobs/42",
        destination_url="https://boards.greenhouse.io/orbital/jobs/42",
        title="Backend Systems Engineer",
        organization="Orbital Labs",
        location="Remote",
        work_mode="remote",
        seniority="senior",
        skills_required=["Python"],
        skills_preferred=[],
        description_text="Python systems engineering role.",
        content_hash="hash_db_w4_01",
        is_active=True,
    )
    async_test_session.add(job_row)

    pkg_repo = ApplicationPackageRepository(async_test_session)
    pkg_a = await pkg_repo.save_package(
        user_id=user_a.id,
        job_id=job_row.id,
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
        form_answers={"Why Orbital?": "Distributed systems alignment"},
    )
    await pkg_repo.update_approval(user_id=user_a.id, package_id=pkg_a.id, is_user_approved=True)

    pkg_b = await pkg_repo.save_package(
        user_id=user_b.id,
        job_id=job_row.id,
        tailored_resume=approved_tailored_resume,
        cover_letter=sample_cover_letter,
        form_answers={"Why Orbital?": "Scale experience"},
    )
    await pkg_repo.update_approval(user_id=user_b.id, package_id=pkg_b.id, is_user_approved=True)

    # Record an existing submitted application ONLY for user A
    async_test_session.add(
        ApplicationModel(
            user_id=user_a.id,
            job_id=job_row.id,
            package_id=pkg_a.id,
            status="submitted",
            destination_domain="boards.greenhouse.io",
            destination_url=job_row.destination_url,
            idempotency_key="existing_user_a_key",
        )
    )
    # Exclude Orbital Labs for user B
    async_test_session.add(
        PreferenceModel(
            user_id=user_b.id,
            excluded_organizations=["Orbital Labs"],
        )
    )
    await async_test_session.commit()

    # User A should see duplicate_application blocker
    resp_a = client_with_session.post(
        "/api/v1/applications/readiness-check",
        json={"user_id": user_a.id, "job_id": job_row.id, "package_id": pkg_a.id},
    )
    assert resp_a.status_code == 200, resp_a.text
    data_a = resp_a.json()
    assert data_a["is_ready_for_submission"] is False
    assert any(b["field_or_rule"] == "duplicate_application" for b in data_a["blockers"])

    # User B must NOT see User A's duplicate blocker, but DOES see their own excluded_organization blocker
    resp_b = client_with_session.post(
        "/api/v1/applications/preview",
        json={"user_id": user_b.id, "job_id": job_row.id, "package_id": pkg_b.id},
    )
    assert resp_b.status_code == 200, resp_b.text
    data_b = resp_b.json()
    b_rules = {b["field_or_rule"] for b in data_b["blockers"]}
    assert "duplicate_application" not in b_rules
    assert "user_preference.excluded_organization" in b_rules
    assert data_b["support_status"] == "blocked"

    # Cross-tenant package lookup must fail with 404
    cross_resp = client_with_session.post(
        "/api/v1/applications/preview",
        json={"user_id": user_b.id, "job_id": job_row.id, "package_id": pkg_a.id},
    )
    assert cross_resp.status_code == 404
