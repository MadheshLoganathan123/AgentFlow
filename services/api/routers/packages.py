import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from packages.db.models import ApplicationPackageModel
from packages.db.repositories.job_repo import JobRepository
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.profile_repo import ProfileRepository
from packages.db.session import get_async_session
from services.orchestrator.application_prep_workflow import ApplicationPreparationWorkflow

logger = logging.getLogger("agentflow.packages")

router = APIRouter(
    prefix="/api/v1/packages",
    tags=["Application Packages & Workflow Orchestration"],
)

# Shared workflow instance with durable in-memory checkpointer for dev/testing
_prep_workflow = ApplicationPreparationWorkflow()


class PreparePackageRequest(BaseModel):
    user_id: str
    job_id: Optional[str] = None
    candidate_profile: Optional[CandidateProfile] = None
    job_listing: Optional[JobListing] = None
    save_to_db: bool = True


class UpdatePackageRequest(BaseModel):
    user_id: str
    tailored_resume: Optional[Dict[str, Any]] = None
    cover_letter: Optional[Dict[str, Any]] = None
    form_answers: Optional[Dict[str, str]] = None


class ApprovePackageRequest(BaseModel):
    user_id: str
    approved: bool = True
    user_feedback: Optional[str] = None
    workflow_id: Optional[str] = None


class PackageSummaryItem(BaseModel):
    id: str
    user_id: str
    job_id: str
    tailored_resume: Dict[str, Any]
    cover_letter: Optional[Dict[str, Any]] = None
    form_answers: Dict[str, Any] = Field(default_factory=dict)
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    is_user_approved: bool = False
    approved_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class PreparedPackageResponse(BaseModel):
    workflow_id: str
    package_id: Optional[str] = None
    user_id: str
    job_id: str
    current_stage: str
    is_paused: bool
    pause_reason: Optional[str] = None
    is_user_approved: bool = False
    tailored_resume: Optional[Dict[str, Any]] = None
    cover_letter: Optional[Dict[str, Any]] = None
    question_answers: Optional[Dict[str, Any]] = None
    email_drafts: List[Dict[str, Any]] = Field(default_factory=list)
    interview_plan: Optional[Dict[str, Any]] = None
    policy_review: Optional[Dict[str, Any]] = None
    audit_trail: List[Dict[str, Any]] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)


def _model_to_summary(m: ApplicationPackageModel) -> PackageSummaryItem:
    return PackageSummaryItem(
        id=m.id,
        user_id=m.user_id,
        job_id=m.job_id,
        tailored_resume=dict(m.tailored_resume or {}),
        cover_letter=dict(m.cover_letter) if m.cover_letter else None,
        form_answers=dict(m.form_answers or {}),
        unsupported_claim_warnings=list(m.unsupported_claim_warnings or []),
        is_user_approved=bool(m.is_user_approved),
        approved_at=m.approved_at,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


@router.post(
    "/prepare",
    response_model=PreparedPackageResponse,
    status_code=status.HTTP_200_OK,
    summary="Run ApplicationPreparationWorkflow up to the human approval gate",
)
async def prepare_application_package(
    request: PreparePackageRequest,
    session: AsyncSession = Depends(get_async_session),
) -> PreparedPackageResponse:
    """
    Execute the LangGraph ApplicationPreparationWorkflow:
    tailor_documents -> draft_outreach_and_research -> policy_quality_review
    and pause at `awaiting_package_approval`.
    """
    candidate = request.candidate_profile
    if candidate is None:
        profile_repo = ProfileRepository(session)
        profile_model = await profile_repo.get_latest_profile_for_user(request.user_id)
        if not profile_model:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Candidate profile not found. Provide candidate_profile or onboard first.",
            )
        structured = dict(profile_model.structured_data or {})
        candidate = CandidateProfile(
            user_id=request.user_id,
            full_name=profile_model.full_name or "Candidate",
            email=profile_model.email,
            phone=profile_model.phone,
            primary_location=profile_model.primary_location,
            total_years_experience=profile_model.total_years_experience,
            work_authorization=profile_model.work_authorization,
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
        )

    if job is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either job_listing or a valid job_id must be provided.",
        )

    job_id = job.id or request.job_id or "job_inline"

    try:
        wf_state = _prep_workflow.start({
            "user_id": request.user_id,
            "extracted_profile": candidate.model_dump(mode="json"),
            "target_job": job.model_dump(mode="json"),
        })

        package_id = None
        if request.save_to_db and wf_state.get("tailored_resume"):
            pkg_repo = ApplicationPackageRepository(session)
            q_set = wf_state.get("question_answers") or {}
            form_answers = {
                str(ans.get("question", idx)): str(ans.get("draft_answer", ""))
                for idx, ans in enumerate(q_set.get("answers", []))
            }
            warnings = list(
                (wf_state.get("tailored_resume") or {}).get("unsupported_claim_warnings", [])
            )
            saved = await pkg_repo.save_package(
                user_id=request.user_id,
                job_id=job_id,
                tailored_resume=wf_state["tailored_resume"],
                cover_letter=wf_state.get("cover_letter"),
                form_answers=form_answers,
                unsupported_claim_warnings=warnings,
            )
            package_id = saved.id
            wf_state["package_id"] = package_id
            _prep_workflow.checkpointer.save_checkpoint(
                wf_state["workflow_id"], wf_state, wf_state["current_stage"]
            )

        return PreparedPackageResponse(
            workflow_id=wf_state["workflow_id"],
            package_id=package_id,
            user_id=request.user_id,
            job_id=job_id,
            current_stage=wf_state.get("current_stage", "awaiting_package_approval"),
            is_paused=bool(wf_state.get("is_paused", True)),
            pause_reason=wf_state.get("pause_reason"),
            is_user_approved=False,
            tailored_resume=wf_state.get("tailored_resume"),
            cover_letter=wf_state.get("cover_letter"),
            question_answers=wf_state.get("question_answers"),
            email_drafts=wf_state.get("email_drafts", []),
            interview_plan=wf_state.get("interview_plan"),
            policy_review=wf_state.get("policy_review"),
            audit_trail=wf_state.get("audit_trail", []),
            errors=wf_state.get("errors", []),
        )
    except Exception as exc:
        logger.error(f"Error preparing application package: {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to prepare application package: {str(exc)}",
        ) from exc


