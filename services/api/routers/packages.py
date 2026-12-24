import hashlib
import io
import json
import logging
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from packages.db.models import ApplicationPackageModel
from packages.db.repositories.job_repo import JobRepository
from packages.db.repositories.package_repo import ApplicationPackageRepository
from packages.db.repositories.profile_repo import ProfileRepository
from packages.db.session import get_async_session
from services.api.services.ats_exporter import ATSResumeExporter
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


class ExportBundleRequest(BaseModel):
    user_id: str
    package_id: Optional[str] = None
    job_id: Optional[str] = None
    job_title: str = "Application Package"
    company: str = "Company"
    candidate_profile: Optional[Dict[str, Any]] = None
    tailored_resume: Dict[str, Any] = Field(default_factory=dict)
    cover_letter: Optional[Dict[str, Any]] = None
    form_answers: Dict[str, Any] = Field(default_factory=dict)
    email_drafts: List[Dict[str, Any]] = Field(default_factory=list)
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    is_user_approved: bool = False


class ExportDocumentRequest(BaseModel):
    user_id: str
    doc_type: str = Field("resume", description="'resume' or 'cover_letter'")
    format: str = Field("pdf", description="'pdf' or 'docx'")
    job_title: str = "Application"
    company: str = "Company"
    candidate_profile: Optional[Dict[str, Any]] = None
    tailored_resume: Dict[str, Any] = Field(default_factory=dict)
    cover_letter: Optional[Dict[str, Any]] = None


class ATSPreviewRequest(BaseModel):
    user_id: str
    job_title: str = "Application"
    company: str = "Company"
    candidate_profile: Optional[Dict[str, Any]] = None
    tailored_resume: Dict[str, Any] = Field(default_factory=dict)


class ATSPreviewResponse(BaseModel):
    ats_safe_single_column: bool
    pdf_engine: str
    pdf_parseable: bool
    docx_parseable: bool
    pdf_size_bytes: int
    docx_size_bytes: int
    pdf_word_count: int
    docx_word_count: int
    detected_sections: List[str]
    warnings: List[str]
    pdf_extracted_preview: str
    docx_extracted_preview: str


def _build_package_zip_bytes(
    *,
    package_id: str,
    user_id: str,
    job_id: str,
    job_title: str,
    company: str,
    tailored_resume: Dict[str, Any],
    cover_letter: Optional[Dict[str, Any]],
    form_answers: Dict[str, Any],
    email_drafts: List[Dict[str, Any]],
    warnings: List[str],
    is_user_approved: bool,
    candidate_profile: Optional[Dict[str, Any]] = None,
) -> bytes:
    """Package tailored resume & cover letter (PDF/DOCX/MD/TXT), Q&A, email drafts, and SHA-256 manifest into a ZIP."""
    resume_md = str(
        tailored_resume.get("full_markdown_text")
        or tailored_resume.get("summary")
        or f"# {job_title} — {company}\n\n{json.dumps(tailored_resume, indent=2, default=str)}"
    )
    if cover_letter and cover_letter.get("full_text"):
        cover_text = str(cover_letter["full_text"])
    elif cover_letter and cover_letter.get("paragraphs"):
        cover_text = "\n\n".join(
            str(p.get("text", "")) for p in cover_letter["paragraphs"] if isinstance(p, dict)
        )
    else:
        cover_text = "No cover letter text attached."

    cand_name = str(
        (tailored_resume or {}).get("candidate_name")
        or (candidate_profile or {}).get("full_name")
        or "Candidate"
    )
    contact_parts = [
        str((candidate_profile or {}).get(k) or "").strip()
        for k in ("email", "phone", "primary_location")
    ]
    contact_line = " | ".join(p for p in contact_parts if p)

    resume_pdf, pdf_engine = ATSResumeExporter.export_resume_pdf(
        tailored_resume,
        job_title=job_title,
        company=company,
        candidate_profile=candidate_profile,
    )
    resume_docx = ATSResumeExporter.export_resume_docx(
        tailored_resume,
        job_title=job_title,
        company=company,
        candidate_profile=candidate_profile,
    )
    cover_pdf, _ = ATSResumeExporter.export_cover_letter_pdf(
        cover_letter,
        candidate_name=cand_name,
        contact_line=contact_line,
        job_title=job_title,
        company=company,
    )
    cover_docx = ATSResumeExporter.export_cover_letter_docx(
        cover_letter,
        candidate_name=cand_name,
        contact_line=contact_line,
        job_title=job_title,
        company=company,
    )
    ats_report = ATSResumeExporter.verify_ats_parseability(
        pdf_bytes=resume_pdf,
        docx_bytes=resume_docx,
        candidate_name=cand_name,
    )

    answers_json = json.dumps(
        {
            "job_id": job_id,
            "job_title": job_title,
            "company": company,
            "form_answers": form_answers,
            "unsupported_claim_warnings": warnings,
        },
        indent=2,
        default=str,
    )

    email_lines = [
        "AgentFlow Outreach Email Drafts (DRAFT ONLY — NEVER AUTO-SENT)",
        "=" * 64,
    ]
    if email_drafts:
        for idx, draft in enumerate(email_drafts, start=1):
            email_lines.append(f"\n[{idx}] Subject: {draft.get('subject', '(No Subject)')}")
            email_lines.append(f"Tone: {draft.get('tone', 'professional')}")
            email_lines.append(str(draft.get("body", "")))
    else:
        email_lines.append("\nNo outreach drafts generated in this package.")
    email_text = "\n".join(email_lines) + "\n"

    files_map = {
        "tailored_resume.pdf": resume_pdf,
        "tailored_resume.docx": resume_docx,
        "tailored_resume.md": resume_md.encode("utf-8"),
        "cover_letter.pdf": cover_pdf,
        "cover_letter.docx": cover_docx,
        "cover_letter.txt": cover_text.encode("utf-8"),
        "application_answers.json": answers_json.encode("utf-8"),
        "outreach_emails.txt": email_text.encode("utf-8"),
    }
    manifest = {
        "package_id": package_id,
        "user_id": user_id,
        "job_id": job_id,
        "job_title": job_title,
        "company": company,
        "is_user_approved": is_user_approved,
        "unsupported_claim_warnings": warnings,
        "pdf_engine": pdf_engine,
        "ats_parse_report": {
            "ats_safe_single_column": ats_report["ats_safe_single_column"],
            "pdf_parseable": ats_report["pdf_parseable"],
            "docx_parseable": ats_report["docx_parseable"],
            "detected_sections": ats_report["detected_sections"],
            "warnings": ats_report["warnings"],
        },
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "file_sha256": {
            fname: hashlib.sha256(data).hexdigest() for fname, data in files_map.items()
        },
    }
    files_map["package_manifest.json"] = json.dumps(manifest, indent=2).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname, data in files_map.items():
            zf.writestr(fname, data)
    return buf.getvalue()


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


