"""
Phase 6 — Week 3: LangGraph ApplicationPreparationWorkflow
==========================================================
End-to-end orchestration uniting a shortlisted job role and confirmed candidate
profile into a complete, policy-reviewed application package with a non-bypassable
human approval gate.

State-Machine Stages
--------------------
tailor_documents
    ↓  (ResumeTailoringService + CoverLetterAndQuestionService)
draft_outreach_and_research
    ↓  (EmailWriterService + InterviewCoachService + WebResearchTool)
policy_quality_review
    ↓  (PolicyReviewerService — unsupported claims, PII, scam checks)
awaiting_package_approval          ← INTERRUPT BEFORE (human gate)
    ↓  (user reviews diffs, cover letter, emails, research, approves)
package_approved
    ↓
END
"""
import asyncio
import concurrent.futures
import uuid
from typing import Any, Coroutine, Dict, Optional, TypeVar

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from packages.contracts.email import EmailTone, EmailType
from packages.contracts.job import JobListing
from packages.contracts.profile import CandidateProfile
from services.api.services.cover_letter_service import CoverLetterAndQuestionService
from services.api.services.email_writer import EmailWriterService
from services.api.services.interview_coach import InterviewCoachService
from services.api.services.policy_reviewer import PolicyReviewerService
from services.api.services.tailoring import ResumeTailoringService
from services.orchestrator.checkpointer import BaseCheckpointer, MemoryCheckpointer
from services.orchestrator.state import AgentFlowWorkflowState

T = TypeVar("T")


def _run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Safely execute an async service coroutine from a synchronous LangGraph node."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                return pool.submit(asyncio.run, coro).result(timeout=30)
        return loop.run_until_complete(coro)
    except RuntimeError:
        return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Node 1: tailor_documents
# ---------------------------------------------------------------------------

