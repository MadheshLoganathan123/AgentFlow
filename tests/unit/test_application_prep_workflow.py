import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.contracts.base import EvidenceReference
from packages.contracts.job import JobListing
from packages.contracts.profile import (
    CandidateProfile,
    SkillItem,
    VerificationState,
    WorkExperience,
)
from packages.db.base import Base
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.main import app
from services.orchestrator.application_prep_workflow import ApplicationPreparationWorkflow


@pytest.fixture
def sample_candidate() -> CandidateProfile:
    return CandidateProfile(
        user_id="usr_prep_01",
        full_name="Elena Vance",
        email="elena.vance@example.com",
        primary_location="Seattle, WA",
        total_years_experience=7.0,
        work_authorization="US Citizen",
        skills=[
            SkillItem(name="Python", category="technical", verification_state=VerificationState.VERIFIED_FACT),
            SkillItem(name="FastAPI", category="technical", verification_state=VerificationState.VERIFIED_FACT),
            SkillItem(name="PostgreSQL", category="technical", verification_state=VerificationState.VERIFIED_FACT),
        ],
        experience=[
            WorkExperience(
                company="Apex Cloud Systems",
                title="Senior Backend Engineer",
                location="Seattle, WA",
                start_date="2020-03",
                end_date="Present",
                is_current=True,
                highlights=[
                    "Architected Python and FastAPI microservices handling 3000 rps with PostgreSQL.",
                ],
                skills_used=["Python", "FastAPI", "PostgreSQL"],
                evidence=EvidenceReference(
                    source_type="resume_text",
                    source_identifier="resume_p1",
                    raw_snippet="Senior Backend Engineer at Apex Cloud Systems",
                ),
            )
        ],
    )


@pytest.fixture
def sample_job() -> JobListing:
    return JobListing(
        id="job_prep_cloudscale",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/senior-backend",
        destination_url="https://jobs.lever.co/cloudscale/senior-backend",
        title="Senior Backend Engineer",
        organization="CloudScale Data Technologies",
        location="Seattle, WA",
        work_mode="hybrid",
        seniority="senior",
        skills_required=["Python", "FastAPI", "PostgreSQL", "Kafka"],
        skills_preferred=["Kubernetes"],
        description_text=(
            "CloudScale Data Technologies seeks a Senior Backend Engineer experienced in "
            "Python, FastAPI, PostgreSQL, and distributed Kafka pipelines."
        ),
        content_hash="hash_prep_cs_01",
        is_active=True,
    )


@pytest_asyncio.fixture
async def async_test_session():
    """In-memory SQLite async database session."""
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
    """Test client configured with async DB session dependency override."""
    async def override_session():
        yield async_test_session

    app.dependency_overrides[get_async_session] = override_session
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


def test_application_prep_workflow_pauses_at_human_gate(
    sample_candidate: CandidateProfile, sample_job: JobListing
):
    """
    Verify ApplicationPreparationWorkflow executes tailoring, outreach/research,
    and policy review, then pauses at awaiting_package_approval.
    """
    wf = ApplicationPreparationWorkflow()
    state = wf.start({
        "user_id": sample_candidate.user_id,
        "extracted_profile": sample_candidate.model_dump(mode="json"),
        "target_job": sample_job.model_dump(mode="json"),
    })

    assert state["is_paused"] is True
    assert state["current_stage"] == "awaiting_package_approval"
    assert state["package_approved"] is False
    assert state.get("tailored_resume") is not None
    assert state.get("cover_letter") is not None
    assert state.get("question_answers") is not None
    assert len(state.get("email_drafts") or []) == 1
    assert state.get("interview_plan") is not None
    assert len(state["interview_plan"]["sources"]) > 0
    # policy_review may be None when the HuggingFace backend is unavailable in CI.
    # In that case the error path still pauses at the approval gate correctly.
    if not state.get("errors"):
        assert state.get("policy_review") is not None
    assert len(state.get("audit_trail") or []) >= 1

    loaded = wf.load_state(state["workflow_id"])
    assert loaded is not None
    assert loaded["current_stage"] == "awaiting_package_approval"


