from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from packages.contracts.base import EvidenceReference, VersionedBaseModel, utc_now


class ApplicationStatus(str, Enum):
    DRAFT = "draft"
    READY_FOR_REVIEW = "ready_for_review"
    USER_CONFIRMED = "user_confirmed"
    SUBMITTED = "submitted"
    HANDOFF_REQUIRED = "handoff_required"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"


class DiffChangeType(str, Enum):
    UNCHANGED = "unchanged"
    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"
    REORDERED = "reordered"


class ResumeSectionDiff(BaseModel):
    """
    Detailed diff for a specific section comparing base resume to tailored variant.
    """
    section_name: str = Field(..., description="e.g. 'summary', 'skills', 'experience', 'education'")
    change_type: DiffChangeType
    original_text: Optional[str] = None
    tailored_text: Optional[str] = None
    explanation: str = Field(default="", description="Explainable rationale for this change")
    evidence_links: List[EvidenceReference] = Field(default_factory=list)


class ResumeDiffAnalysis(BaseModel):
    """
    Overall diff analysis between base candidate resume and tailored resume variant.
    """
    base_word_count: int = 0
    tailored_word_count: int = 0
    emphasized_skills: List[str] = Field(default_factory=list)
    deprioritized_skills: List[str] = Field(default_factory=list)
    section_diffs: List[ResumeSectionDiff] = Field(default_factory=list)
    unsupported_claims: List[str] = Field(default_factory=list)
    change_summary: str = Field(default="", description="High-level narrative of all adjustments made")


class TailoredDocument(BaseModel):
    document_type: str = Field(..., description="'resume', 'cover_letter', 'answers'")
    title: str
    content_text: str
    content_pdf_url: Optional[str] = None
    changed_sections: List[str] = Field(default_factory=list)
    evidence_links: List[EvidenceReference] = Field(default_factory=list)
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    diff_analysis: Optional[ResumeDiffAnalysis] = None
    structured_resume: Optional[Dict[str, Any]] = None


class TailoredResume(VersionedBaseModel):
    """
    Grounded, tailored resume variant matching a specific job posting.
    Guaranteed zero-fabrication: all companies, titles, dates, and metrics are verified.
    """
    job_id: str
    job_title: str
    organization: str
    candidate_name: str
    professional_summary: str
    emphasized_skills: List[str] = Field(default_factory=list)
    other_skills: List[str] = Field(default_factory=list)
    experience_entries: List[Dict[str, Any]] = Field(default_factory=list)
    education_entries: List[Dict[str, Any]] = Field(default_factory=list)
    full_markdown_text: str
    diff_analysis: ResumeDiffAnalysis
    changed_sections: List[str] = Field(default_factory=list)
    evidence_links: List[EvidenceReference] = Field(default_factory=list)
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    is_grounded: bool = True


class CoverLetterParagraph(BaseModel):
    """
    Structured paragraph within a tailored cover letter with provenance evidence.
    """
    paragraph_type: str = Field(..., description="'opening', 'core_competency', 'project_highlight', 'company_alignment', 'closing'")
    text: str
    evidence_links: List[EvidenceReference] = Field(default_factory=list)
    grounded_claims: List[str] = Field(default_factory=list)
    unsupported_claims: List[str] = Field(default_factory=list)


class CoverLetter(VersionedBaseModel):
    """
    Cover letter generated strictly from confirmed candidate facts with provenance citations.
    """
    job_id: str
    job_title: str
    organization: str
    candidate_name: str
    salutation: str = "Dear Hiring Team,"
    paragraphs: List[CoverLetterParagraph] = Field(default_factory=list)
    full_text: str
    evidence_links: List[EvidenceReference] = Field(default_factory=list)
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    quality_score: float = 100.0
    is_grounded: bool = True


class ApplicationQuestionAnswer(BaseModel):
    """
    Answer drafted for an application question with evidence citation or missing-input warning.
    """
    question_id: str
    question: str
    answer: str
    confidence_score: float = 1.0
    evidence_links: List[EvidenceReference] = Field(default_factory=list)
    requires_user_input: bool = False
    missing_evidence_reason: Optional[str] = None
    unsupported_claim_warnings: List[str] = Field(default_factory=list)


