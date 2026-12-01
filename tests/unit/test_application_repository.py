import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.contracts.application import ApplicationResult, ApplicationStatus
from packages.contracts.base import EvidenceReference
from packages.contracts.job import JobListing
from packages.contracts.profile import (
    CandidateProfile,
    SkillItem,
    VerificationState,
    WorkExperience,
)
from packages.db.base import Base
from packages.db.repositories import (
    ApplicationPackageRepository,
    ApplicationRepository,
    DuplicateApplicationError,
    InvalidLifecycleTransitionError,
    JobRepository,
    UserRepository,
)
from services.api.services.application_adapters import (
    ApplicationAdapterRegistry,
    DemoApplicationAdapter,
)
from services.api.services.readiness_service import ApplicationReadinessService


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


@pytest.mark.asyncio
async def test_application_full_lifecycle_and_event_timeline(async_test_session: AsyncSession):
    """
    Verify draft -> ready_for_review -> user_confirmed -> submitted transitions
    with timestamps and append-only ApplicationEventModel timeline.
    """
    user_repo = UserRepository(async_test_session)
    job_repo = JobRepository(async_test_session)
    pkg_repo = ApplicationPackageRepository(async_test_session)
    app_repo = ApplicationRepository(async_test_session)

    user = await user_repo.create(email="lifecycle@example.com", full_name="Lifecycle User")
    job = await job_repo.upsert_job(
        title="Senior Backend Engineer",
        organization="CloudScale",
        location="Remote",
        source_name="lever",
        source_url="https://jobs.lever.co/cloudscale/backend",
        destination_url="https://jobs.lever.co/cloudscale/backend",
        content_hash="hash_lifecycle_01",
        description_text="Build FastAPI systems.",
    )
    pkg = await pkg_repo.save_package(
        user_id=user.id,
        job_id=job.id,
        tailored_resume={"full_markdown_text": "# Resume\nPython + FastAPI"},
        cover_letter={"full_text": "Dear Hiring Team..."},
        form_answers={"Work auth?": "US Citizen"},
    )

    app_row, created = await app_repo.create_or_get_application(
        user_id=user.id,
        job_id=job.id,
        package_id=pkg.id,
        destination_domain="jobs.lever.co",
        destination_url=job.destination_url,
        idempotency_key="idem_lifecycle_01",
    )
    assert created is True
    assert app_row.status == ApplicationStatus.DRAFT.value

    # 1. Mark ready_for_review
    ready_row = await app_repo.mark_ready_for_review(
        user_id=user.id,
        application_id=app_row.id,
        preview_payload={"fields": {"full_name": "Lifecycle User"}},
    )
    assert ready_row is not None
    assert ready_row.status == ApplicationStatus.READY_FOR_REVIEW.value

    # 2. Explicit per-job confirmation
    confirmed_row = await app_repo.confirm_application(
        user_id=user.id,
        application_id=app_row.id,
        expected_destination_domain="jobs.lever.co",
        confirmation_note="Confirmed exact job & destination",
    )
    assert confirmed_row is not None
    assert confirmed_row.status == ApplicationStatus.USER_CONFIRMED.value
    assert confirmed_row.user_confirmed_at is not None

    # 3. Record adapter submission result
    adapter_result = ApplicationResult(
        application_id=app_row.id,
        status=ApplicationStatus.SUBMITTED,
        destination=job.destination_url,
        idempotency_key="idem_lifecycle_01",
        submitted_fields={"full_name": "Lifecycle User"},
        submitted_artifacts=["Resume_CloudScale.md"],
    )
    submitted_row = await app_repo.record_submission_result(
        user_id=user.id,
        application_id=app_row.id,
        result=adapter_result,
    )
    assert submitted_row is not None
    assert submitted_row.status == ApplicationStatus.SUBMITTED.value
    assert submitted_row.submitted_at is not None
    assert submitted_row.submitted_payload["artifacts"] == ["Resume_CloudScale.md"]

    # 4. Verify chronological audit timeline
    events = await app_repo.get_events(user_id=user.id, application_id=app_row.id)
    assert [e.event_type for e in events] == [
        "application_created",
        "readiness_verified",
        "user_confirmed",
        "submission_submitted",
    ]
    assert [e.to_status for e in events] == [
        "draft",
        "ready_for_review",
        "user_confirmed",
        "submitted",
    ]


