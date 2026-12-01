import logging
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.application import (
    AdapterDescriptor,
    ApplicationPreview,
    ApplicationReadiness,
)
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from packages.db.models import ApplicationModel, PreferenceModel
from packages.db.repositories.job_repo import JobRepository
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.profile_repo import ProfileRepository
from packages.db.session import get_async_session
from services.api.services.application_adapters import default_application_adapter_registry
from services.api.services.readiness_service import ApplicationReadinessService

logger = logging.getLogger("agentflow.applications")

router = APIRouter(
    prefix="/api/v1/applications",
    tags=["Assisted Applications & Readiness"],
)

_readiness_service = ApplicationReadinessService()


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


async def _resolve_candidate_and_job(
    request: ReadinessCheckRequest,
    session: AsyncSession,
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

    # Fetch existing submitted/confirmed applications scoped to user_id to prevent duplicates
    app_stmt = select(ApplicationModel.job_id).where(
        ApplicationModel.user_id == request.user_id,
        ApplicationModel.status.in_(["submitted", "user_confirmed"]),
    )
    app_res = await session.execute(app_stmt)
    existing_submitted_job_ids = list(app_res.scalars().all())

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
