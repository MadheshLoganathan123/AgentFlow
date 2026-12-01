from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from packages.contracts.application import (
    AdapterDescriptor,
    AdapterSupportStatus,
    ApplicationAttachment,
    ApplicationFieldMapping,
    ApplicationResult,
)
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile

# Known indicators that must trigger an immediate safe external handoff instead of any bypass attempt.
SAFETY_HANDOFF_KEYWORDS: Dict[str, str] = {
    "captcha": "CAPTCHA verification detected on target portal",
    "recaptcha": "reCAPTCHA challenge detected on target portal",
    "hcaptcha": "hCaptcha challenge detected on target portal",
    "turnstile": "Cloudflare Turnstile anti-bot check detected",
    "anti-bot": "Anti-bot gate detected on target portal",
    "bot protection": "Bot protection challenge detected on target portal",
    "login_required": "Applicant account login required on target portal",
    "sign in to apply": "Portal requires interactive account sign-in before applying",
    "unsupported_field": "Portal contains custom fields unsupported by automated fill",
    "paywall": "Portal gated behind paywall or restriction",
}


def extract_destination_domain(url: str) -> str:
    """Extract normalized lowercase hostname from an HTTP(S) URL."""
    parsed = urlparse((url or "").strip())
    return (parsed.netloc or "").lower().split(":")[0]


def detect_safety_obstacle(
    destination_url: str,
    job: Optional[JobListing] = None,
    runtime_flags: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """
    Detect CAPTCHA, login challenges, anti-bot controls, or unsupported portal flags.
    AgentFlow never bypasses these controls; callers must stop and return a safe handoff.
    """
    flags = runtime_flags or {}
    if flags.get("captcha_detected"):
        return SAFETY_HANDOFF_KEYWORDS["captcha"]
    if flags.get("login_required"):
        return SAFETY_HANDOFF_KEYWORDS["login_required"]
    if flags.get("anti_bot_detected"):
        return SAFETY_HANDOFF_KEYWORDS["anti-bot"]
    if flags.get("unsupported_fields"):
        return SAFETY_HANDOFF_KEYWORDS["unsupported_field"]

    haystack_parts = [destination_url or ""]
    if job is not None:
        haystack_parts.append(job.description_text or "")
        for k, v in (job.extra_metadata or {}).items():
            haystack_parts.append(f"{k}:{v}")

    combined = " ".join(haystack_parts).lower()
    for marker, reason in SAFETY_HANDOFF_KEYWORDS.items():
        if marker in combined:
            return reason
    return None


def build_standard_field_mappings(
    candidate: CandidateProfile,
    job: JobListing,
    tailored_resume: Optional[Dict[str, Any]] = None,
    cover_letter: Optional[Dict[str, Any]] = None,
    form_answers: Optional[Dict[str, str]] = None,
) -> Tuple[List[ApplicationFieldMapping], List[ApplicationAttachment]]:
    """
    Map verified candidate profile fields and tailored documents into a normalized
    pre-submission field list and attachment list shared across adapters.
    """
    fields: List[ApplicationFieldMapping] = [
        ApplicationFieldMapping(
            field_name="full_name",
            label="Full Name",
            value=candidate.full_name,
            source="profile",
            required=True,
            is_missing=not bool((candidate.full_name or "").strip()),
        ),
        ApplicationFieldMapping(
            field_name="email",
            label="Email Address",
            value=candidate.email,
            source="profile",
            required=True,
            is_missing=not bool((candidate.email or "").strip()),
        ),
        ApplicationFieldMapping(
            field_name="phone",
            label="Phone Number",
            value=candidate.phone,
            source="profile",
            required=False,
            is_missing=False,
        ),
        ApplicationFieldMapping(
            field_name="location",
            label="Current Location",
            value=candidate.primary_location,
            source="profile",
            required=False,
            is_missing=False,
        ),
        ApplicationFieldMapping(
            field_name="work_authorization",
            label="Work Authorization",
            value=candidate.work_authorization,
            source="profile",
            required=True,
            is_missing=not bool((candidate.work_authorization or "").strip()),
        ),
        ApplicationFieldMapping(
            field_name="target_role",
            label="Target Role",
            value=f"{job.title} @ {job.organization}",
            source="package",
            required=True,
            is_missing=False,
        ),
    ]

    for idx, (question, answer) in enumerate((form_answers or {}).items(), start=1):
        fields.append(
            ApplicationFieldMapping(
                field_name=f"question_{idx}",
                label=question,
                value=answer,
                source="package",
                required=True,
                is_missing=not bool((answer or "").strip()),
            )
        )

    attachments: List[ApplicationAttachment] = []
    if tailored_resume:
        resume_text = (
            tailored_resume.get("full_markdown_text")
            or tailored_resume.get("content_text")
            or ""
        )
        safe_org = "".join(c if c.isalnum() else "_" for c in job.organization).strip("_") or "role"
        attachments.append(
            ApplicationAttachment(
                attachment_type="resume",
                filename=f"Resume_{safe_org}.md",
                content_format="markdown",
                size_bytes=len(resume_text.encode("utf-8")),
                is_verified=bool(resume_text.strip()),
            )
        )

    if cover_letter:
        cover_text = cover_letter.get("full_text") or cover_letter.get("content_text") or ""
        safe_org = "".join(c if c.isalnum() else "_" for c in job.organization).strip("_") or "role"
        attachments.append(
            ApplicationAttachment(
                attachment_type="cover_letter",
                filename=f"CoverLetter_{safe_org}.md",
                content_format="markdown",
                size_bytes=len(cover_text.encode("utf-8")),
                is_verified=bool(cover_text.strip()),
            )
        )

    return fields, attachments


class BaseApplicationAdapter(ABC):
    """
    Abstract base interface for all application submission/handoff adapters.
    Subclasses must never bypass CAPTCHAs, login challenges, or anti-bot protections,
    and must never submit without explicit per-job user confirmation.
    """

    adapter_name: str
    adapter_type: str
    supported_domains: List[str]
    supports_auto_fill: bool = False
    never_bypass_captcha: bool = True

    @abstractmethod
    def describe(self) -> AdapterDescriptor:
        """Return static capability descriptor for API/UI discovery."""

    @abstractmethod
    def supports_url(self, destination_url: str) -> bool:
        """Return True if this adapter handles the destination URL."""

    @abstractmethod
    def evaluate_support_status(
        self,
        destination_url: str,
        job: Optional[JobListing] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> AdapterSupportStatus:
        """Determine whether assisted submission is supported or handoff is required."""

    @abstractmethod
    def prepare_fields(
        self,
        candidate: CandidateProfile,
        job: JobListing,
        tailored_resume: Optional[Dict[str, Any]] = None,
        cover_letter: Optional[Dict[str, Any]] = None,
        form_answers: Optional[Dict[str, str]] = None,
    ) -> Tuple[List[ApplicationFieldMapping], List[ApplicationAttachment]]:
        """Map verified candidate & package data into target portal fields and attachments."""

    @abstractmethod
    async def submit(
        self,
        application_id: str,
        candidate: CandidateProfile,
        job: JobListing,
        destination_url: str,
        idempotency_key: str,
        user_confirmed: bool,
        tailored_resume: Optional[Dict[str, Any]] = None,
        cover_letter: Optional[Dict[str, Any]] = None,
        form_answers: Optional[Dict[str, str]] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> ApplicationResult:
        """
        Execute assisted submission OR return a safe external handoff result.
        Must fail safely if `user_confirmed` is False or `idempotency_key` is missing.
        """