@pytest.mark.asyncio
async def test_idempotency_key_prevents_duplicate_applications(async_test_session: AsyncSession):
    """
    Duplicate clicks with the same idempotency_key must return the existing row
    without duplicating DB rows or audit events; different key for an active job raises
    DuplicateApplicationError.
    """
    user_repo = UserRepository(async_test_session)
    job_repo = JobRepository(async_test_session)
    app_repo = ApplicationRepository(async_test_session)

    user = await user_repo.create(email="idem@example.com", full_name="Idem User")
    job = await job_repo.upsert_job(
        title="Platform Engineer",
        organization="Orbital",
        location="Remote",
        source_name="greenhouse",
        source_url="https://boards.greenhouse.io/orbital/jobs/7",
        destination_url="https://boards.greenhouse.io/orbital/jobs/7",
        content_hash="hash_idem_01",
        description_text="Platform role.",
    )

    first, created_1 = await app_repo.create_or_get_application(
        user_id=user.id,
        job_id=job.id,
        destination_domain="boards.greenhouse.io",
        destination_url=job.destination_url,
        idempotency_key="idem_key_unique_123",
        initial_status=ApplicationStatus.READY_FOR_REVIEW,
    )
    second, created_2 = await app_repo.create_or_get_application(
        user_id=user.id,
        job_id=job.id,
        destination_domain="boards.greenhouse.io",
        destination_url=job.destination_url,
        idempotency_key="idem_key_unique_123",
        initial_status=ApplicationStatus.READY_FOR_REVIEW,
    )
    assert created_1 is True
    assert created_2 is False
    assert first.id == second.id

    all_apps = await app_repo.list_for_user(user_id=user.id)
    assert len(all_apps) == 1

    # Confirm and mark submitted
    await app_repo.confirm_application(
        user_id=user.id,
        application_id=first.id,
        expected_destination_domain="boards.greenhouse.io",
    )
    assert job.id in await app_repo.get_submitted_or_confirmed_job_ids(user.id)

    # New idempotency key for the same active job must raise DuplicateApplicationError
    with pytest.raises(DuplicateApplicationError):
        await app_repo.create_or_get_application(
            user_id=user.id,
            job_id=job.id,
            destination_domain="boards.greenhouse.io",
            destination_url=job.destination_url,
            idempotency_key="idem_key_different_456",
        )


@pytest.mark.asyncio
async def test_lifecycle_guards_forbid_unconfirmed_submit_and_unsafe_retry(
    async_test_session: AsyncSession,
):
    """
    Enforce mandatory confirmation gate, destination match, safe-only retries,
    and terminal withdrawn locks.
    """
    user_repo = UserRepository(async_test_session)
    job_repo = JobRepository(async_test_session)
    app_repo = ApplicationRepository(async_test_session)

    user = await user_repo.create(email="guard@example.com", full_name="Guard User")
    job = await job_repo.upsert_job(
        title="SRE",
        organization="Reliable Systems",
        location="NYC",
        source_name="lever",
        source_url="https://jobs.lever.co/reliable/sre",
        destination_url="https://jobs.lever.co/reliable/sre",
        content_hash="hash_guard_01",
        description_text="Site reliability.",
    )

    # Initial status cannot skip directly to submitted
    with pytest.raises(InvalidLifecycleTransitionError):
        await app_repo.create_or_get_application(
            user_id=user.id,
            job_id=job.id,
            destination_domain="jobs.lever.co",
            destination_url=job.destination_url,
            idempotency_key="idem_bad_init",
            initial_status=ApplicationStatus.SUBMITTED,
        )

    app_row, _ = await app_repo.create_or_get_application(
        user_id=user.id,
        job_id=job.id,
        destination_domain="jobs.lever.co",
        destination_url=job.destination_url,
        idempotency_key="idem_guard_01",
        initial_status=ApplicationStatus.READY_FOR_REVIEW,
    )

    # Cannot submit before user_confirmed
    with pytest.raises(InvalidLifecycleTransitionError):
        await app_repo.record_submission_result(
            user_id=user.id,
            application_id=app_row.id,
            result=ApplicationResult(
                application_id=app_row.id,
                status=ApplicationStatus.SUBMITTED,
                destination=job.destination_url,
                idempotency_key="idem_guard_01",
            ),
        )

    # Mismatched destination domain on confirm must fail
    with pytest.raises(ValueError, match="destination mismatch"):
        await app_repo.confirm_application(
            user_id=user.id,
            application_id=app_row.id,
            expected_destination_domain="evil-phish.example.com",
        )

    # Confirm, fail, then safe retry -> ready_for_review -> re-confirm -> submit
    await app_repo.confirm_application(
        user_id=user.id,
        application_id=app_row.id,
        expected_destination_domain="jobs.lever.co",
    )
    await app_repo.record_submission_result(
        user_id=user.id,
        application_id=app_row.id,
        result=ApplicationResult(
            application_id=app_row.id,
            status=ApplicationStatus.FAILED,
            destination=job.destination_url,
            idempotency_key="idem_guard_01",
            failure_reason="Transient readiness check mismatch",
        ),
    )

    retried = await app_repo.reset_for_safe_retry(
        user_id=user.id,
        application_id=app_row.id,
        reason="Re-running readiness check after updating answer",
    )
    assert retried is not None
    assert retried.status == ApplicationStatus.READY_FOR_REVIEW.value

    await app_repo.confirm_application(
        user_id=user.id,
        application_id=app_row.id,
        expected_destination_domain="jobs.lever.co",
    )
    await app_repo.record_submission_result(
        user_id=user.id,
        application_id=app_row.id,
        result=ApplicationResult(
            application_id=app_row.id,
            status=ApplicationStatus.SUBMITTED,
            destination=job.destination_url,
            idempotency_key="idem_guard_01",
        ),
    )

    # Cannot blindly retry an already submitted application
    with pytest.raises(InvalidLifecycleTransitionError):
        await app_repo.reset_for_safe_retry(user_id=user.id, application_id=app_row.id)

    # Withdraw is terminal
    withdrawn = await app_repo.withdraw_application(user_id=user.id, application_id=app_row.id)
    assert withdrawn is not None
    assert withdrawn.status == ApplicationStatus.WITHDRAWN.value
    with pytest.raises(InvalidLifecycleTransitionError):
        await app_repo.mark_ready_for_review(user_id=user.id, application_id=app_row.id)


