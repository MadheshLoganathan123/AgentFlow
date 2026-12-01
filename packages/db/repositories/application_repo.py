import uuid
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.application import ApplicationResult, ApplicationStatus
from packages.db.base import utc_now
from packages.db.models import ApplicationEventModel, ApplicationModel


class InvalidLifecycleTransitionError(ValueError):
    """Raised when an application attempts a disallowed status lifecycle transition."""


class DuplicateApplicationError(ValueError):
    """Raised when attempting to create a duplicate active application for the same user & job."""


# Authoritative lifecycle state machine:
#   draft -> ready_for_review -> user_confirmed -> submitted | handoff_required | failed
# Only safe preparation transitions return failed -> ready_for_review/draft;
# direct jumps from draft/ready_for_review to submitted/handoff_required are strictly forbidden.
ALLOWED_APPLICATION_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    ApplicationStatus.DRAFT.value: frozenset({
        ApplicationStatus.READY_FOR_REVIEW.value,
        ApplicationStatus.FAILED.value,
        ApplicationStatus.WITHDRAWN.value,
    }),
    ApplicationStatus.READY_FOR_REVIEW.value: frozenset({
        ApplicationStatus.USER_CONFIRMED.value,
        ApplicationStatus.DRAFT.value,
        ApplicationStatus.FAILED.value,
        ApplicationStatus.WITHDRAWN.value,
    }),
    ApplicationStatus.USER_CONFIRMED.value: frozenset({
        ApplicationStatus.SUBMITTED.value,
        ApplicationStatus.HANDOFF_REQUIRED.value,
        ApplicationStatus.FAILED.value,
        ApplicationStatus.WITHDRAWN.value,
    }),
    ApplicationStatus.HANDOFF_REQUIRED.value: frozenset({
        ApplicationStatus.SUBMITTED.value,
        ApplicationStatus.READY_FOR_REVIEW.value,
        ApplicationStatus.WITHDRAWN.value,
    }),
    ApplicationStatus.FAILED.value: frozenset({
        ApplicationStatus.READY_FOR_REVIEW.value,
        ApplicationStatus.DRAFT.value,
        ApplicationStatus.WITHDRAWN.value,
    }),
    ApplicationStatus.SUBMITTED.value: frozenset({
        ApplicationStatus.WITHDRAWN.value,
    }),
    ApplicationStatus.WITHDRAWN.value: frozenset(),
}

ALLOWED_INITIAL_STATUSES: FrozenSet[str] = frozenset({
    ApplicationStatus.DRAFT.value,
    ApplicationStatus.READY_FOR_REVIEW.value,
})

ACTIVE_SUBMISSION_STATUSES: FrozenSet[str] = frozenset({
    ApplicationStatus.USER_CONFIRMED.value,
    ApplicationStatus.SUBMITTED.value,
})


def _normalize_status(value: str | ApplicationStatus) -> str:
    return value.value if isinstance(value, ApplicationStatus) else str(value).strip()