@router.post(
    "/export-bundle",
    summary="Export an inline or prepared application package bundle as a ZIP archive",
)
async def export_package_bundle(request: ExportBundleRequest) -> Response:
    """Build and download a ZIP bundle for an unsaved or previewed package."""
    pkg_id = request.package_id or f"bundle_{request.job_id or 'preview'}"
    zip_bytes = _build_package_zip_bytes(
        package_id=pkg_id,
        user_id=request.user_id,
        job_id=request.job_id or "inline",
        job_title=request.job_title,
        company=request.company,
        tailored_resume=request.tailored_resume,
        cover_letter=request.cover_letter,
        form_answers=request.form_answers,
        email_drafts=request.email_drafts,
        warnings=request.unsupported_claim_warnings,
        is_user_approved=request.is_user_approved,
        candidate_profile=request.candidate_profile,
    )
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in pkg_id)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="agentflow_{safe_name}.zip"'},
    )


@router.post(
    "/export-document",
    summary="Download an ATS-clean PDF or DOCX for a tailored resume or cover letter",
)
async def export_single_document(request: ExportDocumentRequest) -> Response:
    """Render and stream a single-column ATS-safe PDF or DOCX document directly."""
    doc_type = request.doc_type.strip().lower()
    fmt = request.format.strip().lower()
    if doc_type not in ("resume", "cover_letter"):
        raise HTTPException(status_code=400, detail="doc_type must be 'resume' or 'cover_letter'.")
    if fmt not in ("pdf", "docx"):
        raise HTTPException(status_code=400, detail="format must be 'pdf' or 'docx'.")

    cand_name = str(
        (request.tailored_resume or {}).get("candidate_name")
        or (request.candidate_profile or {}).get("full_name")
        or "Candidate"
    )
    contact_line = " | ".join(
        str((request.candidate_profile or {}).get(k) or "").strip()
        for k in ("email", "phone", "primary_location")
        if str((request.candidate_profile or {}).get(k) or "").strip()
    )

    if doc_type == "resume":
        if fmt == "pdf":
            content, engine = ATSResumeExporter.export_resume_pdf(
                request.tailored_resume,
                job_title=request.job_title,
                company=request.company,
                candidate_profile=request.candidate_profile,
            )
            media_type = "application/pdf"
            ext = "pdf"
        else:
            content = ATSResumeExporter.export_resume_docx(
                request.tailored_resume,
                job_title=request.job_title,
                company=request.company,
                candidate_profile=request.candidate_profile,
            )
            engine = "python-docx"
            media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ext = "docx"
    else:
        if fmt == "pdf":
            content, engine = ATSResumeExporter.export_cover_letter_pdf(
                request.cover_letter,
                candidate_name=cand_name,
                contact_line=contact_line,
                job_title=request.job_title,
                company=request.company,
            )
            media_type = "application/pdf"
            ext = "pdf"
        else:
            content = ATSResumeExporter.export_cover_letter_docx(
                request.cover_letter,
                candidate_name=cand_name,
                contact_line=contact_line,
                job_title=request.job_title,
                company=request.company,
            )
            engine = "python-docx"
            media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ext = "docx"

    slug = "".join(c if c.isalnum() or c in "-_" else "_" for c in f"{request.company}_{doc_type}")
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="agentflow_{slug[:48]}.{ext}"',
            "X-ATS-Export-Engine": engine,
        },
    )