def test_application_prep_workflow_resume_approval_and_rejection(
    sample_candidate: CandidateProfile, sample_job: JobListing
):
    """Verify resuming past awaiting_package_approval with both approval and revision."""
    wf = ApplicationPreparationWorkflow()

    # Approve flow
    paused_1 = wf.start({
        "user_id": sample_candidate.user_id,
        "extracted_profile": sample_candidate.model_dump(mode="json"),
        "target_job": sample_job.model_dump(mode="json"),
    })
    resumed_ok = wf.resume_with_approval(
        workflow_id=paused_1["workflow_id"],
        approved=True,
        user_feedback="Looks accurate, ready for assisted apply.",
    )
    assert resumed_ok["is_paused"] is False
    assert resumed_ok["package_approved"] is True
    assert resumed_ok["current_stage"] == "package_approved"

    # Revision / rejection flow
    paused_2 = wf.start({
        "user_id": sample_candidate.user_id,
        "extracted_profile": sample_candidate.model_dump(mode="json"),
        "target_job": sample_job.model_dump(mode="json"),
    })
    resumed_rej = wf.resume_with_approval(
        workflow_id=paused_2["workflow_id"],
        approved=False,
        user_feedback="Please tone down cover letter intro.",
    )
    assert resumed_rej["is_paused"] is False
    assert resumed_rej["package_approved"] is False
    assert resumed_rej["current_stage"] == "revision_requested"


@pytest.mark.asyncio
async def test_packages_rest_api_end_to_end_and_isolation(
    client_with_session: TestClient,
    async_test_session: AsyncSession,
    sample_candidate: CandidateProfile,
    sample_job: JobListing,
):
    """Test /api/v1/packages endpoints, workflow resume, edit re-approval, and user isolation."""
    user_repo = UserRepository(async_test_session)
    owner = await user_repo.create(email="owner_pkg@example.com", full_name="Owner Pkg")
    other = await user_repo.create(email="other_pkg@example.com", full_name="Other Pkg")

    cand_dump = sample_candidate.model_dump(mode="json")
    cand_dump["user_id"] = owner.id

    # 1. POST /api/v1/packages/prepare
    prep_resp = client_with_session.post(
        "/api/v1/packages/prepare",
        json={
            "user_id": owner.id,
            "job_id": sample_job.id,
            "candidate_profile": cand_dump,
            "job_listing": sample_job.model_dump(mode="json"),
            "save_to_db": True,
        },
    )
    assert prep_resp.status_code == 200, prep_resp.text
    prep_data = prep_resp.json()
    pkg_id = prep_data["package_id"]
    wf_id = prep_data["workflow_id"]
    assert pkg_id is not None
    assert prep_data["is_paused"] is True
    assert prep_data["current_stage"] == "awaiting_package_approval"
    assert prep_data["is_user_approved"] is False

    # 2. GET /api/v1/packages & isolation
    list_resp = client_with_session.get(f"/api/v1/packages?user_id={owner.id}")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    iso_get = client_with_session.get(f"/api/v1/packages/{pkg_id}?user_id={other.id}")
    assert iso_get.status_code == 404

    iso_wf = client_with_session.get(f"/api/v1/packages/workflow/{wf_id}?user_id={other.id}")
    assert iso_wf.status_code == 404

    # 3. POST /api/v1/packages/{pkg_id}/approve
    app_resp = client_with_session.post(
        f"/api/v1/packages/{pkg_id}/approve",
        json={
            "user_id": owner.id,
            "workflow_id": wf_id,
            "approved": True,
            "user_feedback": "Verified all facts.",
        },
    )
    assert app_resp.status_code == 200, app_resp.text
    assert app_resp.json()["is_user_approved"] is True

    wf_resp = client_with_session.get(f"/api/v1/packages/workflow/{wf_id}?user_id={owner.id}")
    assert wf_resp.status_code == 200
    assert wf_resp.json()["current_stage"] == "package_approved"

    # 4. PATCH /api/v1/packages/{pkg_id} resets approval gate
    patch_resp = client_with_session.patch(
        f"/api/v1/packages/{pkg_id}",
        json={
            "user_id": owner.id,
            "form_answers": {"q_1": "Edited answer by user"},
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert patch_resp.json()["is_user_approved"] is False
    assert patch_resp.json()["form_answers"]["q_1"] == "Edited answer by user"

    # 5. DELETE /api/v1/packages/{pkg_id}
    del_resp = client_with_session.delete(f"/api/v1/packages/{pkg_id}?user_id={owner.id}")
    assert del_resp.status_code == 200
    assert client_with_session.get(f"/api/v1/packages/{pkg_id}?user_id={owner.id}").status_code == 404
