import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.application import (
    AdapterDescriptor,
    ApplicationPreview,
    ApplicationReadiness,
    ApplicationResult,
    ApplicationStatus,
)
from packages.contracts.base import utc_now
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from packages.db.models import ApplicationEventModel, ApplicationModel, PreferenceModel
from packages.db.repositories.application_repo import (
    ApplicationRepository,
    DuplicateApplicationError,
    InvalidLifecycleTransitionError,
)
from packages.db.repositories.audit_repo import AuditEventRepository
from packages.db.repositories.checkpoint_repo import CheckpointRepository
from packages.db.repositories.job_repo import JobRepository
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.profile_repo import ProfileRepository
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.services.application_adapters import default_application_adapter_registry
from services.api.services.readiness_service import ApplicationReadinessService
from services.orchestrator.assisted_application_workflow import (
    AssistedApplicationWorkflow,
    persist_assisted_workflow_telemetry,
)

logger = logging.getLogger("agentflow.applications")

router = APIRouter(
    prefix="/api/v1/applications",
    tags=["Assisted Applications & Readiness"],
)

_readiness_service = ApplicationReadinessService()
_assisted_workflow = AssistedApplicationWorkflow()


class ReadinessCheckRequest(BaseModel):
    user_id: str
    job_id: Optional[str] = None
    package_id: Optional[str] = None
    candidate_profile: Optional[CandidateProfile] = None
    job_listing: Optional[JobListing] = None
    tailored_resume: Optional[Dict[str, Any]] = None
    cover_letter: Optional[Dict[str, Any]] = None
    form_answers: Optional[Dict[str, str]] = None
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    is_package_approved: Optional[bool] = None
    preferred_adapter: Optional[str] = None
    runtime_flags: Dict[str, Any] = Field(default_factory=dict)


class PrepareApplicationRequest(ReadinessCheckRequest):
    allow_duplicate_for_job: bool = False


class ApplicationRecordResponse(BaseModel):
    id: str
    user_id: str
    job_id: str
    package_id: Optional[str] = None
    status: str
    destination_domain: str
    destination_url: str
    idempotency_key: str
    user_confirmed_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    submitted_payload: Dict[str, Any] = Field(default_factory=dict)
    failure_reason: Optional[str] = None
    handoff_url: Optional[str] = None
    handoff_instructions: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class ApplicationEventResponse(BaseModel):
    id: str
    application_id: str
    event_type: str
    from_status: Optional[str] = None
    to_status: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None


class PrepareApplicationResponse(BaseModel):
    application: ApplicationRecordResponse
    created: bool
    preview: ApplicationPreview


class ConfirmApplicationRequest(BaseModel):
    user_id: str
    confirmed_job_id: str
    confirmed_destination_domain: str
    confirmation_note: Optional[str] = None
    submitted_payload: Optional[Dict[str, Any]] = None


class SubmitApplicationRequest(BaseModel):
    user_id: str
    idempotency_key: str
    preferred_adapter: Optional[str] = None
    candidate_profile: Optional[CandidateProfile] = None
    job_listing: Optional[JobListing] = None
    tailored_resume: Optional[Dict[str, Any]] = None
    cover_letter: Optional[Dict[str, Any]] = None
    form_answers: Optional[Dict[str, str]] = None
    runtime_flags: Dict[str, Any] = Field(default_factory=dict)


class ApplicationSubmissionResponse(BaseModel):
    application: ApplicationRecordResponse
    result: ApplicationResult
    duplicate_prevented: bool = False


class RetryApplicationRequest(BaseModel):
    user_id: str
    reason: Optional[str] = None
    candidate_profile: Optional[CandidateProfile] = None
    job_listing: Optional[JobListing] = None
    tailored_resume: Optional[Dict[str, Any]] = None
    cover_letter: Optional[Dict[str, Any]] = None
    form_answers: Optional[Dict[str, str]] = None
    is_package_approved: Optional[bool] = None
    preferred_adapter: Optional[str] = None
    runtime_flags: Dict[str, Any] = Field(default_factory=dict)


class RetryApplicationResponse(BaseModel):
    application: ApplicationRecordResponse
    preview: ApplicationPreview
    message: str


class WithdrawApplicationRequest(BaseModel):
    user_id: str
    reason: Optional[str] = None


class WorkflowConfirmRequest(BaseModel):
    user_id: str
    confirmed_job_id: str
    confirmed_destination_domain: str
    confirmed: bool = True
    confirmation_note: Optional[str] = None
    runtime_flags: Optional[Dict[str, Any]] = None


class AssistedWorkflowStateResponse(BaseModel):
    workflow_id: str
    user_id: str
    application_id: Optional[str] = None
    current_stage: str
    is_paused: bool
    pause_reason: Optional[str] = None
    idempotency_key: Optional[str] = None
    destination_domain: Optional[str] = None
    retry_count: int = 0
    application: Optional[ApplicationRecordResponse] = None
    preview: Optional[Dict[str, Any]] = None
    readiness: Optional[Dict[str, Any]] = None
    application_result: Optional[Dict[str, Any]] = None
    audit_trail: List[Dict[str, Any]] = Field(default_factory=list)
    agent_runs: List[Dict[str, Any]] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    duplicate_prevented: bool = False