@router.post(
    "/ats-preview",
    response_model=ATSPreviewResponse,
    summary="Generate PDF & DOCX and verify ATS round-trip text extraction",
)
async def preview_ats_parseability(request: ATSPreviewRequest) -> ATSPreviewResponse:
    """Compile PDF/DOCX in memory and return extracted text & ATS layout verification."""
    pdf_bytes, engine = ATSResumeExporter.export_resume_pdf(
        request.tailored_resume,
        job_title=request.job_title,
        company=request.company,
        candidate_profile=request.candidate_profile,
    )
    docx_bytes = ATSResumeExporter.export_resume_docx(
        request.tailored_resume,
        job_title=request.job_title,
        company=request.company,
        candidate_profile=request.candidate_profile,
    )
    cand_name = str(
        (request.tailored_resume or {}).get("candidate_name")
        or (request.candidate_profile or {}).get("full_name")
        or ""
    )
    report = ATSResumeExporter.verify_ats_parseability(
        pdf_bytes=pdf_bytes,
        docx_bytes=docx_bytes,
        candidate_name=cand_name,
    )
    return ATSPreviewResponse(pdf_engine=engine, **report)


@router.get(
    "/{package_id}/download",
    summary="Download a persisted tailored resume or cover letter as PDF or DOCX",
)
async def download_persisted_package_document(
    package_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    doc_type: str = Query("resume", description="'resume' or 'cover_letter'"),
    fmt: str = Query("pdf", alias="format", description="'pdf' or 'docx'"),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """Strictly user-scoped ATS PDF/DOCX download for a persisted package."""
    if doc_type not in ("resume", "cover_letter"):
        raise HTTPException(status_code=400, detail="doc_type must be 'resume' or 'cover_letter'.")
    if fmt not in ("pdf", "docx"):
        raise HTTPException(status_code=400, detail="format must be 'pdf' or 'docx'.")

    repo = ApplicationPackageRepository(session)
    pkg = await repo.get_package(user_id=user_id, package_id=package_id)
    if not pkg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{package_id}' not found.",
        )

    resume_dict = dict(pkg.tailored_resume or {})
    cover_dict = dict(pkg.cover_letter) if pkg.cover_letter else None
    job_title = str(resume_dict.get("job_title") or "Tailored Application")
    company = str(resume_dict.get("organization") or "Company")
    cand_name = str(resume_dict.get("candidate_name") or "Candidate")

    if doc_type == "resume":
        if fmt == "pdf":
            content, _ = ATSResumeExporter.export_resume_pdf(
                resume_dict, job_title=job_title, company=company
            )
            media_type = "application/pdf"
        else:
            content = ATSResumeExporter.export_resume_docx(
                resume_dict, job_title=job_title, company=company
            )
            media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        if fmt == "pdf":
            content, _ = ATSResumeExporter.export_cover_letter_pdf(
                cover_dict, candidate_name=cand_name, job_title=job_title, company=company
            )
            media_type = "application/pdf"
        else:
            content = ATSResumeExporter.export_cover_letter_docx(
                cover_dict, candidate_name=cand_name, job_title=job_title, company=company
            )
            media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in f"{pkg.id}_{doc_type}")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="agentflow_{safe_name}.{fmt}"'},
    )


@router.get(
    "/{package_id}/export",
    summary="Export a persisted application package as a ZIP archive",
)
async def export_persisted_package(
    package_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """Download a persisted package ZIP bundle strictly scoped to user_id."""
    repo = ApplicationPackageRepository(session)
    pkg = await repo.get_package(user_id=user_id, package_id=package_id)
    if not pkg:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{package_id}' not found.",
        )

    resume_dict = dict(pkg.tailored_resume or {})
    zip_bytes = _build_package_zip_bytes(
        package_id=pkg.id,
        user_id=pkg.user_id,
        job_id=pkg.job_id,
        job_title=str(resume_dict.get("job_title") or "Tailored Application"),
        company=str(resume_dict.get("organization") or "Target Company"),
        tailored_resume=resume_dict,
        cover_letter=dict(pkg.cover_letter) if pkg.cover_letter else None,
        form_answers=dict(pkg.form_answers or {}),
        email_drafts=[],
        warnings=list(pkg.unsupported_claim_warnings or []),
        is_user_approved=bool(pkg.is_user_approved),
    )
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in pkg.id)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="agentflow_{safe_name}.zip"'},
    )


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