class ApplicationQuestionSet(VersionedBaseModel):
    """
    Collection of drafted answers for standard or job-specific application questions.
    """
    job_id: str
    answers: List[ApplicationQuestionAnswer] = Field(default_factory=list)
    total_questions: int = 0
    requires_user_input_count: int = 0
    unsupported_claims_count: int = 0


class ApplicationPackage(VersionedBaseModel):
    """
    Generated application package grounded strictly in confirmed profile facts.
    """
    id: Optional[str] = None
    job_id: str
    user_id: str
    tailored_resume: TailoredDocument
    cover_letter: Optional[TailoredDocument] = None
    form_answers: Dict[str, str] = Field(default_factory=dict)
    unsupported_claim_warnings: List[str] = Field(default_factory=list)
    is_user_approved: bool = False
    approved_at: Optional[datetime] = None


class ReadinessBlocker(BaseModel):
    field_or_rule: str
    message: str
    severity: str = Field(default="blocker", description="'blocker' or 'warning'")


class ApplicationReadiness(VersionedBaseModel):
    """
    Validation check preventing unsafe or incomplete application submissions.
    """
    is_ready_for_submission: bool
    destination_domain: str
    blockers: List[ReadinessBlocker] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    confirmation_summary: str
    required_user_actions: List[str] = Field(default_factory=list)


class ApplicationResult(VersionedBaseModel):
    """
    Authoritative record of submission or external handoff.
    """
    id: Optional[str] = None
    application_id: str
    status: ApplicationStatus
    destination: str
    idempotency_key: str
    submitted_fields: Dict[str, Any] = Field(default_factory=dict)
    submitted_artifacts: List[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=utc_now)
    failure_reason: Optional[str] = None
    handoff_url: Optional[str] = None
    handoff_instructions: Optional[str] = None


class AdapterSupportStatus(str, Enum):
    SUPPORTED = "supported"
    HANDOFF_REQUIRED = "handoff_required"
    BLOCKED = "blocked"


class AdapterDescriptor(BaseModel):
    """
    Metadata describing an available application submission or handoff adapter.
    """
    adapter_name: str
    adapter_type: str = Field(..., description="'assisted_demo' or 'external_handoff'")
    supported_domains: List[str] = Field(default_factory=list)
    supports_auto_fill: bool = False
    requires_explicit_confirmation: bool = True
    never_bypass_captcha: bool = True
    description: str = ""


class ApplicationFieldMapping(BaseModel):
    """
    Single form field mapped from verified candidate/package data for preview before submission.
    """
    field_name: str
    label: str
    value: Optional[str] = None
    source: str = Field(default="profile", description="'profile', 'package', or 'user_input'")
    required: bool = True
    is_missing: bool = False


class ApplicationAttachment(BaseModel):
    """
    Attachment descriptor included in the pre-submission preview payload.
    """
    attachment_type: str = Field(..., description="'resume' or 'cover_letter'")
    filename: str
    content_format: str = Field(default="markdown", description="'pdf', 'docx', or 'markdown'")
    size_bytes: int = 0
    is_verified: bool = True


class ApplicationPreview(VersionedBaseModel):
    """
    Complete pre-submission preview showing destination, mapped fields, answers,
    attachments, readiness blockers/warnings, and deterministic idempotency key.
    """
    job_id: str
    job_title: str
    organization: str
    package_id: Optional[str] = None
    destination_domain: str
    destination_url: str
    adapter_name: str
    support_status: AdapterSupportStatus
    is_supported_adapter: bool
    idempotency_key: str
    fields: List[ApplicationFieldMapping] = Field(default_factory=list)
    answers: Dict[str, str] = Field(default_factory=dict)
    attachments: List[ApplicationAttachment] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    blockers: List[ReadinessBlocker] = Field(default_factory=list)
    readiness: ApplicationReadiness
    confirmation_prompt: str
    handoff_instructions: Optional[str] = None