@pytest.mark.asyncio
async def test_integration_readiness_adapter_and_repository_handoff_path(
    async_test_session: AsyncSession,
):
    """
    End-to-end integration of ApplicationReadinessService + DemoApplicationAdapter +
    ApplicationRepository when CAPTCHA is detected (safe handoff persisted).
    """
    user_repo = UserRepository(async_test_session)
    job_repo = JobRepository(async_test_session)
    app_repo = ApplicationRepository(async_test_session)

    user = await user_repo.create(email="integ@example.com", full_name="Sam Integ")
    job_row = await job_repo.upsert_job(
        title="ML Infrastructure Engineer",
        organization="DeepCompute",
        location="Remote",
        source_name="lever",
        source_url="https://jobs.lever.co/deepcompute/ml-infra",
        destination_url="https://jobs.lever.co/deepcompute/ml-infra",
        content_hash="hash_integ_w4_p2",
        description_text="ML infra role.",
    )

    candidate = CandidateProfile(
        user_id=user.id,
        full_name="Sam Integ",
        email="integ@example.com",
        work_authorization="US Citizen",
        is_profile_confirmed=True,
        skills=[SkillItem(name="Python", verification_state=VerificationState.VERIFIED_FACT)],
        experience=[
            WorkExperience(
                company="ScaleNet",
                title="ML Engineer",
                start_date="2022-01",
                is_current=True,
                evidence=EvidenceReference(
                    source_type="resume_text",
                    source_identifier="p1",
                    raw_snippet="ML Engineer at ScaleNet",
                ),
            )
        ],
    )
    job_contract = JobListing(
        id=job_row.id,
        source_name="lever",
        source_url=job_row.source_url,
        destination_url=job_row.destination_url,
        title=job_row.title,
        organization=job_row.organization,
        location=job_row.location,
        description_text=job_row.description_text,
        content_hash=job_row.content_hash,
    )
    resume = {"full_markdown_text": "# Sam Integ\nML Infra Engineer"}

    readiness_svc = ApplicationReadinessService()
    preview = await readiness_svc.build_preview(
        candidate=candidate,
        job=job_contract,
        tailored_resume=resume,
        is_package_approved=True,
        runtime_flags={"captcha_detected": True},
    )
    assert preview.readiness.is_ready_for_submission is True

    app_row, _ = await app_repo.create_or_get_application(
        user_id=user.id,
        job_id=job_row.id,
        destination_domain=preview.destination_domain,
        destination_url=preview.destination_url,
        idempotency_key=preview.idempotency_key,
        initial_status=ApplicationStatus.READY_FOR_REVIEW,
    )
    await app_repo.confirm_application(
        user_id=user.id,
        application_id=app_row.id,
        expected_destination_domain=preview.destination_domain,
    )

    adapter = ApplicationAdapterRegistry().select_adapter(preview.destination_url)
    assert isinstance(adapter, DemoApplicationAdapter)
    result = await adapter.submit(
        application_id=app_row.id,
        candidate=candidate,
        job=job_contract,
        destination_url=preview.destination_url,
        idempotency_key=preview.idempotency_key,
        user_confirmed=True,
        tailored_resume=resume,
        runtime_flags={"captcha_detected": True},
    )
    updated = await app_repo.record_submission_result(
        user_id=user.id,
        application_id=app_row.id,
        result=result,
    )
    assert updated is not None
    assert updated.status == ApplicationStatus.HANDOFF_REQUIRED.value
    assert updated.handoff_url == job_row.destination_url
    assert "manual handoff" in (updated.handoff_instructions or "").lower()
