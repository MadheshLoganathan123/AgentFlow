from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.application import ApplicationStatus
from packages.db.models import (
    AgentRunModel,
    ApplicationModel,
    WorkflowCheckpointModel,
)
from packages.db.repositories.audit_repo import AuditEventRepository
from packages.db.session import get_async_session
from services.api.config import settings
from services.api.services.security import default_model_budget, default_rate_limiter

router = APIRouter(
    prefix="/api/v1/audit",
    tags=["Audit Telemetry & User Notifications"],
)


class AgentRunResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: str
    workflow_id: str
    agent_name: str
    model_name: str
    prompt_version: str
    model_version: str
    input_hash: Optional[str] = None
    output_payload: Dict[str, Any] = Field(default_factory=dict)
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    tokens_used: int = 0
    duration_ms: int = 0
    status: str
    created_at: Optional[datetime] = None


class AuditEventResponse(BaseModel):
    id: str
    user_id: str
    workflow_id: Optional[str] = None
    event_type: str
    actor: str
    details: Dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None


class NotificationItemResponse(BaseModel):
    id: str
    severity: str = Field(..., description="'success', 'info', 'warning', or 'error'")
    category: str
    title: str
    message: str
    application_id: Optional[str] = None
    job_id: Optional[str] = None
    destination_domain: Optional[str] = None
    action_url: Optional[str] = None
    action_tab: str = "packages"
    created_at: Optional[datetime] = None


@router.get(
    "/runs",
    response_model=List[AgentRunResponse],
    summary="List persisted LangGraph agent runs scoped to user workflows",
)
async def list_agent_runs(
    user_id: str = Query(..., description="Owner user ID"),
    workflow_id: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_async_session),
) -> List[AgentRunResponse]:
    """
    Retrieve persisted `AgentRunModel` telemetry strictly filtered to workflow IDs
    owned by `user_id` (enforcing multi-tenant isolation).
    """
    owned_wf_stmt = select(WorkflowCheckpointModel.workflow_id).where(
        WorkflowCheckpointModel.user_id == user_id
    )
    if workflow_id:
        owned_wf_stmt = owned_wf_stmt.where(
            WorkflowCheckpointModel.workflow_id == workflow_id
        )
    owned_wf_ids = list({str(w) for w in (await session.execute(owned_wf_stmt)).scalars().all()})
    if not owned_wf_ids:
        return []

    runs_stmt = (
        select(AgentRunModel)
        .where(AgentRunModel.workflow_id.in_(owned_wf_ids))
        .order_by(desc(AgentRunModel.created_at))
        .limit(limit)
    )
    runs = list((await session.execute(runs_stmt)).scalars().all())
    return [
        AgentRunResponse(
            id=r.id,
            workflow_id=r.workflow_id,
            agent_name=r.agent_name,
            model_name=r.model_name,
            prompt_version=r.prompt_version,
            model_version=r.model_version,
            input_hash=r.input_hash,
            output_payload=dict(r.output_payload or {}),
            tool_calls=list(r.tool_calls or []),
            tokens_used=int(r.tokens_used or 0),
            duration_ms=int(r.duration_ms or 0),
            status=r.status,
            created_at=r.created_at,
        )
        for r in runs
    ]


@router.get(
    "/events",
    response_model=List[AuditEventResponse],
    summary="List audit events for a user",
)
async def list_audit_events(
    user_id: str = Query(..., description="Owner user ID"),
    event_type: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_async_session),
) -> List[AuditEventResponse]:
    """Return `AuditEventModel` entries strictly scoped to `user_id`."""
    events = await AuditEventRepository(session).get_events_for_user(
        user_id=user_id,
        limit=limit,
        event_type=event_type,
    )
    return [
        AuditEventResponse(
            id=e.id,
            user_id=e.user_id,
            workflow_id=e.workflow_id,
            event_type=e.event_type,
            actor=e.actor,
            details=dict(e.details or {}),
            created_at=e.created_at,
        )
        for e in events
    ]


