import hashlib
from typing import Any, Dict, List, Optional, Sequence

from packages.contracts.application import (
    AdapterSupportStatus,
    ApplicationPreview,
    ApplicationReadiness,
    ReadinessBlocker,
)
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from services.api.services.application_adapters import (
    ApplicationAdapterRegistry,
    default_application_adapter_registry,
    detect_safety_obstacle,
    extract_destination_domain,
)

# Phrases indicating an unconfirmed placeholder answer that must block submission.
UNRESOLVED_ANSWER_MARKERS = (
    "[user input required]",
    "requires user input",
    "todo",
    "tbd",
)


def compute_application_idempotency_key(
    user_id: str,
    job_id: str,
    package_id: Optional[str],
    destination_domain: str,
) -> str:
    """
    Compute a deterministic idempotency key tied to user, job, approved package,
    and destination domain so duplicate clicks never create duplicate applications.
    """
    raw = f"{user_id}|{job_id}|{package_id or 'inline'}|{destination_domain.lower()}"
    return f"app_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:28]}"


class ApplicationReadinessService:
    """
    Agent Role 5 — Application Readiness Agent.

    Validates all prerequisites before an application can be confirmed or submitted:
    1. Required candidate contact and work authorization fields.
    2. Attachment presence & verified content (tailored resume / cover letter).
    3. Application question answer consistency & unresolved user-input placeholders.
    4. Duplicate application prevention against already submitted/confirmed jobs.
    5. Destination domain validity and CAPTCHA/anti-bot/login obstacle detection.
    6. Candidate excluded-organization preferences and unsupported-claim warnings.

    Default invariant: `is_ready_for_submission` is False whenever any blocker exists.
    """

    def __init__(
        self,
        adapter_registry: Optional[ApplicationAdapterRegistry] = None,
    ) -> None:
        self.adapter_registry = adapter_registry or default_application_adapter_registry

    async def check_readiness(
        self,
        candidate: CandidateProfile,
        job: JobListing,
        tailored_resume: Optional[Dict[str, Any]] = None,
        cover_letter: Optional[Dict[str, Any]] = None,
        form_answers: Optional[Dict[str, str]] = None,
        unsupported_claim_warnings: Optional[Sequence[str]] = None,
        is_package_approved: bool = True,
        excluded_organizations: Optional[Sequence[str]] = None,
        existing_submitted_job_ids: Optional[Sequence[str]] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> ApplicationReadiness:
        """
        Evaluate submission readiness for a specific (candidate, job, package) tuple.
        """
        blockers: List[ReadinessBlocker] = []
        warnings: List[str] = list(unsupported_claim_warnings or [])
        required_actions: List[str] = []

        destination_url = (job.destination_url or job.source_url or "").strip()
        destination_domain = extract_destination_domain(destination_url)

        # 1. Destination URL & protocol check
        if not destination_url or not (
            destination_url.startswith("https://") or destination_url.startswith("http://")
        ) or not destination_domain:
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="destination_url",
                    message="Destination application URL is missing or uses an invalid protocol.",
                    severity="blocker",
                )
            )
            required_actions.append("Provide a valid http(s) destination URL for this job.")

        # 2. Required candidate identity & work authorization
        if not (candidate.full_name or "").strip():
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="candidate.full_name",
                    message="Candidate full name is required before submitting.",
                    severity="blocker",
                )
            )
            required_actions.append("Add your full name to your candidate profile.")

        if not (candidate.email or "").strip():
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="candidate.email",
                    message="Candidate email address is missing.",
                    severity="blocker",
                )
            )
            required_actions.append("Add a valid contact email address to your profile.")

        if not (candidate.work_authorization or "").strip():
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="candidate.work_authorization",
                    message="Work authorization status is unconfirmed and required by application forms.",
                    severity="blocker",
                )
            )
            required_actions.append("Confirm your work authorization in Profile & Onboarding.")

        if not candidate.is_profile_confirmed:
            warnings.append(
                "Candidate profile has not been formally confirmed; double-check all facts before submitting."
            )

        # 3. Duplicate submission guard
        job_id = job.id or ""
        if job_id and existing_submitted_job_ids and job_id in set(existing_submitted_job_ids):
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="duplicate_application",
                    message=f"An active application for job '{job_id}' already exists.",
                    severity="blocker",
                )
            )
            required_actions.append("Review your existing application instead of submitting twice.")

        # 4. Excluded organization preference check
        if excluded_organizations:
            from services.api.services.normalizer import JobNormalizerService

            raw_org = (job.organization or "").strip().lower()
            norm_org = JobNormalizerService.normalize_organization(job.organization or "").strip().lower()
            excluded_raw = {org.strip().lower() for org in excluded_organizations if org.strip()}
            excluded_norm = {
                JobNormalizerService.normalize_organization(org).strip().lower()
                for org in excluded_organizations
                if org.strip()
            }
            if raw_org in excluded_raw or (norm_org and norm_org in excluded_norm):
                blockers.append(
                    ReadinessBlocker(
                        field_or_rule="user_preference.excluded_organization",
                        message=f"Organization '{job.organization}' is in your excluded organizations list.",
                        severity="blocker",
                    )
                )
                required_actions.append(
                    f"Remove '{job.organization}' from excluded organizations or dismiss this job."
                )

        # 5. Tailored resume attachment check
        if not tailored_resume:
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="tailored_resume",
                    message="A tailored resume attachment is required in the application package.",
                    severity="blocker",
                )
            )
            required_actions.append("Generate and approve a tailored resume package first.")
        else:
            resume_text = (
                tailored_resume.get("full_markdown_text")
                or tailored_resume.get("content_text")
                or ""
            ).strip()
            if not resume_text:
                blockers.append(
                    ReadinessBlocker(
                        field_or_rule="tailored_resume.content",
                        message="Tailored resume content is empty.",
                        severity="blocker",
                    )
                )
                required_actions.append("Regenerate a non-empty tailored resume before submission.")
            resume_warnings = tailored_resume.get("unsupported_claim_warnings") or []
            for w in resume_warnings:
                if w not in warnings:
                    warnings.append(w)

        if not is_package_approved:
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="package_approval",
                    message="Application package has not been reviewed and approved by the candidate.",
                    severity="blocker",
                )
            )
            required_actions.append("Approve the tailored resume and cover letter package.")

        # 6. Form answer completeness & consistency
        for q, ans in (form_answers or {}).items():
            ans_clean = (ans or "").strip()
            ans_lower = ans_clean.lower()
            if not ans_clean or any(marker in ans_lower for marker in UNRESOLVED_ANSWER_MARKERS):
                blockers.append(
                    ReadinessBlocker(
                        field_or_rule=f"form_answer:{q[:40]}",
                        message=f"Application question requires candidate input: '{q}'",
                        severity="blocker",
                    )
                )
                required_actions.append(f"Provide a complete answer for: '{q}'")

        # 7. CAPTCHA / login / anti-bot warning (triggers handoff fallback rather than automated bypass)
        obstacle = detect_safety_obstacle(
            destination_url, job=job, runtime_flags=runtime_flags
        )
        if obstacle:
            warnings.append(
                f"{obstacle}. AgentFlow will switch to safe manual handoff instead of automated submission."
            )

        # 8. Job active check
        if not job.is_active:
            blockers.append(
                ReadinessBlocker(
                    field_or_rule="job.is_active",
                    message="This job listing is marked inactive or closed.",
                    severity="blocker",
                )
            )
            required_actions.append("Verify whether this role is still accepting applications.")

        is_ready = len(blockers) == 0
        summary = (
            f"Ready for explicit per-job confirmation to apply for '{job.title}' at "
            f"{job.organization} ({destination_domain or 'unknown-domain'})."
            if is_ready
            else f"Submission blocked ({len(blockers)} blocker(s)) for '{job.title}' at {job.organization}."
        )

        return ApplicationReadiness(
            model_version="readiness_agent:v1",
            prompt_version="deterministic_rules:v1",
            is_ready_for_submission=is_ready,
            destination_domain=destination_domain or "unknown",
            blockers=blockers,
            warnings=warnings,
            confirmation_summary=summary,
            required_user_actions=required_actions,
        )

    async def build_preview(
        self,
        candidate: CandidateProfile,
        job: JobListing,
        package_id: Optional[str] = None,
        tailored_resume: Optional[Dict[str, Any]] = None,
        cover_letter: Optional[Dict[str, Any]] = None,
        form_answers: Optional[Dict[str, str]] = None,
        unsupported_claim_warnings: Optional[Sequence[str]] = None,
        is_package_approved: bool = True,
        excluded_organizations: Optional[Sequence[str]] = None,
        existing_submitted_job_ids: Optional[Sequence[str]] = None,
        preferred_adapter: Optional[str] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> ApplicationPreview:
        """
        Assemble the full pre-submission preview screen payload showing destination,
        adapter selection, mapped fields, answers, attachments, blockers, and idempotency key.
        """
        destination_url = (job.destination_url or job.source_url or "").strip()
        destination_domain = extract_destination_domain(destination_url) or "unknown"
        job_id = job.id or "job_inline"

        readiness = await self.check_readiness(
            candidate=candidate,
            job=job,
            tailored_resume=tailored_resume,
            cover_letter=cover_letter,
            form_answers=form_answers,
            unsupported_claim_warnings=unsupported_claim_warnings,
            is_package_approved=is_package_approved,
            excluded_organizations=excluded_organizations,
            existing_submitted_job_ids=existing_submitted_job_ids,
            runtime_flags=runtime_flags,
        )

        adapter = self.adapter_registry.select_adapter(
            destination_url=destination_url,
            preferred_adapter=preferred_adapter,
        )
        support_status = adapter.evaluate_support_status(
            destination_url=destination_url,
            job=job,
            runtime_flags=runtime_flags,
        )
        if not readiness.is_ready_for_submission:
            support_status = AdapterSupportStatus.BLOCKED

        fields, attachments = adapter.prepare_fields(
            candidate=candidate,
            job=job,
            tailored_resume=tailored_resume,
            cover_letter=cover_letter,
            form_answers=form_answers,
        )

        idempotency_key = compute_application_idempotency_key(
            user_id=candidate.user_id,
            job_id=job_id,
            package_id=package_id,
            destination_domain=destination_domain,
        )

        handoff_instructions = None
        if support_status == AdapterSupportStatus.HANDOFF_REQUIRED:
            handoff_instructions = (
                f"Portal '{destination_domain}' requires safe manual handoff via {destination_url}. "
                "Review your prepared fields and attachments, then confirm to open the external handoff package."
            )

        return ApplicationPreview(
            model_version="readiness_agent:v1",
            prompt_version="preview_assembler:v1",
            job_id=job_id,
            job_title=job.title,
            organization=job.organization,
            package_id=package_id,
            destination_domain=destination_domain,
            destination_url=destination_url,
            adapter_name=adapter.adapter_name,
            support_status=support_status,
            is_supported_adapter=(support_status == AdapterSupportStatus.SUPPORTED),
            idempotency_key=idempotency_key,
            fields=fields,
            answers=dict(form_answers or {}),
            attachments=attachments,
            warnings=readiness.warnings,
            blockers=readiness.blockers,
            readiness=readiness,
            confirmation_prompt=(
                f"Review and submit application for {job.title} at {job.organization} "
                f"(destination: {destination_domain}). Action applies strictly to this single job."
            ),
            handoff_instructions=handoff_instructions,
        )