def _application_to_response(model: ApplicationModel) -> ApplicationRecordResponse:
    return ApplicationRecordResponse(
        id=model.id,
        user_id=model.user_id,
        job_id=model.job_id,
        package_id=model.package_id,
        status=model.status,
        destination_domain=model.destination_domain,
        destination_url=model.destination_url,
        idempotency_key=model.idempotency_key,
        user_confirmed_at=model.user_confirmed_at,
        submitted_at=model.submitted_at,
        submitted_payload=dict(model.submitted_payload or {}),
        failure_reason=model.failure_reason,
        handoff_url=model.handoff_url,
        handoff_instructions=model.handoff_instructions,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _event_to_response(model: ApplicationEventModel) -> ApplicationEventResponse:
    return ApplicationEventResponse(
        id=model.id,
        application_id=model.application_id,
        event_type=model.event_type,
        from_status=model.from_status,
        to_status=model.to_status,
        details=dict(model.details or {}),
        created_at=model.created_at,
    )


def _preview_to_payload(preview: ApplicationPreview) -> Dict[str, Any]:
    return {
        "adapter_name": preview.adapter_name,
        "support_status": preview.support_status.value,
        "destination_domain": preview.destination_domain,
        "destination_url": preview.destination_url,
        "fields": {f.field_name: f.value for f in preview.fields if f.value is not None},
        "answers": dict(preview.answers),
        "artifacts": [a.filename for a in preview.attachments],
        "warnings": list(preview.warnings),
        "blockers": [b.model_dump(mode="json") for b in preview.blockers],
        "confirmation_prompt": preview.confirmation_prompt,
        "handoff_instructions": preview.handoff_instructions,
    }


async def _ensure_user_persisted(
    user_id: str, candidate: CandidateProfile, session: AsyncSession
) -> None:
    """
    Ensure `users.id` exists for inline/demo candidate profiles so Foreign Keys
    on `applications`, `workflow_checkpoints`, and `audit_events` are satisfied.
    """
    user_repo = UserRepository(session)
    existing = await user_repo.get_by_id(user_id)
    if existing:
        return
    fallback_email = candidate.email or f"{user_id}@demo.agentflow.local"
    by_email = await user_repo.get_by_email(fallback_email)
    if by_email:
        fallback_email = f"{user_id}_{len(fallback_email)}@demo.agentflow.local"
    await user_repo.create(
        email=fallback_email,
        full_name=candidate.full_name or "Candidate",
        user_id=user_id,
    )


async def _ensure_job_persisted(job: JobListing, session: AsyncSession) -> str:
    """
    Ensure the target job exists in `job_listings` so `ApplicationModel.job_id`
    foreign keys are satisfied even when an inline `job_listing` is passed.
    """
    job_repo = JobRepository(session)
    if job.id:
        existing_by_id = await job_repo.get_by_id(job.id)
        if existing_by_id:
            return existing_by_id.id

    work_mode_val = job.work_mode.value if hasattr(job.work_mode, "value") else str(job.work_mode)
    seniority_val = job.seniority.value if hasattr(job.seniority, "value") else str(job.seniority)
    persisted = await job_repo.upsert_job(
        title=job.title,
        organization=job.organization,
        location=job.location,
        source_name=job.source_name,
        source_url=job.source_url,
        destination_url=job.destination_url,
        content_hash=job.content_hash,
        description_text=job.description_text,
        work_mode=work_mode_val,
        seniority=seniority_val,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        skills_required=list(job.skills_required or []),
        skills_preferred=list(job.skills_preferred or []),
        application_method=job.application_method,
        job_id=job.id,
    )
    return persisted.id


async def _resolve_candidate_and_job(
    request: ReadinessCheckRequest,
    session: AsyncSession,
    exclude_duplicate_check: bool = False,
) -> Tuple[CandidateProfile, JobListing, Dict[str, Any]]:
    """
    Resolve candidate profile, target job listing, package materials, excluded orgs,
    and existing submitted job IDs strictly scoped to `request.user_id`.
    """
    candidate = request.candidate_profile
    if candidate is None:
        profile_repo = ProfileRepository(session)
        profile_model = await profile_repo.get_latest_profile_for_user(request.user_id)
        if not profile_model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Candidate profile not found. Provide candidate_profile or complete onboarding first.",
            )
        structured = dict(profile_model.structured_data or {})
        candidate = CandidateProfile(
            user_id=request.user_id,
            full_name=profile_model.full_name or "",
            email=profile_model.email,
            phone=profile_model.phone,
            primary_location=profile_model.primary_location,
            total_years_experience=profile_model.total_years_experience,
            work_authorization=profile_model.work_authorization,
            is_profile_confirmed=bool(profile_model.is_profile_confirmed),
            skills=structured.get("skills", []),
            experience=structured.get("experience", []),
            education=structured.get("education", []),
        )

    job = request.job_listing
    if job is None and request.job_id:
        job_repo = JobRepository(session)
        job_model = await job_repo.get_by_id(request.job_id)
        if not job_model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Job '{request.job_id}' not found.",
            )
        job = JobListing(
            id=job_model.id,
            source_name=job_model.source_name or "db",
            source_url=job_model.source_url,
            destination_url=job_model.destination_url,
            title=job_model.title,
            organization=job_model.organization,
            location=job_model.location,
            work_mode=job_model.work_mode,
            seniority=job_model.seniority,
            skills_required=list(job_model.skills_required or []),
            skills_preferred=list(job_model.skills_preferred or []),
            description_text=job_model.description_text,
            content_hash=job_model.content_hash,
            is_active=bool(job_model.is_active),
        )

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either job_listing or a valid job_id must be provided.",
        )

    tailored_resume = request.tailored_resume
    cover_letter = request.cover_letter
    form_answers = request.form_answers
    warnings = list(request.unsupported_claim_warnings)
    is_package_approved = request.is_package_approved
    package_id = request.package_id

    if package_id or (tailored_resume is None and job.id):
        pkg_repo = ApplicationPackageRepository(session)
        pkg_model = (
            await pkg_repo.get_package(user_id=request.user_id, package_id=package_id)
            if package_id
            else await pkg_repo.get_package_by_job(user_id=request.user_id, job_id=job.id or "")
        )
        if package_id and not pkg_model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Application package '{package_id}' not found.",
            )
        if pkg_model:
            package_id = pkg_model.id
            tailored_resume = tailored_resume or dict(pkg_model.tailored_resume or {})
            cover_letter = cover_letter if cover_letter is not None else (
                dict(pkg_model.cover_letter) if pkg_model.cover_letter else None
            )
            form_answers = form_answers if form_answers is not None else dict(pkg_model.form_answers or {})
            for w in list(pkg_model.unsupported_claim_warnings or []):
                if w not in warnings:
                    warnings.append(w)
            if is_package_approved is None:
                is_package_approved = bool(pkg_model.is_user_approved)

    if is_package_approved is None:
        is_package_approved = tailored_resume is not None

    # Fetch excluded organizations strictly scoped to user_id
    pref_stmt = select(PreferenceModel.excluded_organizations).where(
        PreferenceModel.user_id == request.user_id
    )
    pref_res = await session.execute(pref_stmt)
    excluded_orgs: List[str] = []
    for row in pref_res.scalars().all():
        if isinstance(row, list):
            excluded_orgs.extend(str(item) for item in row)

    existing_submitted_job_ids: List[str] = []
    if not exclude_duplicate_check:
        app_repo = ApplicationRepository(session)
        existing_submitted_job_ids = await app_repo.get_submitted_or_confirmed_job_ids(
            request.user_id
        )

    context = {
        "package_id": package_id,
        "tailored_resume": tailored_resume,
        "cover_letter": cover_letter,
        "form_answers": form_answers,
        "warnings": warnings,
        "is_package_approved": is_package_approved,
        "excluded_organizations": excluded_orgs,
        "existing_submitted_job_ids": existing_submitted_job_ids,
    }
    return candidate, job, context