@router.get(
    "/notifications",
    response_model=List[NotificationItemResponse],
    summary="List user notifications for submission outcomes, handoffs, and readiness blockers",
)
async def list_user_notifications(
    user_id: str = Query(..., description="Owner user ID"),
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_async_session),
) -> List[NotificationItemResponse]:
    """
    Derive actionable dashboard notifications strictly scoped to `user_id`
    across `ApplicationModel` outcomes, manual handoffs, and blockers.
    """
    stmt = (
        select(ApplicationModel)
        .where(ApplicationModel.user_id == user_id)
        .order_by(desc(ApplicationModel.updated_at))
        .limit(limit)
    )
    apps = list((await session.execute(stmt)).scalars().all())
    notifications: List[NotificationItemResponse] = []

    for app_row in apps:
        payload = dict(app_row.submitted_payload or {})
        blockers = list(payload.get("blockers") or [])

        if app_row.status == ApplicationStatus.HANDOFF_REQUIRED.value:
            notifications.append(
                NotificationItemResponse(
                    id=f"notif_handoff_{app_row.id}",
                    severity="warning",
                    category="handoff_required",
                    title=f"Manual Handoff Required ({app_row.destination_domain})",
                    message=(
                        app_row.handoff_instructions
                        or f"Portal {app_row.destination_domain} requires manual completion."
                    ),
                    application_id=app_row.id,
                    job_id=app_row.job_id,
                    destination_domain=app_row.destination_domain,
                    action_url=app_row.handoff_url or app_row.destination_url,
                    action_tab="packages",
                    created_at=app_row.updated_at,
                )
            )
        elif app_row.status == ApplicationStatus.DRAFT.value and blockers:
            notifications.append(
                NotificationItemResponse(
                    id=f"notif_blocker_{app_row.id}",
                    severity="error",
                    category="readiness_blocker",
                    title=f"Submission Blocked ({len(blockers)} Blocker(s))",
                    message=(
                        blockers[0].get("message")
                        if isinstance(blockers[0], dict)
                        else str(blockers[0])
                    ),
                    application_id=app_row.id,
                    job_id=app_row.job_id,
                    destination_domain=app_row.destination_domain,
                    action_tab="packages",
                    created_at=app_row.updated_at,
                )
            )
        elif app_row.status == ApplicationStatus.FAILED.value:
            notifications.append(
                NotificationItemResponse(
                    id=f"notif_failed_{app_row.id}",
                    severity="error",
                    category="application_failed",
                    title=f"Application Preparation/Submit Failed ({app_row.destination_domain})",
                    message=app_row.failure_reason or "Use safe preparation retry on the Status Board.",
                    application_id=app_row.id,
                    job_id=app_row.job_id,
                    destination_domain=app_row.destination_domain,
                    action_tab="packages",
                    created_at=app_row.updated_at,
                )
            )
        elif app_row.status == ApplicationStatus.READY_FOR_REVIEW.value:
            notifications.append(
                NotificationItemResponse(
                    id=f"notif_ready_{app_row.id}",
                    severity="info",
                    category="confirmation_needed",
                    title=f"Awaiting Per-Job Confirmation ({app_row.destination_domain})",
                    message=(
                        f"Prepared package for job '{app_row.job_id}' is ready for explicit confirmation."
                    ),
                    application_id=app_row.id,
                    job_id=app_row.job_id,
                    destination_domain=app_row.destination_domain,
                    action_tab="packages",
                    created_at=app_row.updated_at,
                )
            )
        elif app_row.status == ApplicationStatus.SUBMITTED.value:
            notifications.append(
                NotificationItemResponse(
                    id=f"notif_submitted_{app_row.id}",
                    severity="success",
                    category="application_submitted",
                    title=f"Application Submitted ({app_row.destination_domain})",
                    message=(
                        f"Confirmed submission recorded for job '{app_row.job_id}' "
                        f"(idempotency key: {app_row.idempotency_key})."
                    ),
                    application_id=app_row.id,
                    job_id=app_row.job_id,
                    destination_domain=app_row.destination_domain,
                    action_tab="audit",
                    created_at=app_row.submitted_at or app_row.updated_at,
                )
            )

    return notifications[:limit]


class SecuritySummaryResponse(BaseModel):
    user_id: str
    log_redaction_active: bool
    cross_user_header_guard_active: bool
    security_headers_active: bool
    rate_limit_enabled: bool
    general_rpm_limit: int
    llm_rpm_limit: int
    budget: Dict[str, Any]


@router.get("/security-summary", response_model=SecuritySummaryResponse)
async def get_security_summary(
    user_id: str = Query("global", description="User ID to report model budget and security status"),
):
    """Return active security controls, rate limits, and non-secret model token budget usage."""
    return SecuritySummaryResponse(
        user_id=user_id,
        log_redaction_active=True,
        cross_user_header_guard_active=True,
        security_headers_active=True,
        rate_limit_enabled=settings.rate_limit_enabled,
        general_rpm_limit=default_rate_limiter.general_rpm,
        llm_rpm_limit=default_rate_limiter.llm_rpm,
        budget=default_model_budget.get_summary(user_id),
    )