def node_tailor_documents(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Generate tailored resume (with visible diffs), cover letter, and question answers."""
    trail = list(state.get("audit_trail") or [])
    errors = list(state.get("errors") or [])

    profile_dict = state.get("extracted_profile") or {}
    job_dict = state.get("target_job") or {}

    try:
        candidate = CandidateProfile.model_validate(profile_dict)
        job = JobListing.model_validate(job_dict)

        tailor_svc = ResumeTailoringService()
        cover_svc = CoverLetterAndQuestionService()

        tailored_resume = _run_async(tailor_svc.tailor_resume(candidate=candidate, job=job))
        cover_letter = _run_async(cover_svc.generate_cover_letter(candidate=candidate, job=job))
        question_set = _run_async(cover_svc.draft_application_answers(candidate=candidate, job=job))

        trail.append({
            "stage": "tailor_documents",
            "message": (
                f"Tailored resume ({len(tailored_resume.diff_analysis.section_diffs)} diffs), "
                f"cover letter ({len(cover_letter.paragraphs)} paragraphs), and "
                f"{len(question_set.answers)} application answers."
            ),
        })
        return {
            "current_stage": "draft_outreach_and_research",
            "tailored_resume": tailored_resume.model_dump(mode="json"),
            "cover_letter": cover_letter.model_dump(mode="json"),
            "question_answers": question_set.model_dump(mode="json"),
            "audit_trail": trail,
            "errors": errors,
        }
    except Exception as exc:
        errors.append(f"tailor_documents failed: {exc!s}")
        trail.append({"stage": "tailor_documents", "message": f"Error: {exc!s}"})
        return {
            "current_stage": "draft_outreach_and_research",
            "audit_trail": trail,
            "errors": errors,
        }


# ---------------------------------------------------------------------------
# Node 2: draft_outreach_and_research
# ---------------------------------------------------------------------------

def node_draft_outreach_and_research(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Generate draft outreach email (never auto-sent) and cited interview preparation plan."""
    trail = list(state.get("audit_trail") or [])
    errors = list(state.get("errors") or [])

    profile_dict = state.get("extracted_profile") or {}
    job_dict = state.get("target_job") or {}

    try:
        candidate = CandidateProfile.model_validate(profile_dict)
        job = JobListing.model_validate(job_dict)

        email_svc = EmailWriterService()
        outreach_draft = _run_async(
            email_svc.generate_draft(
                candidate=candidate,
                job=job,
                email_type=EmailType.RECRUITER_OUTREACH,
                preferred_tone=EmailTone.PROFESSIONAL,
            )
        )

        coach_svc = InterviewCoachService()
        seniority_val = (
            job.seniority.value if hasattr(job.seniority, "value") else str(job.seniority or "senior")
        )
        interview_plan = _run_async(
            coach_svc.generate_interview_plan(
                company_name=job.organization,
                role_title=job.title,
                seniority=seniority_val,
                user_id=state.get("user_id"),
                job_id=job.id,
                skills_required=list(job.skills_required or []),
                candidate_profile=candidate,
            )
        )

        trail.append({
            "stage": "draft_outreach_and_research",
            "message": (
                f"Generated recruiter outreach draft (draft-only) and cited interview plan "
                f"with {len(interview_plan.sources)} allowlisted sources."
            ),
        })
        return {
            "current_stage": "policy_quality_review",
            "email_drafts": [outreach_draft.model_dump(mode="json")],
            "interview_plan": interview_plan.model_dump(mode="json"),
            "audit_trail": trail,
            "errors": errors,
        }
    except Exception as exc:
        errors.append(f"draft_outreach_and_research failed: {exc!s}")
        trail.append({"stage": "draft_outreach_and_research", "message": f"Error: {exc!s}"})
        return {
            "current_stage": "policy_quality_review",
            "audit_trail": trail,
            "errors": errors,
        }


# ---------------------------------------------------------------------------
# Node 3: policy_quality_review
# ---------------------------------------------------------------------------

def node_policy_quality_review(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Run PolicyReviewerService quality gate across tailored materials and job listing."""
    trail = list(state.get("audit_trail") or [])
    errors = list(state.get("errors") or [])

    try:
        from packages.contracts.application import (
            ApplicationQuestionSet,
            CoverLetter,
            TailoredResume,
        )

        candidate = CandidateProfile.model_validate(state.get("extracted_profile") or {})
        job = JobListing.model_validate(state.get("target_job") or {})
        tailored_resume = (
            TailoredResume.model_validate(state["tailored_resume"])
            if state.get("tailored_resume")
            else None
        )
        cover_letter = (
            CoverLetter.model_validate(state["cover_letter"])
            if state.get("cover_letter")
            else None
        )
        question_set = (
            ApplicationQuestionSet.model_validate(state["question_answers"])
            if state.get("question_answers")
            else None
        )

        reviewer = PolicyReviewerService()
        review_result = _run_async(
            reviewer.review_application_package(
                candidate=candidate,
                job=job,
                tailored_resume=tailored_resume,
                cover_letter=cover_letter,
                question_set=question_set,
            )
        )

        pending = {
            "approval_type": "application_package",
            "is_resolved": False,
            "approved": None,
            "policy_passed": review_result.passed,
            "violation_count": len(review_result.violations),
        }

        trail.append({
            "stage": "policy_quality_review",
            "message": (
                f"Policy review completed: passed={review_result.passed}, "
                f"violations={len(review_result.violations)}."
            ),
        })
        return {
            "current_stage": "awaiting_package_approval",
            "is_paused": True,
            "pause_reason": "Human approval required before finalizing application package",
            "policy_review": review_result.model_dump(mode="json"),
            "pending_approval": pending,
            "audit_trail": trail,
            "errors": errors,
        }
    except Exception as exc:
        errors.append(f"policy_quality_review failed: {exc!s}")
        trail.append({"stage": "policy_quality_review", "message": f"Error: {exc!s}"})
        return {
            "current_stage": "awaiting_package_approval",
            "is_paused": True,
            "pause_reason": "Human approval required (policy review encountered error)",
            "audit_trail": trail,
            "errors": errors,
        }


# ---------------------------------------------------------------------------
# Node 4: awaiting_package_approval (interrupt_before target)
# ---------------------------------------------------------------------------

def node_awaiting_package_approval(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Pass-through marker node; execution interrupts BEFORE this node."""
    return {
        "current_stage": "awaiting_package_approval",
        "is_paused": True,
    }


# ---------------------------------------------------------------------------
# Node 5: package_approved
# ---------------------------------------------------------------------------

def node_package_approved(state: AgentFlowWorkflowState) -> Dict[str, Any]:
    """Finalize package state after explicit human approval or rejection."""
    trail = list(state.get("audit_trail") or [])
    approved = bool(state.get("package_approved", False))
    feedback = state.get("package_feedback")

    status_label = "approved" if approved else "revision_requested"
    trail.append({
        "stage": "package_approved",
        "message": f"Human gate resolved: status={status_label}",
        "user_feedback": feedback,
    })

    return {
        "current_stage": "package_approved" if approved else "revision_requested",
        "is_paused": False,
        "pause_reason": None,
        "package_approved": approved,
        "audit_trail": trail,
    }


# ---------------------------------------------------------------------------
# Graph builder & Workflow Controller
# ---------------------------------------------------------------------------

def build_application_prep_graph(memory_saver: Optional[MemorySaver] = None):
    """
    Compile the ApplicationPreparationWorkflow StateGraph with a mandatory
    `interrupt_before=["awaiting_package_approval"]` human gate.
    """
    builder = StateGraph(AgentFlowWorkflowState)

    builder.add_node("tailor_documents", node_tailor_documents)
    builder.add_node("draft_outreach_and_research", node_draft_outreach_and_research)
    builder.add_node("policy_quality_review", node_policy_quality_review)
    builder.add_node("awaiting_package_approval", node_awaiting_package_approval)
    builder.add_node("package_approved", node_package_approved)

    builder.add_edge(START, "tailor_documents")
    builder.add_edge("tailor_documents", "draft_outreach_and_research")
    builder.add_edge("draft_outreach_and_research", "policy_quality_review")
    builder.add_edge("policy_quality_review", "awaiting_package_approval")
    builder.add_edge("awaiting_package_approval", "package_approved")
    builder.add_edge("package_approved", END)

    saver = memory_saver or MemorySaver()
    return builder.compile(
        checkpointer=saver,
        interrupt_before=["awaiting_package_approval"],
    )


class ApplicationPreparationWorkflow:
    """
    High-level controller for Week 3 Phase 6 ApplicationPreparationWorkflow.
    1. `start(state)` runs tailoring, outreach/research, and policy review,
       then pauses at `awaiting_package_approval`.
    2. `resume_with_approval(...)` resumes past the gate after explicit user review.
    """

    def __init__(
        self,
        checkpointer: Optional[BaseCheckpointer] = None,
        langgraph_saver: Optional[MemorySaver] = None,
    ):
        self.checkpointer = checkpointer or MemoryCheckpointer()
        self.langgraph_saver = langgraph_saver or MemorySaver()
        self.graph = build_application_prep_graph(self.langgraph_saver)

    def start(self, state: AgentFlowWorkflowState) -> AgentFlowWorkflowState:
        """Execute preparation stages and pause before human approval gate."""
        workflow_id = state.get("workflow_id") or f"prep_{uuid.uuid4().hex[:12]}"
        init_state: Dict[str, Any] = dict(state)
        init_state["workflow_id"] = workflow_id
        init_state.setdefault("audit_trail", [])
        init_state.setdefault("errors", [])
        init_state.setdefault("package_approved", False)

        config = {"configurable": {"thread_id": workflow_id}}
        graph_output = self.graph.invoke(init_state, config=config)
        merged: AgentFlowWorkflowState = {**init_state, **graph_output}  # type: ignore[assignment]
        merged["is_paused"] = True
        merged["current_stage"] = "awaiting_package_approval"
        merged["pause_reason"] = "Human approval required before finalizing application package"

        self.checkpointer.save_checkpoint(
            workflow_id, merged, "awaiting_package_approval"
        )
        return merged

    def resume_with_approval(
        self,
        workflow_id: str,
        approved: bool = True,
        user_feedback: Optional[str] = None,
        updated_tailored_resume: Optional[Dict[str, Any]] = None,
        updated_cover_letter: Optional[Dict[str, Any]] = None,
    ) -> AgentFlowWorkflowState:
        """Resume a paused package workflow after explicit user review."""
        state = self.checkpointer.load_checkpoint(workflow_id)
        if not state:
            raise ValueError(f"No checkpoint found for workflow_id={workflow_id!r}")

        pending = dict(state.get("pending_approval") or {})
        pending.update({
            "is_resolved": True,
            "approved": approved,
            "user_feedback": user_feedback,
        })

        updates: Dict[str, Any] = {
            "package_approved": approved,
            "package_feedback": user_feedback,
            "pending_approval": pending,
            "is_paused": False,
            "pause_reason": None,
        }
        if updated_tailored_resume is not None:
            updates["tailored_resume"] = updated_tailored_resume
        if updated_cover_letter is not None:
            updates["cover_letter"] = updated_cover_letter

        state.update(updates)  # type: ignore[arg-type]

        config = {"configurable": {"thread_id": workflow_id}}
        graph_state = self.graph.get_state(config)
        if graph_state and graph_state.values:
            self.graph.update_state(
                config,
                updates,
                as_node="awaiting_package_approval",
            )
            graph_output = self.graph.invoke(None, config=config)
            state.update(graph_output)
        else:
            final_out = node_package_approved(state)
            state.update(final_out)

        self.checkpointer.save_checkpoint(
            workflow_id, state, state.get("current_stage", "package_approved")
        )
        return state

    def load_state(self, workflow_id: str) -> Optional[AgentFlowWorkflowState]:
        """Load the latest checkpoint state for a workflow."""
        return self.checkpointer.load_checkpoint(workflow_id)