class ApplicationRepository:
    """
    Authoritative DB repository for `ApplicationModel` and `ApplicationEventModel`.

    Enforces:
    - Strict `user_id` multi-tenant isolation on every read, mutation, and event lookup.
    - Database-backed idempotency key deduplication so duplicate clicks return the
      existing application instead of creating duplicates or re-submitting.
    - Explicit lifecycle transition validation (`user_confirmed` gate required before
      `submitted` or `handoff_required`).
    - Append-only `ApplicationEventModel` audit timeline for every transition.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def _append_event(
        self,
        application_id: str,
        event_type: str,
        from_status: Optional[str],
        to_status: Optional[str],
        details: Optional[Dict[str, Any]] = None,
    ) -> ApplicationEventModel:
        event = ApplicationEventModel(
            id=str(uuid.uuid4()),
            application_id=application_id,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            details=details or {},
        )
        self.session.add(event)
        await self.session.flush()
        return event

    async def get_by_id(
        self, user_id: str, application_id: str
    ) -> Optional[ApplicationModel]:
        """Fetch an application by ID, strictly scoped to `user_id`."""
        stmt = select(ApplicationModel).where(
            ApplicationModel.id == application_id,
            ApplicationModel.user_id == user_id,
        )
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def get_by_idempotency_key(
        self, user_id: str, idempotency_key: str
    ) -> Optional[ApplicationModel]:
        """Fetch an application by idempotency key, strictly scoped to `user_id`."""
        stmt = select(ApplicationModel).where(
            ApplicationModel.idempotency_key == idempotency_key,
            ApplicationModel.user_id == user_id,
        )
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def _get_global_by_idempotency_key(
        self, idempotency_key: str
    ) -> Optional[ApplicationModel]:
        stmt = select(ApplicationModel).where(
            ApplicationModel.idempotency_key == idempotency_key
        )
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def get_active_for_job(
        self, user_id: str, job_id: str
    ) -> Optional[ApplicationModel]:
        """
        Return an existing confirmed or submitted application for `(user_id, job_id)`,
        used to block accidental duplicate applications across distinct packages.
        """
        stmt = (
            select(ApplicationModel)
            .where(
                ApplicationModel.user_id == user_id,
                ApplicationModel.job_id == job_id,
                ApplicationModel.status.in_(list(ACTIVE_SUBMISSION_STATUSES)),
            )
            .order_by(desc(ApplicationModel.updated_at))
            .limit(1)
        )
        res = await self.session.execute(stmt)
        return res.scalar_one_or_none()

    async def get_submitted_or_confirmed_job_ids(self, user_id: str) -> List[str]:
        """List job IDs with confirmed or submitted applications strictly scoped to `user_id`."""
        stmt = select(ApplicationModel.job_id).where(
            ApplicationModel.user_id == user_id,
            ApplicationModel.status.in_(list(ACTIVE_SUBMISSION_STATUSES)),
        )
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    async def list_for_user(
        self,
        user_id: str,
        status: Optional[str | ApplicationStatus] = None,
        job_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[ApplicationModel]:
        """List applications owned by `user_id`, optionally filtered by status or job."""
        stmt = select(ApplicationModel).where(ApplicationModel.user_id == user_id)
        if status is not None:
            stmt = stmt.where(ApplicationModel.status == _normalize_status(status))
        if job_id is not None:
            stmt = stmt.where(ApplicationModel.job_id == job_id)
        stmt = stmt.order_by(desc(ApplicationModel.updated_at)).limit(limit).offset(offset)
        res = await self.session.execute(stmt)
        return list(res.scalars().all())

    async def create_or_get_application(
        self,
        user_id: str,
        job_id: str,
        destination_domain: str,
        destination_url: str,
        idempotency_key: str,
        package_id: Optional[str] = None,
        initial_status: str | ApplicationStatus = ApplicationStatus.DRAFT,
        submitted_payload: Optional[Dict[str, Any]] = None,
        allow_duplicate_for_job: bool = False,
        application_id: Optional[str] = None,
    ) -> Tuple[ApplicationModel, bool]:
        """
        Idempotently create an application or return the existing row matching `idempotency_key`.
        Returns `(application_model, created)`.
        """
        if not (idempotency_key or "").strip():
            raise ValueError("idempotency_key must be non-empty.")

        norm_status = _normalize_status(initial_status)
        if norm_status not in ALLOWED_INITIAL_STATUSES:
            raise InvalidLifecycleTransitionError(
                f"Initial application status must be one of {sorted(ALLOWED_INITIAL_STATUSES)}, "
                f"got {norm_status!r}."
            )

        existing = await self._get_global_by_idempotency_key(idempotency_key)
        if existing:
            if existing.user_id != user_id:
                raise PermissionError("Idempotency key belongs to a different user.")
            return existing, False

        if not allow_duplicate_for_job:
            active = await self.get_active_for_job(user_id=user_id, job_id=job_id)
            if active:
                raise DuplicateApplicationError(
                    f"User already has an active ({active.status}) application for job '{job_id}'."
                )

        new_app = ApplicationModel(
            id=application_id or str(uuid.uuid4()),
            user_id=user_id,
            job_id=job_id,
            package_id=package_id,
            status=norm_status,
            destination_domain=destination_domain,
            destination_url=destination_url,
            idempotency_key=idempotency_key,
            submitted_payload=submitted_payload or {},
        )

        try:
            async with self.session.begin_nested():
                self.session.add(new_app)
                await self.session.flush()
        except IntegrityError:
            # Handle race condition on unique idempotency_key cleanly without losing session state
            raced = await self._get_global_by_idempotency_key(idempotency_key)
            if raced:
                if raced.user_id != user_id:
                    raise PermissionError("Idempotency key belongs to a different user.") from None
                return raced, False
            raise

        await self._append_event(
            application_id=new_app.id,
            event_type="application_created",
            from_status=None,
            to_status=norm_status,
            details={
                "job_id": job_id,
                "package_id": package_id,
                "destination_domain": destination_domain,
                "idempotency_key": idempotency_key,
            },
        )
        return new_app, True

    async def transition_status(
        self,
        user_id: str,
        application_id: str,
        to_status: str | ApplicationStatus,
        event_type: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        submitted_payload: Optional[Dict[str, Any]] = None,
        failure_reason: Optional[str] = None,
        handoff_url: Optional[str] = None,
        handoff_instructions: Optional[str] = None,
    ) -> Optional[ApplicationModel]:
        """
        Atomically transition an application's status if permitted by the lifecycle state machine,
        strictly scoped to `user_id`, and append an immutable `ApplicationEventModel` entry.
        """
        app = await self.get_by_id(user_id=user_id, application_id=application_id)
        if not app:
            return None

        current_status = app.status
        target_status = _normalize_status(to_status)
        allowed_targets = ALLOWED_APPLICATION_TRANSITIONS.get(current_status, frozenset())

        if target_status not in allowed_targets:
            raise InvalidLifecycleTransitionError(
                f"Disallowed application status transition: {current_status!r} -> {target_status!r}."
            )

        now = utc_now()
        app.status = target_status
        app.updated_at = now

        if target_status == ApplicationStatus.USER_CONFIRMED.value:
            app.user_confirmed_at = now
        elif target_status == ApplicationStatus.SUBMITTED.value:
            app.submitted_at = now
            app.failure_reason = None
        elif target_status in (
            ApplicationStatus.READY_FOR_REVIEW.value,
            ApplicationStatus.DRAFT.value,
        ):
            app.failure_reason = None

        if submitted_payload is not None:
            app.submitted_payload = submitted_payload
        if failure_reason is not None:
            app.failure_reason = failure_reason
        if handoff_url is not None:
            app.handoff_url = handoff_url
        if handoff_instructions is not None:
            app.handoff_instructions = handoff_instructions

        await self.session.flush()

        await self._append_event(
            application_id=app.id,
            event_type=event_type or f"status_{target_status}",
            from_status=current_status,
            to_status=target_status,
            details=details or {},
        )
        return app

    async def mark_ready_for_review(
        self,
        user_id: str,
        application_id: str,
        preview_payload: Optional[Dict[str, Any]] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> Optional[ApplicationModel]:
        """Transition `draft` (or safely reset `failed`/`handoff_required`) to `ready_for_review`."""
        return await self.transition_status(
            user_id=user_id,
            application_id=application_id,
            to_status=ApplicationStatus.READY_FOR_REVIEW,
            event_type="readiness_verified",
            details=details or {"has_preview_payload": preview_payload is not None},
            submitted_payload=preview_payload,
        )

    async def confirm_application(
        self,
        user_id: str,
        application_id: str,
        expected_destination_domain: str,
        submitted_payload: Optional[Dict[str, Any]] = None,
        confirmation_note: Optional[str] = None,
    ) -> Optional[ApplicationModel]:
        """
        Explicit per-job confirmation gate (`ready_for_review` -> `user_confirmed`).
        Verifies the confirmed destination domain matches the stored application record.
        """
        app = await self.get_by_id(user_id=user_id, application_id=application_id)
        if not app:
            return None

        if app.destination_domain.lower() != (expected_destination_domain or "").strip().lower():
            raise ValueError(
                f"Confirmation destination mismatch: expected {app.destination_domain!r}, "
                f"got {expected_destination_domain!r}."
            )

        return await self.transition_status(
            user_id=user_id,
            application_id=application_id,
            to_status=ApplicationStatus.USER_CONFIRMED,
            event_type="user_confirmed",
            details={
                "destination_domain": app.destination_domain,
                "confirmation_note": confirmation_note,
            },
            submitted_payload=submitted_payload,
        )

    async def record_submission_result(
        self,
        user_id: str,
        application_id: str,
        result: ApplicationResult,
    ) -> Optional[ApplicationModel]:
        """
        Persist the outcome of an adapter `submit()` execution (`submitted`, `handoff_required`,
        or `failed`). Strictly requires prior `user_confirmed` (or `handoff_required` completion).
        """
        if result.status not in (
            ApplicationStatus.SUBMITTED,
            ApplicationStatus.HANDOFF_REQUIRED,
            ApplicationStatus.FAILED,
        ):
            raise InvalidLifecycleTransitionError(
                f"Submission result status cannot be {result.status.value!r}."
            )

        return await self.transition_status(
            user_id=user_id,
            application_id=application_id,
            to_status=result.status,
            event_type=f"submission_{result.status.value}",
            details={
                "destination": result.destination,
                "idempotency_key": result.idempotency_key,
                "submitted_artifacts": list(result.submitted_artifacts or []),
                "failure_reason": result.failure_reason,
                "handoff_url": result.handoff_url,
            },
            submitted_payload={
                "fields": dict(result.submitted_fields or {}),
                "artifacts": list(result.submitted_artifacts or []),
                "destination": result.destination,
                "idempotency_key": result.idempotency_key,
            },
            failure_reason=result.failure_reason,
            handoff_url=result.handoff_url,
            handoff_instructions=result.handoff_instructions,
        )

    async def reset_for_safe_retry(
        self,
        user_id: str,
        application_id: str,
        reason: Optional[str] = None,
    ) -> Optional[ApplicationModel]:
        """
        Allow retrying ONLY safe preparation states (`failed` or `handoff_required` -> `ready_for_review`).
        Never retries an already `submitted`, `user_confirmed`, or `withdrawn` application.
        """
        app = await self.get_by_id(user_id=user_id, application_id=application_id)
        if not app:
            return None

        if app.status not in (
            ApplicationStatus.FAILED.value,
            ApplicationStatus.HANDOFF_REQUIRED.value,
        ):
            raise InvalidLifecycleTransitionError(
                f"Safe retry not allowed from status {app.status!r}; "
                "mutating submissions are never blindly retried."
            )

        return await self.transition_status(
            user_id=user_id,
            application_id=application_id,
            to_status=ApplicationStatus.READY_FOR_REVIEW,
            event_type="safe_preparation_retry",
            details={"reason": reason or "Re-running safe preparation checks"},
        )

    async def withdraw_application(
        self,
        user_id: str,
        application_id: str,
        reason: Optional[str] = None,
    ) -> Optional[ApplicationModel]:
        """Withdraw an application (irreversible terminal transition)."""
        return await self.transition_status(
            user_id=user_id,
            application_id=application_id,
            to_status=ApplicationStatus.WITHDRAWN,
            event_type="application_withdrawn",
            details={"reason": reason or "Withdrawn by candidate"},
        )

    async def get_events(
        self, user_id: str, application_id: str
    ) -> List[ApplicationEventModel]:
        """
        Retrieve chronological `ApplicationEventModel` audit trail for an application,
        strictly enforcing `user_id` ownership before returning any events.
        """
        app = await self.get_by_id(user_id=user_id, application_id=application_id)
        if not app:
            return []

        stmt = (
            select(ApplicationEventModel)
            .where(ApplicationEventModel.application_id == application_id)
            .order_by(ApplicationEventModel.created_at.asc())
        )
        res = await self.session.execute(stmt)
        return list(res.scalars().all())
