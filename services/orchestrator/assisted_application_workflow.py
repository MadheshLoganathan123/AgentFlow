"""
Week 4 Phase 4: LangGraph AssistedApplicationWorkflow
====================================================
End-to-end orchestration for Week 4 one-click assisted application preparation,
mandatory per-job human confirmation gate, idempotent submission / external handoff,
and structured audit & agent-run telemetry.

State-Machine Stages
--------------------
check_readiness_and_preview
    ↓  (ApplicationReadinessService.build_preview + adapter selection)
awaiting_submission_confirmation   ← INTERRUPT BEFORE (non-bypassable human gate)
    ↓  (user explicitly confirms exact job_id + destination_domain; blocked if blockers > 0)
execute_submission_or_handoff
    ↓  (DemoApplicationAdapter or ExternalHandoffAdapter; never bypasses CAPTCHA/login)
record_audit_outcome
    ↓
END
"""
import hashlib
import json
import time
import uuid
from typing import Any, Dict, List, Optional

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.application import ApplicationStatus
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from packages.db.models import AgentRunModel
from packages.db.repositories.audit_repo import AuditEventRepository
from packages.db.repositories.checkpoint_repo import CheckpointRepository
from services.api.services.application_adapters import default_application_adapter_registry
from services.api.services.readiness_service import ApplicationReadinessService
from services.orchestrator.application_prep_workflow import _run_async
from services.orchestrator.checkpointer import BaseCheckpointer, MemoryCheckpointer
from services.orchestrator.state import AgentFlowWorkflowState


def _hash_payload(payload: Dict[str, Any]) -> str:
    serialized = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _extract_form_answers(state: AgentFlowWorkflowState) -> Dict[str, str]:
    """Normalize form answers from either explicit dict or Week 3 question_answers payload."""
    explicit = state.get("form_answers") if isinstance(state.get("form_answers"), dict) else None
    if explicit is not None:
        return {str(k): str(v) for k, v in explicit.items()}

    q_set = state.get("question_answers") or {}
    answers: Dict[str, str] = {}
    for idx, item in enumerate(q_set.get("answers", [])):
        if isinstance(item, dict):
            q_label = str(item.get("question") or f"question_{idx + 1}")
            a_text = str(item.get("answer") or item.get("draft_answer") or "")
            answers[q_label] = a_text
    return answers


def _record_run(
    agent_runs: List[Dict[str, Any]],
    agent_name: str,
    model_name: str,
    model_version: str,
    prompt_version: str,
    input_payload: Dict[str, Any],
    output_payload: Dict[str, Any],
    tool_calls: List[Dict[str, Any]],
    duration_ms: int,
    status: str,
) -> List[Dict[str, Any]]:
    updated = list(agent_runs)
    updated.append({
        "run_index": len(updated),
        "agent_name": agent_name,
        "model_name": model_name,
        "model_version": model_version,
        "prompt_version": prompt_version,
        "input_hash": _hash_payload(input_payload),
        "output_payload": output_payload,
        "tool_calls": tool_calls,
        "tokens_used": 0,
        "duration_ms": max(0, int(duration_ms)),
        "status": status,
    })
    return updated


# ---------------------------------------------------------------------------
# Node 1: check_readiness_and_preview
# ---------------------------------------------------------------------------