# ---------------------------------------------------------------------------
# Phase 1 + Phase 3 Static Routes (must precede /{application_id} wildcards)
# ---------------------------------------------------------------------------


@router.get(
    "/adapters",
    response_model=List[AdapterDescriptor],
    summary="List registered application submission and external-handoff adapters",
)
async def list_application_adapters() -> List[AdapterDescriptor]:
    """Return descriptors and safety guarantees for all configured application adapters."""
    return default_application_adapter_registry.list_descriptors()


@router.post(
    "/readiness-check",
    response_model=ApplicationReadiness,
    status_code=status.HTTP_200_OK,
    summary="Run ApplicationReadinessAgent checks against a job and package",
)
async def check_application_readiness(
    request: ReadinessCheckRequest,
    session: AsyncSession = Depends(get_async_session),
) -> ApplicationReadiness:
    """
    Validate required fields, attachments, answers, duplicates, preferences,
    and destination safety before allowing confirmation or submission.
    """
    candidate, job, ctx = await _resolve_candidate_and_job(request, session)
    return await _readiness_service.check_readiness(
        candidate=candidate,
        job=job,
        tailored_resume=ctx["tailored_resume"],
        cover_letter=ctx["cover_letter"],
        form_answers=ctx["form_answers"],
        unsupported_claim_warnings=ctx["warnings"],
        is_package_approved=ctx["is_package_approved"],
        excluded_organizations=ctx["excluded_organizations"],
        existing_submitted_job_ids=ctx["existing_submitted_job_ids"],
        runtime_flags=request.runtime_flags,
    )


@router.post(
    "/preview",
    response_model=ApplicationPreview,
    status_code=status.HTTP_200_OK,
    summary="Assemble pre-submission preview payload with adapter selection and readiness",
)
async def preview_application_payload(
    request: ReadinessCheckRequest,
    session: AsyncSession = Depends(get_async_session),
) -> ApplicationPreview:
    """
    Produce the exact pre-submission preview screen payload showing destination domain,
    selected adapter (or handoff fallback), mapped fields, answers, attachments,
    warnings, blockers, and deterministic idempotency key.
    """
    candidate, job, ctx = await _resolve_candidate_and_job(request, session)
    return await _readiness_service.build_preview(
        candidate=candidate,
        job=job,
        package_id=ctx["package_id"],
        tailored_resume=ctx["tailored_resume"],
        cover_letter=ctx["cover_letter"],
        form_answers=ctx["form_answers"],
        unsupported_claim_warnings=ctx["warnings"],
        is_package_approved=ctx["is_package_approved"],
        excluded_organizations=ctx["excluded_organizations"],
        existing_submitted_job_ids=ctx["existing_submitted_job_ids"],
        preferred_adapter=request.preferred_adapter,
        runtime_flags=request.runtime_flags,
    )


