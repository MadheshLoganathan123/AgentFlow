import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts.interview import (
    GenerateInterviewPlanRequest,
    InterviewPlan,
    InterviewQuestion,
    MockInterviewSessionItem,
    PracticeFeedback,
    QuestionSet,
    ResearchSource,
    SourceCitation,
    SubmitMockAnswerRequest,
)
from packages.db.models import InterviewPlanModel, MockInterviewModel
from packages.db.repositories.interview_repo import InterviewRepository
from packages.db.repositories.job_repo import JobRepository
from packages.db.repositories.profile_repo import ProfileRepository
from packages.db.repositories.research_repo import ResearchSourceRepository
from packages.db.session import get_async_session
from services.api.services.interview_coach import InterviewCoachService

logger = logging.getLogger("agentflow.interviews")

router = APIRouter(
    prefix="/api/v1/interviews",
    tags=["Interview Preparation & Mock Interviews"],
)


def _model_to_plan(
    m: InterviewPlanModel,
    mocks: Optional[List[MockInterviewModel]] = None,
) -> InterviewPlan:
    curriculum = dict(m.curriculum or {})
    feedback_history: List[PracticeFeedback] = []
    for mk in mocks or []:
        if mk.feedback:
            fb_data = dict(mk.feedback)
            fb_data.setdefault("id", mk.id)
            fb_data.setdefault("plan_id", mk.plan_id)
            feedback_history.append(PracticeFeedback.model_validate(fb_data))

    return InterviewPlan(
        id=m.id,
        user_id=m.user_id,
        job_id=m.job_id,
        role_title=m.role_title,
        company_name=m.company_name,
        seniority=m.seniority,
        company_research_summary=m.company_research_summary,
        focus_areas=curriculum.get("focus_areas", []),
        study_timeline=curriculum.get("study_timeline", []),
        citations=[SourceCitation.model_validate(c) for c in curriculum.get("citations", [])],
        sources=[ResearchSource.model_validate(s) for s in curriculum.get("sources", [])],
        question_sets=[QuestionSet.model_validate(qs) for qs in curriculum.get("question_sets", [])],
        questions=[InterviewQuestion.model_validate(q) for q in curriculum.get("questions", [])],
        feedback_history=feedback_history,
        created_at=m.created_at,
    )


def _model_to_mock_item(m: MockInterviewModel) -> MockInterviewSessionItem:
    rubric_data = dict(m.rubric or {})
    fb = None
    if m.feedback:
        fb_data = dict(m.feedback)
        fb_data.setdefault("id", m.id)
        fb_data.setdefault("plan_id", m.plan_id)
        fb = PracticeFeedback.model_validate(fb_data)

    return MockInterviewSessionItem(
        id=m.id,
        plan_id=m.plan_id,
        user_id=m.user_id,
        question_text=m.question_text,
        category=m.category,
        recommended_framing=m.recommended_framing,
        rubric_points=rubric_data.get("rubric_points", []),
        user_answer=m.user_answer,
        rubric_score=m.rubric_score,
        feedback=fb,
        created_at=m.created_at,
    )


@router.post(
    "/plan",
    response_model=InterviewPlan,
    status_code=status.HTTP_200_OK,
    summary="Generate a role- and seniority-tailored cited interview preparation plan",
)
async def generate_interview_plan(
    request: GenerateInterviewPlanRequest,
    session: AsyncSession = Depends(get_async_session),
) -> InterviewPlan:
    """
    Generate an InterviewPlan grounded in allowlisted WebResearchTool sources,
    tailored to role, seniority, and optional job/profile context.
    """
    try:
        skills_required = list(request.skills_required)
        if request.job_id and not skills_required:
            job_repo = JobRepository(session)
            job = await job_repo.get_by_id(request.job_id)
            if job and job.skills_required:
                skills_required = list(job.skills_required)

        candidate_profile = None
        profile_repo = ProfileRepository(session)
        profile_model = await profile_repo.get_latest_profile_for_user(request.user_id)
        if profile_model:
            from packages.contracts.profile import CandidateProfile

            candidate_profile = CandidateProfile(
                user_id=request.user_id,
                full_name=profile_model.full_name or "Candidate",
                email=profile_model.email,
                primary_location=profile_model.primary_location,
            )

        research_repo = ResearchSourceRepository(session)
        coach = InterviewCoachService(research_repo=research_repo)
        plan = await coach.generate_interview_plan(
            company_name=request.company_name,
            role_title=request.role_title,
            seniority=request.seniority,
            user_id=request.user_id,
            job_id=request.job_id,
            skills_required=skills_required,
            candidate_profile=candidate_profile,
        )

        if request.save_to_db:
            interview_repo = InterviewRepository(session)
            curriculum = {
                "focus_areas": plan.focus_areas,
                "study_timeline": plan.study_timeline,
                "citations": [c.model_dump(mode="json") for c in plan.citations],
                "sources": [s.model_dump(mode="json") for s in plan.sources],
                "question_sets": [qs.model_dump(mode="json") for qs in plan.question_sets],
                "questions": [q.model_dump(mode="json") for q in plan.questions],
            }
            saved = await interview_repo.save_plan(
                user_id=request.user_id,
                role_title=plan.role_title,
                company_name=plan.company_name,
                seniority=plan.seniority,
                company_research_summary=plan.company_research_summary,
                curriculum=curriculum,
                job_id=request.job_id,
                plan_id=plan.id,
            )
            plan.id = saved.id

        return plan
    except Exception as exc:
        logger.error(f"Error generating interview plan: {exc}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate interview plan: {str(exc)}",
        ) from exc


