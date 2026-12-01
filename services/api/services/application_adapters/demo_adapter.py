from typing import Any, Dict, List, Optional, Tuple

from packages.contracts.application import (
    AdapterDescriptor,
    AdapterSupportStatus,
    ApplicationAttachment,
    ApplicationFieldMapping,
    ApplicationResult,
    ApplicationStatus,
)
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from services.api.services.application_adapters.base import (
    BaseApplicationAdapter,
    build_standard_field_mappings,
    detect_safety_obstacle,
    extract_destination_domain,
)


class DemoApplicationAdapter(BaseApplicationAdapter):
    """
    Reliable demonstration application adapter for supported/allowlisted ATS portals
    (`demo.agentflow.local`, `jobs.lever.co`, `boards.greenhouse.io`).

    Enforces:
    - Explicit per-job user confirmation before any submission action.
    - Non-empty idempotency key to prevent duplicate submissions.
    - Immediate stop & safe handoff (`handoff_required`) on CAPTCHA, login wall,
      anti-bot challenge, or unsupported portal field detection.
    """

    adapter_name: str = "demo_assisted_adapter"
    adapter_type: str = "assisted_demo"
    supported_domains: List[str] = [
        "demo.agentflow.local",
        "jobs.lever.co",
        "boards.greenhouse.io",
    ]
    supports_auto_fill: bool = True
    never_bypass_captcha: bool = True

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            adapter_name=self.adapter_name,
            adapter_type=self.adapter_type,
            supported_domains=list(self.supported_domains),
            supports_auto_fill=True,
            requires_explicit_confirmation=True,
            never_bypass_captcha=True,
            description=(
                "Reliable demonstration adapter supporting pre-fill and deterministic "
                "confirmed submission on allowlisted ATS/demo portals, with automatic "
                "handoff on CAPTCHA, login walls, or unsupported fields."
            ),
        )

    def supports_url(self, destination_url: str) -> bool:
        domain = extract_destination_domain(destination_url)
        return any(
            domain == allowed or domain.endswith(f".{allowed}")
            for allowed in self.supported_domains
        )

    def evaluate_support_status(
        self,
        destination_url: str,
        job: Optional[JobListing] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> AdapterSupportStatus:
        if not self.supports_url(destination_url):
            return AdapterSupportStatus.HANDOFF_REQUIRED
        if detect_safety_obstacle(destination_url, job=job, runtime_flags=runtime_flags):
            return AdapterSupportStatus.HANDOFF_REQUIRED
        return AdapterSupportStatus.SUPPORTED

    def prepare_fields(
        self,
        candidate: CandidateProfile,
        job: JobListing,
        tailored_resume: Optional[Dict[str, Any]] = None,
        cover_letter: Optional[Dict[str, Any]] = None,
        form_answers: Optional[Dict[str, str]] = None,
    ) -> Tuple[List[ApplicationFieldMapping], List[ApplicationAttachment]]:
        return build_standard_field_mappings(
            candidate=candidate,
            job=job,
            tailored_resume=tailored_resume,
            cover_letter=cover_letter,
            form_answers=form_answers,
        )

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
        if not user_confirmed:
            return ApplicationResult(
                application_id=application_id,
                status=ApplicationStatus.FAILED,
                destination=destination_url,
                idempotency_key=idempotency_key or "missing_key",
                failure_reason=(
                    "Submission rejected: explicit per-job user confirmation is required "
                    "for the exact role and destination."
                ),
            )

        if not (idempotency_key or "").strip():
            return ApplicationResult(
                application_id=application_id,
                status=ApplicationStatus.FAILED,
                destination=destination_url,
                idempotency_key="",
                failure_reason="Submission rejected: idempotency_key is required.",
            )

        fields, attachments = self.prepare_fields(
            candidate=candidate,
            job=job,
            tailored_resume=tailored_resume,
            cover_letter=cover_letter,
            form_answers=form_answers,
        )
        submitted_fields = {f.field_name: f.value for f in fields if f.value is not None}
        submitted_artifacts = [a.filename for a in attachments]

        # Never bypass CAPTCHA, login challenges, anti-bot controls, or unsupported URLs.
        obstacle = detect_safety_obstacle(destination_url, job=job, runtime_flags=runtime_flags)
        if obstacle or not self.supports_url(destination_url):
            reason = obstacle or "Destination domain is outside DemoApplicationAdapter allowlist"
            return ApplicationResult(
                application_id=application_id,
                status=ApplicationStatus.HANDOFF_REQUIRED,
                destination=destination_url,
                idempotency_key=idempotency_key,
                submitted_fields=submitted_fields,
                submitted_artifacts=submitted_artifacts,
                failure_reason=reason,
                handoff_url=destination_url,
                handoff_instructions=(
                    f"Safe manual handoff triggered ({reason}). Open {destination_url} in your browser "
                    "and complete submission manually using the prepared resume, cover letter, and answers."
                ),
            )

        missing_required = [f.field_name for f in fields if f.required and f.is_missing]
        if missing_required:
            return ApplicationResult(
                application_id=application_id,
                status=ApplicationStatus.FAILED,
                destination=destination_url,
                idempotency_key=idempotency_key,
                submitted_fields=submitted_fields,
                submitted_artifacts=submitted_artifacts,
                failure_reason=(
                    "Missing required candidate fields: " + ", ".join(missing_required)
                ),
            )

        return ApplicationResult(
            application_id=application_id,
            status=ApplicationStatus.SUBMITTED,
            destination=destination_url,
            idempotency_key=idempotency_key,
            submitted_fields=submitted_fields,
            submitted_artifacts=submitted_artifacts,
            handoff_url=None,
            handoff_instructions=None,
        )