@router.post(
    "/prepare",
    response_model=PrepareApplicationResponse,
    status_code=status.HTTP_200_OK,
    summary="Create or idempotently retrieve a prepared application record with preview",
)
async def prepare_application(
    request: PrepareApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> PrepareApplicationResponse:
    """
    Run readiness checks + preview generation and idempotently persist the application
    in `ready_for_review` (when zero blockers exist) or `draft` (when blockers exist).
    """
    candidate, job, ctx = await _resolve_candidate_and_job(request, session)
    if request.candidate_profile is not None:
        await _ensure_user_persisted(request.user_id, candidate, session)
    persisted_job_id = await _ensure_job_persisted(job, session)
    if job.id != persisted_job_id:
        job = job.model_copy(update={"id": persisted_job_id})

    existing_submitted_job_ids = (
        [] if request.allow_duplicate_for_job else ctx["existing_submitted_job_ids"]
    )
    preview = await _readiness_service.build_preview(
        candidate=candidate,
        job=job,
        package_id=ctx["package_id"],
        tailored_resume=ctx["tailored_resume"],
        cover_letter=ctx["cover_letter"],
        form_answers=ctx["form_answers"],
        unsupported_claim_warnings=ctx["warnings"],
        is_package_approved=ctx["is_package_approved"],
        excluded_organizations=ctx["excluded_organizations"],
        existing_submitted_job_ids=existing_submitted_job_ids,
        preferred_adapter=request.preferred_adapter,
        runtime_flags=request.runtime_flags,
    )

    initial_status = (
        ApplicationStatus.READY_FOR_REVIEW
        if preview.readiness.is_ready_for_submission
        else ApplicationStatus.DRAFT
    )
    app_row, created = await _upsert_and_sync_prepared_application(
        session=session,
        user_id=request.user_id,
        job_id=persisted_job_id,
        package_id=ctx["package_id"],
        preview=preview,
        initial_status=initial_status,
        allow_duplicate_for_job=request.allow_duplicate_for_job,
    )

    await AuditEventRepository(session).log_event(
        user_id=request.user_id,
        event_type="application_prepared" if created else "application_prepare_reused",
        actor="user",
        details={
            "application_id": app_row.id,
            "job_id": app_row.job_id,
            "status": app_row.status,
            "idempotency_key": app_row.idempotency_key,
            "is_ready": preview.readiness.is_ready_for_submission,
        },
    )

    return PrepareApplicationResponse(
        application=_application_to_response(app_row),
        created=created,
        preview=preview,
    )


async def _upsert_and_sync_prepared_application(
    session: AsyncSession,
    user_id: str,
    job_id: str,
    package_id: Optional[str],
    preview: ApplicationPreview,
    initial_status: ApplicationStatus,
    allow_duplicate_for_job: bool = False,
) -> Tuple[ApplicationModel, bool]:
    """Shared helper to create/reuse an ApplicationModel and keep draft/ready status synchronized."""
    app_repo = ApplicationRepository(session)
    payload_snapshot = _preview_to_payload(preview)

    try:
        app_row, created = await app_repo.create_or_get_application(
            user_id=user_id,
            job_id=job_id,
            package_id=package_id,
            destination_domain=preview.destination_domain,
            destination_url=preview.destination_url,
            idempotency_key=preview.idempotency_key,
            initial_status=initial_status,
            submitted_payload=payload_snapshot,
            allow_duplicate_for_job=allow_duplicate_for_job,
        )
    except DuplicateApplicationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    if not created:
        if (
            app_row.status == ApplicationStatus.DRAFT.value
            and preview.readiness.is_ready_for_submission
        ):
            app_row = (
                await app_repo.mark_ready_for_review(
                    user_id=user_id,
                    application_id=app_row.id,
                    preview_payload=payload_snapshot,
                    details={"reason": "Blockers resolved on re-prepare"},
                )
                or app_row
            )
        elif (
            app_row.status == ApplicationStatus.READY_FOR_REVIEW.value
            and not preview.readiness.is_ready_for_submission
        ):
            app_row = (
                await app_repo.transition_status(
                    user_id=user_id,
                    application_id=app_row.id,
                    to_status=ApplicationStatus.DRAFT,
                    event_type="readiness_blocked",
                    details={"blocker_count": len(preview.blockers)},
                    submitted_payload=payload_snapshot,
                )
                or app_row
            )
    return app_row, created


async def _load_workflow_state_for_user(
    workflow_id: str,
    user_id: str,
    session: AsyncSession,
) -> Dict[str, Any]:
    """Load workflow state from memory checkpointer or durable DB CheckpointRepository."""
    state = _assisted_workflow.load_state(workflow_id)
    if state:
        if state.get("user_id") != user_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workflow '{workflow_id}' not found.",
            )
        return dict(state)

    checkpoint = await CheckpointRepository(session).get_latest_checkpoint(
        workflow_id=workflow_id, user_id=user_id
    )
    if not checkpoint or not checkpoint.state_payload:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{workflow_id}' not found.",
        )

    restored = dict(checkpoint.state_payload)
    _assisted_workflow.checkpointer.save_checkpoint(
        workflow_id, restored, checkpoint.current_stage
    )
    return restored


def _state_to_workflow_response(
    wf_state: Dict[str, Any],
    app_row: Optional[ApplicationModel] = None,
    duplicate_prevented: bool = False,
) -> AssistedWorkflowStateResponse:
    return AssistedWorkflowStateResponse(
        workflow_id=wf_state["workflow_id"],
        user_id=wf_state["user_id"],
        application_id=wf_state.get("application_id") or (app_row.id if app_row else None),
        current_stage=wf_state.get("current_stage", "awaiting_submission_confirmation"),
        is_paused=bool(wf_state.get("is_paused", False)),
        pause_reason=wf_state.get("pause_reason"),
        idempotency_key=wf_state.get("idempotency_key"),
        destination_domain=wf_state.get("destination_domain"),
        retry_count=int(wf_state.get("retry_count") or 0),
        application=_application_to_response(app_row) if app_row else None,
        preview=wf_state.get("application_preview"),
        readiness=wf_state.get("readiness_result"),
        application_result=wf_state.get("application_result"),
        audit_trail=list(wf_state.get("audit_trail") or []),
        agent_runs=list(wf_state.get("agent_runs") or []),
        errors=list(wf_state.get("errors") or []),
        duplicate_prevented=duplicate_prevented,
    )