@router.get(
    "",
    response_model=List[PackageSummaryItem],
    summary="List persisted application packages for a user",
)
async def list_packages(
    user_id: str = Query(..., description="Owner user ID"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_async_session),
) -> List[PackageSummaryItem]:
    """List application packages strictly scoped to user_id."""
    repo = ApplicationPackageRepository(session)
    models = await repo.list_packages_for_user(user_id=user_id, limit=limit, offset=offset)
    return [_model_to_summary(m) for m in models]


@router.get(
    "/workflow/{workflow_id}",
    summary="Get ApplicationPreparationWorkflow checkpoint state",
)
async def get_workflow_state(
    workflow_id: str,
    user_id: str = Query(..., description="Owner user ID"),
) -> Dict[str, Any]:
    """Inspect a paused or completed package workflow checkpoint, scoped to user_id."""
    state = _prep_workflow.load_state(workflow_id)
    if not state or state.get("user_id") != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Workflow '{workflow_id}' not found.",
        )
    return dict(state)


@router.get(
    "/{package_id}",
    response_model=PackageSummaryItem,
    summary="Get a single application package",
)
async def get_package(
    package_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> PackageSummaryItem:
    """Retrieve a package owned by user_id."""
    repo = ApplicationPackageRepository(session)
    pkg = await repo.get_package(user_id=user_id, package_id=package_id)
    if not pkg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{package_id}' not found.",
        )
    return _model_to_summary(pkg)


@router.patch(
    "/{package_id}",
    response_model=PackageSummaryItem,
    summary="Edit tailored resume, cover letter, or form answers in a package",
)
async def update_package(
    package_id: str,
    request: UpdatePackageRequest,
    session: AsyncSession = Depends(get_async_session),
) -> PackageSummaryItem:
    """Update package contents and reset approval flag so human re-confirmation is required."""
    repo = ApplicationPackageRepository(session)
    pkg = await repo.get_package(user_id=request.user_id, package_id=package_id)
    if not pkg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{package_id}' not found.",
        )

    saved = await repo.save_package(
        user_id=request.user_id,
        job_id=pkg.job_id,
        tailored_resume=request.tailored_resume or dict(pkg.tailored_resume or {}),
        cover_letter=request.cover_letter if request.cover_letter is not None else pkg.cover_letter,
        form_answers=request.form_answers if request.form_answers is not None else pkg.form_answers,
        unsupported_claim_warnings=list(pkg.unsupported_claim_warnings or []),
        package_id=pkg.id,
    )
    # Require re-approval after edits
    if saved.is_user_approved:
        saved = await repo.update_approval(
            user_id=request.user_id, package_id=saved.id, is_user_approved=False
        ) or saved
    return _model_to_summary(saved)


@router.post(
    "/{package_id}/approve",
    response_model=PackageSummaryItem,
    summary="Explicitly approve or request revision on an application package",
)
async def approve_package(
    package_id: str,
    request: ApprovePackageRequest,
    session: AsyncSession = Depends(get_async_session),
) -> PackageSummaryItem:
    """
    Human approval gate endpoint. Updates DB approval state and, if workflow_id
    is provided, resumes ApplicationPreparationWorkflow past awaiting_package_approval.
    """
    repo = ApplicationPackageRepository(session)
    updated = await repo.update_approval(
        user_id=request.user_id,
        package_id=package_id,
        is_user_approved=request.approved,
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{package_id}' not found.",
        )

    if request.workflow_id:
        wf_state = _prep_workflow.load_state(request.workflow_id)
        if wf_state and wf_state.get("user_id") == request.user_id:
            _prep_workflow.resume_with_approval(
                workflow_id=request.workflow_id,
                approved=request.approved,
                user_feedback=request.user_feedback,
            )

    return _model_to_summary(updated)


@router.delete(
    "/{package_id}",
    summary="Delete an application package",
)
async def delete_package(
    package_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> Dict[str, str]:
    """Delete a package owned by user_id."""
    repo = ApplicationPackageRepository(session)
    deleted = await repo.delete_package(user_id=user_id, package_id=package_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{package_id}' not found.",
        )
    return {"message": "Application package deleted", "id": package_id}