@router.get(
    "/plans",
    response_model=List[InterviewPlan],
    summary="List interview preparation plans for a user",
)
async def list_interview_plans(
    user_id: str = Query(..., description="Owner user ID"),
    job_id: Optional[str] = Query(None, description="Optional job ID filter"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_async_session),
) -> List[InterviewPlan]:
    """List persisted interview plans scoped strictly to user_id."""
    repo = InterviewRepository(session)
    models = await repo.list_plans(user_id=user_id, job_id=job_id, limit=limit, offset=offset)
    plans: List[InterviewPlan] = []
    for m in models:
        mocks = await repo.list_mock_interviews(user_id=user_id, plan_id=m.id)
        plans.append(_model_to_plan(m, mocks))
    return plans


@router.get(
    "/plans/{plan_id}",
    response_model=InterviewPlan,
    summary="Get a specific interview preparation plan",
)
async def get_interview_plan(
    plan_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> InterviewPlan:
    """Retrieve a single interview plan owned by user_id."""
    repo = InterviewRepository(session)
    m = await repo.get_plan(user_id=user_id, plan_id=plan_id)
    if not m:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview plan '{plan_id}' not found.",
        )
    mocks = await repo.list_mock_interviews(user_id=user_id, plan_id=m.id)
    return _model_to_plan(m, mocks)


@router.delete(
    "/plans/{plan_id}",
    summary="Delete an interview preparation plan",
)
async def delete_interview_plan(
    plan_id: str,
    user_id: str = Query(..., description="Owner user ID"),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    """Delete an interview plan owned by user_id."""
    repo = InterviewRepository(session)
    deleted = await repo.delete_plan(user_id=user_id, plan_id=plan_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Interview plan '{plan_id}' not found.",
        )
    return {"message": "Interview plan deleted successfully", "id": plan_id}


@router.post(
    "/mock/evaluate",
    response_model=PracticeFeedback,
    status_code=status.HTTP_200_OK,
    summary="Evaluate a text-based mock interview answer against a transparent 1-5 rubric",
)
async def evaluate_mock_answer(
    request: SubmitMockAnswerRequest,
    session: AsyncSession = Depends(get_async_session),
) -> PracticeFeedback:
    """
    Score a candidate's text answer across Clarity, Relevance, Depth, and Evidence (1-5 each),
    returning strengths, gaps, coaching tips, next actions, and a non-guarantee disclaimer.
    """
    coach = InterviewCoachService()
    feedback = coach.evaluate_mock_answer(
        question_id=request.question_id,
        question_text=request.question_text,
        answer_text=request.answer_text,
        category=request.category,
        recommended_framing=request.recommended_framing,
        rubric_points=request.rubric_points,
        plan_id=request.plan_id,
    )

    if request.save_to_db and request.plan_id:
        repo = InterviewRepository(session)
        plan = await repo.get_plan(user_id=request.user_id, plan_id=request.plan_id)
        if not plan:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Interview plan '{request.plan_id}' not found for user.",
            )
        saved_mock = await repo.save_mock_interview(
            user_id=request.user_id,
            plan_id=request.plan_id,
            question_text=request.question_text,
            category=request.category,
            recommended_framing=request.recommended_framing,
            rubric={
                "question_id": request.question_id,
                "rubric_points": request.rubric_points,
            },
            user_answer=request.answer_text,
            rubric_score=feedback.rubric_score,
            feedback=feedback.model_dump(mode="json"),
        )
        feedback.id = saved_mock.id

    return feedback


@router.get(
    "/mock/history",
    response_model=List[MockInterviewSessionItem],
    summary="List mock interview attempts and rubric evaluations for a user",
)
async def list_mock_history(
    user_id: str = Query(..., description="Owner user ID"),
    plan_id: Optional[str] = Query(None, description="Optional interview plan ID filter"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_async_session),
) -> List[MockInterviewSessionItem]:
    """List persisted mock interview attempts scoped strictly to user_id."""
    repo = InterviewRepository(session)
    models = await repo.list_mock_interviews(
        user_id=user_id, plan_id=plan_id, limit=limit, offset=offset
    )
    return [_model_to_mock_item(m) for m in models]