# ---------------------------------------------------------------------------
# Week 4 Phase 4: LangGraph AssistedApplicationWorkflow Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/workflow/start",
    response_model=AssistedWorkflowStateResponse,
    status_code=status.HTTP_200_OK,
    summary="Start LangGraph AssistedApplicationWorkflow up to human confirmation gate",
)
async def start_assisted_application_workflow(
    request: PrepareApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> AssistedWorkflowStateResponse:
    """
    Execute `AssistedApplicationWorkflow` through `check_readiness_and_preview`,
    pause at `awaiting_submission_confirmation`, persist `ApplicationModel`, durable
    checkpoint, `AgentRunModel` telemetry, and `AuditEventModel`.
    """
    candidate, job, ctx = await _resolve_candidate_and_job(request, session)
    if request.candidate_profile is not None:
        await _ensure_user_persisted(request.user_id, candidate, session)
    persisted_job_id = await _ensure_job_persisted(job, session)
    if job.id != persisted_job_id:
        job = job.model_copy(update={"id": persisted_job_id})

    existing_submitted_job_ids = (
        [] if request.allow_duplicate_for_job else ctx["existing_submitted_job_ids"]
    )
    wf_state = _assisted_workflow.start({
        "user_id": request.user_id,
        "extracted_profile": candidate.model_dump(mode="json"),
        "target_job": job.model_dump(mode="json"),
        "package_id": ctx["package_id"],
        "tailored_resume": ctx["tailored_resume"],
        "cover_letter": ctx["cover_letter"],
        "form_answers": ctx["form_answers"] or {},
        "is_package_approved": ctx["is_package_approved"],
        "excluded_organizations": ctx["excluded_organizations"],
        "existing_submitted_job_ids": existing_submitted_job_ids,
        "preferred_adapter": request.preferred_adapter,
        "runtime_flags": request.runtime_flags,
    })

    preview_dict = wf_state.get("application_preview")
    app_row: Optional[ApplicationModel] = None
    if preview_dict:
        preview = ApplicationPreview.model_validate(preview_dict)
        initial_status = (
            ApplicationStatus.READY_FOR_REVIEW
            if preview.readiness.is_ready_for_submission
            else ApplicationStatus.DRAFT
        )
        app_row, _ = await _upsert_and_sync_prepared_application(
            session=session,
            user_id=request.user_id,
            job_id=persisted_job_id,
            package_id=ctx["package_id"],
            preview=preview,
            initial_status=initial_status,
            allow_duplicate_for_job=request.allow_duplicate_for_job,
        )
        wf_state["application_id"] = app_row.id
        _assisted_workflow.checkpointer.save_checkpoint(
            wf_state["workflow_id"], wf_state, wf_state["current_stage"]
        )

    await persist_assisted_workflow_telemetry(
        session=session,
        user_id=request.user_id,
        state=wf_state,
        event_type="assisted_workflow_started",
        actor="user",
    )
    return _state_to_workflow_response(wf_state, app_row=app_row)


@router.get(
    "/workflow/{workflow_id}",
    response_model=AssistedWorkflowStateResponse,
    summary="Retrieve AssistedApplicationWorkflow checkpoint state",
)
async def get_assisted_workflow_state(
    workflow_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> AssistedWorkflowStateResponse:
    """Inspect current or recovered checkpoint state strictly scoped to `user_id`."""
    wf_state = await _load_workflow_state_for_user(workflow_id, user_id, session)
    app_row = None
    if wf_state.get("application_id"):
        app_row = await ApplicationRepository(session).get_by_id(
            user_id=user_id, application_id=wf_state["application_id"]
        )
    return _state_to_workflow_response(wf_state, app_row=app_row)


@router.post(
    "/workflow/{workflow_id}/confirm",
    response_model=AssistedWorkflowStateResponse,
    summary="Confirm and resume AssistedApplicationWorkflow through submission or handoff",
)
async def confirm_and_resume_assisted_workflow(
    workflow_id: str,
    request: WorkflowConfirmRequest,
    session: AsyncSession = Depends(get_async_session),
) -> AssistedWorkflowStateResponse:
    """
    Human confirmation gate for `AssistedApplicationWorkflow`.
    Verifies exact job & destination, blocks if readiness blockers remain,
    prevents duplicate adapter submissions, and persists DB outcome + telemetry.
    """
    prior_state = await _load_workflow_state_for_user(workflow_id, request.user_id, session)
    prior_stage = prior_state.get("current_stage")
    app_repo = ApplicationRepository(session)
    app_id = prior_state.get("application_id")

    if prior_stage in (
        ApplicationStatus.SUBMITTED.value,
        ApplicationStatus.HANDOFF_REQUIRED.value,
    ):
        app_row = (
            await app_repo.get_by_id(user_id=request.user_id, application_id=app_id)
            if app_id
            else None
        )
        await AuditEventRepository(session).log_event(
            user_id=request.user_id,
            workflow_id=workflow_id,
            event_type="duplicate_workflow_confirm_prevented",
            actor="system",
            details={"application_id": app_id, "stage": prior_stage},
        )
        return _state_to_workflow_response(
            prior_state, app_row=app_row, duplicate_prevented=True
        )

    try:
        wf_state = _assisted_workflow.resume_with_confirmation(
            workflow_id=workflow_id,
            confirmed_job_id=request.confirmed_job_id,
            confirmed_destination_domain=request.confirmed_destination_domain,
            confirmed=request.confirmed,
            confirmation_note=request.confirmation_note,
            runtime_flags=request.runtime_flags,
        )
    except ValueError as exc:
        msg = str(exc)
        status_code = (
            status.HTTP_409_CONFLICT
            if "blocked" in msg.lower()
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(status_code=status_code, detail=msg) from exc

    app_row = (
        await app_repo.get_by_id(user_id=request.user_id, application_id=app_id)
        if app_id
        else None
    )
    if app_row and request.confirmed and wf_state.get("application_result"):
        if app_row.status == ApplicationStatus.READY_FOR_REVIEW.value:
            app_row = (
                await app_repo.confirm_application(
                    user_id=request.user_id,
                    application_id=app_row.id,
                    expected_destination_domain=request.confirmed_destination_domain,
                    confirmation_note=request.confirmation_note,
                )
                or app_row
            )
        result_obj = ApplicationResult.model_validate(wf_state["application_result"])
        if app_row.status == ApplicationStatus.USER_CONFIRMED.value:
            app_row = (
                await app_repo.record_submission_result(
                    user_id=request.user_id,
                    application_id=app_row.id,
                    result=result_obj,
                )
                or app_row
            )

    await persist_assisted_workflow_telemetry(
        session=session,
        user_id=request.user_id,
        state=wf_state,
        event_type=f"assisted_workflow_{wf_state.get('current_stage', 'resolved')}",
        actor="user" if not request.confirmed else "agent",
    )
    return _state_to_workflow_response(wf_state, app_row=app_row)


@router.post(
    "/workflow/{workflow_id}/retry",
    response_model=AssistedWorkflowStateResponse,
    summary="Safely retry preparation checks in AssistedApplicationWorkflow",
)
async def retry_assisted_workflow_preparation(
    workflow_id: str,
    request: RetryApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> AssistedWorkflowStateResponse:
    """
    Safe preparation retry: refreshes candidate/package context from DB and re-runs
    readiness & preview checks. Strictly rejects retrying already `submitted` workflows (409).
    """
    prior_state = await _load_workflow_state_for_user(workflow_id, request.user_id, session)
    if prior_state.get("current_stage") == ApplicationStatus.SUBMITTED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Safe retry not allowed: mutating submission already completed.",
        )

    resolve_req = ReadinessCheckRequest(
        user_id=request.user_id,
        job_id=(prior_state.get("target_job") or {}).get("id"),
        package_id=prior_state.get("package_id"),
        candidate_profile=request.candidate_profile,
        job_listing=request.job_listing,
        tailored_resume=request.tailored_resume or prior_state.get("tailored_resume"),
        cover_letter=request.cover_letter or prior_state.get("cover_letter"),
        form_answers=request.form_answers,
        is_package_approved=request.is_package_approved,
        preferred_adapter=request.preferred_adapter or prior_state.get("preferred_adapter"),
        runtime_flags=request.runtime_flags or dict(prior_state.get("runtime_flags") or {}),
    )
    candidate, job, ctx = await _resolve_candidate_and_job(
        resolve_req, session, exclude_duplicate_check=True
    )

    try:
        wf_state = _assisted_workflow.retry_preparation(
            workflow_id=workflow_id,
            updated_profile=candidate.model_dump(mode="json"),
            updated_job=job.model_dump(mode="json"),
            updated_tailored_resume=ctx["tailored_resume"],
            updated_form_answers=ctx["form_answers"] or {},
            is_package_approved=ctx["is_package_approved"],
            runtime_flags=resolve_req.runtime_flags,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    app_row = None
    app_id = wf_state.get("application_id")
    if app_id and wf_state.get("application_preview"):
        app_repo = ApplicationRepository(session)
        app_row = await app_repo.get_by_id(user_id=request.user_id, application_id=app_id)
        preview = ApplicationPreview.model_validate(wf_state["application_preview"])
        if app_row:
            if app_row.status in (
                ApplicationStatus.FAILED.value,
                ApplicationStatus.HANDOFF_REQUIRED.value,
            ):
                app_row = (
                    await app_repo.reset_for_safe_retry(
                        user_id=request.user_id,
                        application_id=app_row.id,
                        reason=request.reason,
                    )
                    or app_row
                )
            if (
                app_row.status == ApplicationStatus.DRAFT.value
                and preview.readiness.is_ready_for_submission
            ):
                app_row = (
                    await app_repo.mark_ready_for_review(
                        user_id=request.user_id,
                        application_id=app_row.id,
                        preview_payload=_preview_to_payload(preview),
                    )
                    or app_row
                )
            elif (
                app_row.status == ApplicationStatus.READY_FOR_REVIEW.value
                and not preview.readiness.is_ready_for_submission
            ):
                app_row = (
                    await app_repo.transition_status(
                        user_id=request.user_id,
                        application_id=app_row.id,
                        to_status=ApplicationStatus.DRAFT,
                        event_type="readiness_blocked_on_retry",
                        details={"blocker_count": len(preview.blockers)},
                        submitted_payload=_preview_to_payload(preview),
                    )
                    or app_row
                )

    await persist_assisted_workflow_telemetry(
        session=session,
        user_id=request.user_id,
        state=wf_state,
        event_type="assisted_workflow_safe_retry",
        actor="user",
    )
    return _state_to_workflow_response(wf_state, app_row=app_row)


@router.get(
    "",
    response_model=List[ApplicationRecordResponse],
    summary="List applications for a user",
)
async def list_applications(
    user_id: str = Query(..., description="Owner user ID"),
    status_filter: Optional[str] = Query(None, alias="status"),
    job_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_async_session),
) -> List[ApplicationRecordResponse]:
    """List persisted applications strictly scoped to `user_id`."""
    repo = ApplicationRepository(session)
    rows = await repo.list_for_user(
        user_id=user_id,
        status=status_filter,
        job_id=job_id,
        limit=limit,
        offset=offset,
    )
    return [_application_to_response(r) for r in rows]


# ---------------------------------------------------------------------------
# Phase 3 Item-Level Lifecycle Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/{application_id}",
    response_model=ApplicationRecordResponse,
    summary="Get a single application record",
)
async def get_application(
    application_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> ApplicationRecordResponse:
    """Retrieve an application owned by `user_id`."""
    repo = ApplicationRepository(session)
    app_row = await repo.get_by_id(user_id=user_id, application_id=application_id)
    if not app_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )
    return _application_to_response(app_row)


@router.get(
    "/{application_id}/events",
    response_model=List[ApplicationEventResponse],
    summary="Get chronological lifecycle audit events for an application",
)
async def get_application_events(
    application_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> List[ApplicationEventResponse]:
    """Return immutable event history for an application owned by `user_id`."""
    repo = ApplicationRepository(session)
    app_row = await repo.get_by_id(user_id=user_id, application_id=application_id)
    if not app_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )
    events = await repo.get_events(user_id=user_id, application_id=application_id)
    return [_event_to_response(ev) for ev in events]


@router.post(
    "/{application_id}/confirm",
    response_model=ApplicationRecordResponse,
    summary="Explicit per-job confirmation control before submission",
)
async def confirm_application_for_submission(
    application_id: str,
    request: ConfirmApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> ApplicationRecordResponse:
    """
    Confirm the exact job ID and destination domain for a single ready application.
    Blocks confirmation if unresolved blockers leave status in `draft`.
    """
    repo = ApplicationRepository(session)
    app_row = await repo.get_by_id(user_id=request.user_id, application_id=application_id)
    if not app_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    if app_row.job_id != request.confirmed_job_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Confirmed job_id mismatch: application belongs to job '{app_row.job_id}', "
                f"got '{request.confirmed_job_id}'."
            ),
        )

    if app_row.status == ApplicationStatus.USER_CONFIRMED.value:
        if (
            app_row.destination_domain.lower()
            != request.confirmed_destination_domain.strip().lower()
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Confirmed destination domain mismatch.",
            )
        return _application_to_response(app_row)

    if app_row.status == ApplicationStatus.SUBMITTED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application has already been submitted.",
        )

    try:
        updated = await repo.confirm_application(
            user_id=request.user_id,
            application_id=application_id,
            expected_destination_domain=request.confirmed_destination_domain,
            submitted_payload=request.submitted_payload,
            confirmation_note=request.confirmation_note,
        )
    except ValueError as exc:
        if isinstance(exc, InvalidLifecycleTransitionError):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    await AuditEventRepository(session).log_event(
        user_id=request.user_id,
        event_type="application_user_confirmed",
        actor="user",
        details={
            "application_id": updated.id,
            "job_id": updated.job_id,
            "destination_domain": updated.destination_domain,
            "confirmation_note": request.confirmation_note,
        },
    )
    return _application_to_response(updated)


