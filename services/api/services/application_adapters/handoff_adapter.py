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
)


class ExternalHandoffAdapter(BaseApplicationAdapter):
    """
    Universal safe fallback adapter for external/arbitrary career sites.
    AgentFlow does not perform autonomous browser navigation on unsupported sites;
    instead it assembles the complete pre-filled payload, attachments, and clear
    manual handoff instructions + external destination link.
    """

    adapter_name: str = "external_handoff_adapter"
    adapter_type: str = "external_handoff"
    supported_domains: List[str] = ["*"]
    supports_auto_fill: bool = False
    never_bypass_captcha: bool = True

    def describe(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            adapter_name=self.adapter_name,
            adapter_type=self.adapter_type,
            supported_domains=list(self.supported_domains),
            supports_auto_fill=False,
            requires_explicit_confirmation=True,
            never_bypass_captcha=True,
            description=(
                "Safe external-handoff fallback adapter for arbitrary employer career sites. "
                "Prepares fields, answers, and attachments for manual completion via external link."
            ),
        )

    def supports_url(self, destination_url: str) -> bool:
        normalized = (destination_url or "").strip().lower()
        return normalized.startswith("https://") or normalized.startswith("http://")

    def evaluate_support_status(
        self,
        destination_url: str,
        job: Optional[JobListing] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> AdapterSupportStatus:
        if not self.supports_url(destination_url):
            return AdapterSupportStatus.BLOCKED
        return AdapterSupportStatus.HANDOFF_REQUIRED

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
                    "Handoff requires explicit per-job user confirmation before recording."
                ),
            )

        if not self.supports_url(destination_url):
            return ApplicationResult(
                application_id=application_id,
                status=ApplicationStatus.FAILED,
                destination=destination_url,
                idempotency_key=idempotency_key,
                failure_reason="Invalid destination URL protocol; must be http:// or https://.",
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

        obstacle = detect_safety_obstacle(destination_url, job=job, runtime_flags=runtime_flags)
        obstacle_note = f" Detected gate: {obstacle}." if obstacle else ""

        return ApplicationResult(
            application_id=application_id,
            status=ApplicationStatus.HANDOFF_REQUIRED,
            destination=destination_url,
            idempotency_key=idempotency_key,
            submitted_fields=submitted_fields,
            submitted_artifacts=submitted_artifacts,
            failure_reason=obstacle,
            handoff_url=destination_url,
            handoff_instructions=(
                f"External manual handoff prepared for {job.title} at {job.organization}.{obstacle_note} "
                f"1. Open {destination_url} directly in your browser. "
                f"2. Upload your prepared attachments ({', '.join(submitted_artifacts) or 'tailored resume'}). "
                f"3. Paste your verified profile fields and approved question answers, then submit manually."
            ),
        )