def node_check_readiness_and_preview(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Run ApplicationReadinessAgent checks and build destination preview payload."""
    started = time.perf_counter()
    trail = list(state.get("audit_trail") or [])
    errors = list(state.get("errors") or [])
    agent_runs = list(state.get("agent_runs") or [])

    try:
        candidate = CandidateProfile.model_validate(state.get("extracted_profile") or {})
        job = JobListing.model_validate(state.get("target_job") or {})
        form_answers = _extract_form_answers(state)
        tailored_resume = state.get("tailored_resume")
        cover_letter = state.get("cover_letter")
        is_pkg_approved = state.get("is_package_approved")
        if is_pkg_approved is None:
            is_pkg_approved = (
                bool(state.get("package_approved"))
                if "package_approved" in state
                else (tailored_resume is not None)
            )

        readiness_svc = ApplicationReadinessService()
        preview = _run_async(
            readiness_svc.build_preview(
                candidate=candidate,
                job=job,
                package_id=state.get("package_id"),
                tailored_resume=tailored_resume,
                cover_letter=cover_letter,
                form_answers=form_answers,
                is_package_approved=bool(is_pkg_approved),
                excluded_organizations=list(state.get("excluded_organizations") or []),
                existing_submitted_job_ids=list(state.get("existing_submitted_job_ids") or []),
                preferred_adapter=state.get("preferred_adapter"),
                runtime_flags=dict(state.get("runtime_flags") or {}),
            )
        )

        duration_ms = int((time.perf_counter() - started) * 1000)
        preview_dict = preview.model_dump(mode="json")
        readiness_dict = preview.readiness.model_dump(mode="json")
        is_ready = preview.readiness.is_ready_for_submission

        pending = {
            "approval_type": "application_submission",
            "is_resolved": False,
            "approved": None,
            "is_ready": is_ready,
            "blocker_count": len(preview.blockers),
            "job_id": preview.job_id,
            "destination_domain": preview.destination_domain,
            "adapter_name": preview.adapter_name,
            "support_status": preview.support_status.value,
        }

        trail.append({
            "stage": "check_readiness_and_preview",
            "message": (
                f"Readiness check complete for {preview.job_title} at {preview.organization} "
                f"({preview.destination_domain}): ready={is_ready}, "
                f"blockers={len(preview.blockers)}, adapter={preview.adapter_name}."
            ),
        })
        agent_runs = _record_run(
            agent_runs=agent_runs,
            agent_name="application_readiness_agent",
            model_name="deterministic_rules_engine",
            model_version=preview.model_version or "readiness_agent:v1",
            prompt_version=preview.prompt_version or "preview_assembler:v1",
            input_payload={
                "user_id": state.get("user_id"),
                "job_id": preview.job_id,
                "package_id": state.get("package_id"),
            },
            output_payload={
                "is_ready": is_ready,
                "blocker_count": len(preview.blockers),
                "adapter_name": preview.adapter_name,
                "support_status": preview.support_status.value,
                "idempotency_key": preview.idempotency_key,
            },
            tool_calls=[
                {
                    "tool": "ApplicationReadinessService.build_preview",
                    "destination_domain": preview.destination_domain,
                    "adapter_name": preview.adapter_name,
                }
            ],
            duration_ms=duration_ms,
            status="success" if is_ready else "blocked",
        )

        pause_msg = (
            f"Confirmation required for {preview.job_title} ({preview.destination_domain})"
            if is_ready
            else f"Submission blocked ({len(preview.blockers)} blocker(s)); resolve before confirming"
        )

        return {
            "current_stage": "awaiting_submission_confirmation",
            "is_paused": True,
            "pause_reason": pause_msg,
            "idempotency_key": preview.idempotency_key,
            "destination_domain": preview.destination_domain,
            "destination_url": preview.destination_url,
            "readiness_result": readiness_dict,
            "application_preview": preview_dict,
            "pending_approval": pending,
            "audit_trail": trail,
            "agent_runs": agent_runs,
            "errors": errors,
        }
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        errors.append(f"check_readiness_and_preview failed: {exc!s}")
        trail.append({"stage": "check_readiness_and_preview", "message": f"Error: {exc!s}"})
        agent_runs = _record_run(
            agent_runs=agent_runs,
            agent_name="application_readiness_agent",
            model_name="deterministic_rules_engine",
            model_version="readiness_agent:v1",
            prompt_version="preview_assembler:v1",
            input_payload={"user_id": state.get("user_id")},
            output_payload={"error": str(exc)},
            tool_calls=[],
            duration_ms=duration_ms,
            status="error",
        )
        return {
            "current_stage": "awaiting_submission_confirmation",
            "is_paused": True,
            "pause_reason": "Readiness check encountered an error; human review required",
            "audit_trail": trail,
            "agent_runs": agent_runs,
            "errors": errors,
        }


# ---------------------------------------------------------------------------
# Node 2: awaiting_submission_confirmation (interrupt_before target)
# ---------------------------------------------------------------------------


def node_awaiting_submission_confirmation(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Pass-through marker node; LangGraph pauses execution BEFORE entering this node."""
    return {
        "current_stage": "awaiting_submission_confirmation",
        "is_paused": True,
    }


# ---------------------------------------------------------------------------
# Node 3: execute_submission_or_handoff
# ---------------------------------------------------------------------------


def node_execute_submission_or_handoff(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """
    Execute the selected ApplicationAdapter only after explicit confirmation and zero blockers.
    Never auto-submits when `submission_confirmed` is False or blockers remain.
    """
    started = time.perf_counter()
    trail = list(state.get("audit_trail") or [])
    errors = list(state.get("errors") or [])
    agent_runs = list(state.get("agent_runs") or [])

    confirmed = bool(state.get("submission_confirmed", False))
    preview = state.get("application_preview") or {}
    readiness = state.get("readiness_result") or preview.get("readiness") or {}
    is_ready = bool(readiness.get("is_ready_for_submission", False))

    if not confirmed:
        duration_ms = int((time.perf_counter() - started) * 1000)
        trail.append({
            "stage": "execute_submission_or_handoff",
            "message": "Submission cancelled or declined by user at confirmation gate.",
        })
        agent_runs = _record_run(
            agent_runs=agent_runs,
            agent_name="application_agent",
            model_name="adapter_router",
            model_version="application_agent:v1",
            prompt_version="confirmation_gate:v1",
            input_payload={"confirmed": False},
            output_payload={"status": "submission_cancelled"},
            tool_calls=[],
            duration_ms=duration_ms,
            status="cancelled",
        )
        return {
            "current_stage": "submission_cancelled",
            "is_paused": False,
            "pause_reason": None,
            "audit_trail": trail,
            "agent_runs": agent_runs,
        }

    if not is_ready:
        duration_ms = int((time.perf_counter() - started) * 1000)
        msg = "Submission blocked: readiness blockers remain unresolved."
        errors.append(msg)
        trail.append({"stage": "execute_submission_or_handoff", "message": msg})
        agent_runs = _record_run(
            agent_runs=agent_runs,
            agent_name="application_agent",
            model_name="adapter_router",
            model_version="application_agent:v1",
            prompt_version="blocker_guard:v1",
            input_payload={"is_ready": False},
            output_payload={"status": ApplicationStatus.FAILED.value, "reason": msg},
            tool_calls=[],
            duration_ms=duration_ms,
            status="blocked",
        )
        return {
            "current_stage": ApplicationStatus.FAILED.value,
            "is_paused": False,
            "pause_reason": None,
            "audit_trail": trail,
            "agent_runs": agent_runs,
            "errors": errors,
        }

    try:
        candidate = CandidateProfile.model_validate(state.get("extracted_profile") or {})
        job = JobListing.model_validate(state.get("target_job") or {})
        destination_url = (
            state.get("destination_url") or job.destination_url or job.source_url or ""
        ).strip()
        idempotency_key = (
            state.get("idempotency_key") or preview.get("idempotency_key") or ""
        ).strip()
        application_id = state.get("application_id") or f"app_{uuid.uuid4().hex[:12]}"
        form_answers = _extract_form_answers(state)

        adapter = default_application_adapter_registry.select_adapter(
            destination_url=destination_url,
            preferred_adapter=state.get("preferred_adapter"),
        )
        result = _run_async(
            adapter.submit(
                application_id=application_id,
                candidate=candidate,
                job=job,
                destination_url=destination_url,
                idempotency_key=idempotency_key,
                user_confirmed=True,
                tailored_resume=state.get("tailored_resume"),
                cover_letter=state.get("cover_letter"),
                form_answers=form_answers,
                runtime_flags=dict(state.get("runtime_flags") or {}),
            )
        )

        duration_ms = int((time.perf_counter() - started) * 1000)
        result_dict = result.model_dump(mode="json")
        trail.append({
            "stage": "execute_submission_or_handoff",
            "message": (
                f"Adapter '{adapter.adapter_name}' completed with status={result.status.value} "
                f"for {preview.get('destination_domain', destination_url)}."
            ),
            "status": result.status.value,
            "handoff_url": result.handoff_url,
        })
        agent_runs = _record_run(
            agent_runs=agent_runs,
            agent_name="application_agent",
            model_name=adapter.adapter_name,
            model_version="application_agent:v1",
            prompt_version="adapter_submit:v1",
            input_payload={
                "application_id": application_id,
                "destination_url": destination_url,
                "idempotency_key": idempotency_key,
            },
            output_payload={
                "status": result.status.value,
                "destination": result.destination,
                "handoff_url": result.handoff_url,
                "artifacts": list(result.submitted_artifacts or []),
            },
            tool_calls=[
                {
                    "tool": f"{adapter.adapter_name}.submit",
                    "destination": destination_url,
                    "status": result.status.value,
                }
            ],
            duration_ms=duration_ms,
            status=(
                "handoff_required"
                if result.status == ApplicationStatus.HANDOFF_REQUIRED
                else ("success" if result.status == ApplicationStatus.SUBMITTED else "error")
            ),
        )
        return {
            "application_id": application_id,
            "current_stage": result.status.value,
            "is_paused": False,
            "pause_reason": None,
            "application_result": result_dict,
            "audit_trail": trail,
            "agent_runs": agent_runs,
            "errors": errors,
        }
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        errors.append(f"execute_submission_or_handoff failed: {exc!s}")
        trail.append({"stage": "execute_submission_or_handoff", "message": f"Error: {exc!s}"})
        agent_runs = _record_run(
            agent_runs=agent_runs,
            agent_name="application_agent",
            model_name="adapter_router",
            model_version="application_agent:v1",
            prompt_version="adapter_submit:v1",
            input_payload={"destination_url": state.get("destination_url")},
            output_payload={"error": str(exc)},
            tool_calls=[],
            duration_ms=duration_ms,
            status="error",
        )
        return {
            "current_stage": ApplicationStatus.FAILED.value,
            "is_paused": False,
            "pause_reason": None,
            "audit_trail": trail,
            "agent_runs": agent_runs,
            "errors": errors,
        }


# ---------------------------------------------------------------------------
# Node 4: record_audit_outcome
# ---------------------------------------------------------------------------


def node_record_audit_outcome(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Finalize terminal stage metadata and append final audit summary entry."""
    trail = list(state.get("audit_trail") or [])
    result = state.get("application_result") or {}
    outcome_status = result.get("status") or state.get("current_stage") or "completed"

    trail.append({
        "stage": "record_audit_outcome",
        "message": (
            f"Assisted application workflow recorded outcome '{outcome_status}' "
            f"(idempotency_key={state.get('idempotency_key')})."
        ),
        "outcome": outcome_status,
        "confirmation_note": state.get("confirmation_note"),
    })
    return {
        "current_stage": outcome_status,
        "is_paused": False,
        "pause_reason": None,
        "audit_trail": trail,
    }


# ---------------------------------------------------------------------------
# Graph Builder & Workflow Controller
# ---------------------------------------------------------------------------


def build_assisted_application_graph(memory_saver: Optional[MemorySaver] = None):
    """
    Compile the Week 4 Phase 4 `AssistedApplicationWorkflow` StateGraph with a
    non-bypassable `interrupt_before=["awaiting_submission_confirmation"]` gate.
    """
    builder = StateGraph(AgentFlowWorkflowState)

    builder.add_node("check_readiness_and_preview", node_check_readiness_and_preview)
    builder.add_node(
        "awaiting_submission_confirmation", node_awaiting_submission_confirmation
    )
    builder.add_node("execute_submission_or_handoff", node_execute_submission_or_handoff)
    builder.add_node("record_audit_outcome", node_record_audit_outcome)

    builder.add_edge(START, "check_readiness_and_preview")
    builder.add_edge("check_readiness_and_preview", "awaiting_submission_confirmation")
    builder.add_edge("awaiting_submission_confirmation", "execute_submission_or_handoff")
    builder.add_edge("execute_submission_or_handoff", "record_audit_outcome")
    builder.add_edge("record_audit_outcome", END)

    saver = memory_saver or MemorySaver()
    return builder.compile(
        checkpointer=saver,
        interrupt_before=["awaiting_submission_confirmation"],
    )


class AssistedApplicationWorkflow:
    """
    High-level controller for Week 4 Phase 4 `AssistedApplicationWorkflow`.

    - `start(state)`: executes readiness & preview generation and pauses BEFORE
      `awaiting_submission_confirmation`.
    - `resume_with_confirmation(...)`: verifies zero blockers + exact `(job_id,
      destination_domain)` match + idempotency before resuming through adapter execution.
    - `retry_preparation(...)`: safely retries preparation/readiness checks when
      not already `submitted`; strictly forbids blindly retrying `submitted`.
    """

    def __init__(
        self,
        checkpointer: Optional[BaseCheckpointer] = None,
        langgraph_saver: Optional[MemorySaver] = None,
    ):
        self.checkpointer = checkpointer or MemoryCheckpointer()
        self.langgraph_saver = langgraph_saver or MemorySaver()
        self.graph = build_assisted_application_graph(self.langgraph_saver)

    def start(self, state: AgentFlowWorkflowState) -> AgentFlowWorkflowState:
        """Execute readiness/preview stage and pause at confirmation gate."""
        workflow_id = state.get("workflow_id") or f"assist_{uuid.uuid4().hex[:12]}"
        init_state: Dict[str, Any] = dict(state)
        init_state["workflow_id"] = workflow_id
        init_state.setdefault("audit_trail", [])
        init_state.setdefault("agent_runs", [])
        init_state.setdefault("errors", [])
        init_state.setdefault("retry_count", 0)
        init_state["submission_confirmed"] = False

        config = {"configurable": {"thread_id": workflow_id}}
        graph_output = self.graph.invoke(init_state, config=config)
        merged: AgentFlowWorkflowState = {**init_state, **graph_output}  # type: ignore[assignment]
        merged["is_paused"] = True
        merged["current_stage"] = "awaiting_submission_confirmation"

        self.checkpointer.save_checkpoint(
            workflow_id, merged, "awaiting_submission_confirmation"
        )
        return merged

    def resume_with_confirmation(
        self,
        workflow_id: str,
        confirmed_job_id: str,
        confirmed_destination_domain: str,
        confirmed: bool = True,
        confirmation_note: Optional[str] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> AgentFlowWorkflowState:
        """
        Resume a paused workflow past `awaiting_submission_confirmation`.
        Enforces exact job + destination confirmation, zero readiness blockers,
        and idempotent handling of duplicate confirmation calls.
        """
        state = self.checkpointer.load_checkpoint(workflow_id)
        if not state:
            raise ValueError(f"No checkpoint found for workflow_id={workflow_id!r}")

        # Idempotent replay guard: never re-run adapter submit on already terminal outcome
        current_stage = state.get("current_stage")
        if current_stage in (
            ApplicationStatus.SUBMITTED.value,
            ApplicationStatus.HANDOFF_REQUIRED.value,
        ):
            trail = list(state.get("audit_trail") or [])
            trail.append({
                "stage": "idempotent_replay",
                "message": f"Duplicate confirmation ignored; terminal stage '{current_stage}' preserved.",
            })
            state["audit_trail"] = trail
            return state

        preview = state.get("application_preview") or {}
        expected_job_id = str(preview.get("job_id") or (state.get("target_job") or {}).get("id") or "")
        expected_domain = str(
            preview.get("destination_domain") or state.get("destination_domain") or ""
        ).lower()

        if expected_job_id and confirmed_job_id != expected_job_id:
            raise ValueError(
                f"Confirmed job_id mismatch: expected {expected_job_id!r}, got {confirmed_job_id!r}."
            )
        if expected_domain and confirmed_destination_domain.strip().lower() != expected_domain:
            raise ValueError(
                f"Confirmed destination_domain mismatch: expected {expected_domain!r}, "
                f"got {confirmed_destination_domain!r}."
            )

        readiness = state.get("readiness_result") or preview.get("readiness") or {}
        if confirmed and not readiness.get("is_ready_for_submission", False):
            blocker_msgs = [b.get("message", "Blocker") for b in readiness.get("blockers", [])]
            raise ValueError(
                "Submission blocked: unresolved readiness blockers must be resolved first: "
                + "; ".join(blocker_msgs)
            )

        pending = dict(state.get("pending_approval") or {})
        pending.update({
            "is_resolved": True,
            "approved": confirmed,
            "confirmation_note": confirmation_note,
        })

        updates: Dict[str, Any] = {
            "submission_confirmed": confirmed,
            "confirmed_job_id": confirmed_job_id,
            "confirmed_destination_domain": confirmed_destination_domain,
            "confirmation_note": confirmation_note,
            "pending_approval": pending,
            "is_paused": False,
            "pause_reason": None,
        }
        if runtime_flags is not None:
            merged_flags = dict(state.get("runtime_flags") or {})
            merged_flags.update(runtime_flags)
            updates["runtime_flags"] = merged_flags

        state.update(updates)  # type: ignore[arg-type]

        config = {"configurable": {"thread_id": workflow_id}}
        graph_state = self.graph.get_state(config)
        if graph_state and graph_state.values:
            self.graph.update_state(
                config,
                updates,
                as_node="awaiting_submission_confirmation",
            )
            graph_output = self.graph.invoke(None, config=config)
            state.update(graph_output)
        else:
            # Recovery path after process restart where in-memory LangGraph saver is fresh
            # but durable checkpointer restored the workflow state.
            exec_out = node_execute_submission_or_handoff(state)
            state.update(exec_out)  # type: ignore[arg-type]
            audit_out = node_record_audit_outcome(state)
            state.update(audit_out)  # type: ignore[arg-type]

        self.checkpointer.save_checkpoint(
            workflow_id, state, state.get("current_stage", "completed")
        )
        return state

    def retry_preparation(
        self,
        workflow_id: str,
        updated_profile: Optional[Dict[str, Any]] = None,
        updated_job: Optional[Dict[str, Any]] = None,
        updated_tailored_resume: Optional[Dict[str, Any]] = None,
        updated_form_answers: Optional[Dict[str, str]] = None,
        is_package_approved: Optional[bool] = None,
        runtime_flags: Optional[Dict[str, Any]] = None,
    ) -> AgentFlowWorkflowState:
        """
        Safe preparation retry: re-runs `check_readiness_and_preview` and resets pause at
        `awaiting_submission_confirmation`. Strictly forbids retrying an already `submitted` flow.
        """
        state = self.checkpointer.load_checkpoint(workflow_id)
        if not state:
            raise ValueError(f"No checkpoint found for workflow_id={workflow_id!r}")

        if state.get("current_stage") == ApplicationStatus.SUBMITTED.value:
            raise ValueError(
                "Safe retry not allowed: mutating submission already completed for this workflow."
            )

        updated_state: Dict[str, Any] = dict(state)
        if updated_profile is not None:
            updated_state["extracted_profile"] = updated_profile
        if updated_job is not None:
            updated_state["target_job"] = updated_job
        if updated_tailored_resume is not None:
            updated_state["tailored_resume"] = updated_tailored_resume
        if updated_form_answers is not None:
            updated_state["form_answers"] = updated_form_answers
        if is_package_approved is not None:
            updated_state["is_package_approved"] = is_package_approved
        if runtime_flags is not None:
            updated_state["runtime_flags"] = runtime_flags

        updated_state["retry_count"] = int(updated_state.get("retry_count", 0)) + 1
        updated_state["submission_confirmed"] = False
        updated_state["application_result"] = None

        config = {"configurable": {"thread_id": workflow_id}}
        graph_output = self.graph.invoke(updated_state, config=config)
        merged: AgentFlowWorkflowState = {**updated_state, **graph_output}  # type: ignore[assignment]
        merged["is_paused"] = True
        merged["current_stage"] = "awaiting_submission_confirmation"

        self.checkpointer.save_checkpoint(
            workflow_id, merged, "awaiting_submission_confirmation"
        )
        return merged

    def load_state(self, workflow_id: str) -> Optional[AgentFlowWorkflowState]:
        """Load the latest checkpoint state for a workflow."""
        return self.checkpointer.load_checkpoint(workflow_id)


async def persist_assisted_workflow_telemetry(
    session: AsyncSession,
    user_id: str,
    state: AgentFlowWorkflowState,
    event_type: str,
    actor: str = "system",
) -> None:
    """
    Persist durable workflow checkpoint, new AgentRunModel records, and AuditEventModel entry
    to the relational database, strictly scoped to `user_id`.
    """
    workflow_id = state.get("workflow_id") or ""
    if not workflow_id:
        return

    # 1. Durable JSON checkpoint in workflow_checkpoints
    checkpoint_repo = CheckpointRepository(session)
    safe_payload = {
        k: v for k, v in dict(state).items() if k != "raw_resume_bytes"
    }
    await checkpoint_repo.save_checkpoint(
        workflow_id=workflow_id,
        user_id=user_id,
        current_stage=state.get("current_stage", "unknown"),
        state_payload=safe_payload,
        is_paused=bool(state.get("is_paused", False)),
        pause_reason=state.get("pause_reason"),
    )

    # 2. Persist newly generated AgentRunModel rows without duplicating prior steps
    existing_stmt = select(AgentRunModel).where(AgentRunModel.workflow_id == workflow_id)
    existing_res = await session.execute(existing_stmt)
    existing_count = len(list(existing_res.scalars().all()))

    all_runs = list(state.get("agent_runs") or [])
    for run in all_runs[existing_count:]:
        session.add(
            AgentRunModel(
                workflow_id=workflow_id,
                agent_name=str(run.get("agent_name") or "unknown_agent"),
                model_name=str(run.get("model_name") or "deterministic"),
                prompt_version=str(run.get("prompt_version") or "v1"),
                model_version=str(run.get("model_version") or "v1"),
                input_hash=run.get("input_hash"),
                output_payload=dict(run.get("output_payload") or {}),
                tool_calls=list(run.get("tool_calls") or []),
                tokens_used=int(run.get("tokens_used") or 0),
                duration_ms=int(run.get("duration_ms") or 0),
                status=str(run.get("status") or "success"),
            )
        )
    await session.flush()

    # 3. Append AuditEventModel entry
    await AuditEventRepository(session).log_event(
        user_id=user_id,
        workflow_id=workflow_id,
        event_type=event_type,
        actor=actor,
        details={
            "current_stage": state.get("current_stage"),
            "is_paused": state.get("is_paused"),
            "application_id": state.get("application_id"),
            "idempotency_key": state.get("idempotency_key"),
            "destination_domain": state.get("destination_domain"),
        },
    )