@router.post(
    "/{application_id}/submit",
    response_model=ApplicationSubmissionResponse,
    summary="Execute idempotent assisted submission or external handoff after confirmation",
)
async def submit_confirmed_application(
    application_id: str,
    request: SubmitApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> ApplicationSubmissionResponse:
    """
    Execute the selected application adapter strictly after `user_confirmed` gate.
    Duplicate clicks return the stored result with `duplicate_prevented=True`
    without invoking the adapter a second time.
    """
    repo = ApplicationRepository(session)
    app_row = await repo.get_by_id(user_id=request.user_id, application_id=application_id)
    if not app_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    if request.idempotency_key != app_row.idempotency_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency key does not match this application.",
        )

    # Idempotent replay for already terminal/handoff outcomes — never re-execute mutating submit
    if app_row.status in (
        ApplicationStatus.SUBMITTED.value,
        ApplicationStatus.HANDOFF_REQUIRED.value,
    ):
        stored_payload = dict(app_row.submitted_payload or {})
        replay_result = ApplicationResult(
            application_id=app_row.id,
            status=ApplicationStatus(app_row.status),
            destination=app_row.destination_url,
            idempotency_key=app_row.idempotency_key,
            submitted_fields=dict(stored_payload.get("fields") or {}),
            submitted_artifacts=list(stored_payload.get("artifacts") or []),
            timestamp=app_row.submitted_at or app_row.updated_at or utc_now(),
            failure_reason=app_row.failure_reason,
            handoff_url=app_row.handoff_url,
            handoff_instructions=app_row.handoff_instructions,
        )
        await AuditEventRepository(session).log_event(
            user_id=request.user_id,
            event_type="duplicate_submission_prevented",
            actor="system",
            details={
                "application_id": app_row.id,
                "status": app_row.status,
                "idempotency_key": app_row.idempotency_key,
            },
        )
        return ApplicationSubmissionResponse(
            application=_application_to_response(app_row),
            result=replay_result,
            duplicate_prevented=True,
        )

    if app_row.status != ApplicationStatus.USER_CONFIRMED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Submission blocked: application status is '{app_row.status}'. "
                "Explicit per-job confirmation is required before submission."
            ),
        )

    resolve_req = ReadinessCheckRequest(
        user_id=request.user_id,
        job_id=app_row.job_id,
        package_id=app_row.package_id,
        candidate_profile=request.candidate_profile,
        job_listing=request.job_listing,
        tailored_resume=request.tailored_resume,
        cover_letter=request.cover_letter,
        form_answers=request.form_answers,
        preferred_adapter=request.preferred_adapter,
        runtime_flags=request.runtime_flags,
    )
    candidate, job, ctx = await _resolve_candidate_and_job(
        resolve_req, session, exclude_duplicate_check=True
    )

    stored_answers = dict((app_row.submitted_payload or {}).get("answers") or {})
    effective_answers = ctx["form_answers"] if ctx["form_answers"] is not None else stored_answers

    adapter = default_application_adapter_registry.select_adapter(
        destination_url=app_row.destination_url,
        preferred_adapter=request.preferred_adapter,
    )
    result = await adapter.submit(
        application_id=app_row.id,
        candidate=candidate,
        job=job,
        destination_url=app_row.destination_url,
        idempotency_key=app_row.idempotency_key,
        user_confirmed=True,
        tailored_resume=ctx["tailored_resume"],
        cover_letter=ctx["cover_letter"],
        form_answers=effective_answers,
        runtime_flags=request.runtime_flags,
    )

    updated = await repo.record_submission_result(
        user_id=request.user_id,
        application_id=app_row.id,
        result=result,
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    await AuditEventRepository(session).log_event(
        user_id=request.user_id,
        event_type=f"application_{result.status.value}",
        actor="agent",
        details={
            "application_id": updated.id,
            "job_id": updated.job_id,
            "adapter_name": adapter.adapter_name,
            "destination": result.destination,
            "idempotency_key": result.idempotency_key,
            "handoff_url": result.handoff_url,
            "failure_reason": result.failure_reason,
        },
    )

    return ApplicationSubmissionResponse(
        application=_application_to_response(updated),
        result=result,
        duplicate_prevented=False,
    )


@router.post(
    "/{application_id}/retry",
    response_model=RetryApplicationResponse,
    summary="Safely retry preparation & readiness checks (never retries mutating submit)",
)
async def retry_safe_application_preparation(
    application_id: str,
    request: RetryApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> RetryApplicationResponse:
    """
    Safe retry policy: resets only `failed` or `handoff_required` applications back
    through readiness/preview preparation (`ready_for_review` or `draft` if blocked).
    Strictly rejects retrying `submitted`, `user_confirmed`, or `withdrawn` applications.
    """
    repo = ApplicationRepository(session)
    existing = await repo.get_by_id(user_id=request.user_id, application_id=application_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    try:
        retried_row = await repo.reset_for_safe_retry(
            user_id=request.user_id,
            application_id=application_id,
            reason=request.reason,
        )
    except InvalidLifecycleTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    if not retried_row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    resolve_req = ReadinessCheckRequest(
        user_id=request.user_id,
        job_id=retried_row.job_id,
        package_id=retried_row.package_id,
        candidate_profile=request.candidate_profile,
        job_listing=request.job_listing,
        tailored_resume=request.tailored_resume,
        cover_letter=request.cover_letter,
        form_answers=request.form_answers,
        is_package_approved=request.is_package_approved,
        preferred_adapter=request.preferred_adapter,
        runtime_flags=request.runtime_flags,
    )
    candidate, job, ctx = await _resolve_candidate_and_job(
        resolve_req, session, exclude_duplicate_check=True
    )
    preview = await _readiness_service.build_preview(
        candidate=candidate,
        job=job,
        package_id=ctx["package_id"],
        tailored_resume=ctx["tailored_resume"],
        cover_letter=ctx["cover_letter"],
        form_answers=ctx["form_answers"],
        unsupported_claim_warnings=ctx["warnings"],
        is_package_approved=ctx["is_package_approved"],
        excluded_organizations=ctx["excluded_organizations"],
        existing_submitted_job_ids=[],
        preferred_adapter=request.preferred_adapter,
        runtime_flags=request.runtime_flags,
    )
    payload_snapshot = _preview_to_payload(preview)

    if not preview.readiness.is_ready_for_submission:
        retried_row = (
            await repo.transition_status(
                user_id=request.user_id,
                application_id=retried_row.id,
                to_status=ApplicationStatus.DRAFT,
                event_type="readiness_blocked_on_retry",
                details={"blocker_count": len(preview.blockers)},
                submitted_payload=payload_snapshot,
            )
            or retried_row
        )
        msg = "Preparation checks re-run; blockers remain before confirmation."
    else:
        retried_row.submitted_payload = payload_snapshot
        await session.flush()
        msg = "Safe preparation checks passed; application is ready for review and confirmation."

    await AuditEventRepository(session).log_event(
        user_id=request.user_id,
        event_type="application_safe_retry",
        actor="user",
        details={
            "application_id": retried_row.id,
            "new_status": retried_row.status,
            "reason": request.reason,
            "is_ready": preview.readiness.is_ready_for_submission,
        },
    )

    return RetryApplicationResponse(
        application=_application_to_response(retried_row),
        preview=preview,
        message=msg,
    )


@router.post(
    "/{application_id}/withdraw",
    response_model=ApplicationRecordResponse,
    summary="Withdraw an application (irreversible terminal transition)",
)
async def withdraw_application(
    application_id: str,
    request: WithdrawApplicationRequest,
    session: AsyncSession = Depends(get_async_session),
) -> ApplicationRecordResponse:
    """Mark an application as `withdrawn` strictly scoped to `user_id`."""
    repo = ApplicationRepository(session)
    try:
        updated = await repo.withdraw_application(
            user_id=request.user_id,
            application_id=application_id,
            reason=request.reason,
        )
    except InvalidLifecycleTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Application '{application_id}' not found.",
        )

    await AuditEventRepository(session).log_event(
        user_id=request.user_id,
        event_type="application_withdrawn",
        actor="user",
        details={"application_id": updated.id, "reason": request.reason},
    )
    return _application_to_response(updated)
