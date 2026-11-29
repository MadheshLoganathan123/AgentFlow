import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.db.base import utc_now
from packages.db.models import InterviewPlanModel, MockInterviewModel


class InterviewRepository:
    """
    Repository for InterviewPlanModel and MockInterviewModel.
    Persists role/company-specific interview preparation plans and text mock interview
    evaluations, strictly enforcing user-data isolation at the query layer.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def save_plan(
        self,
        user_id: str,
        role_title: str,
        company_name: str,
        seniority: str,
        company_research_summary: str,
        curriculum: Dict[str, Any],
        job_id: Optional[str] = None,
        plan_id: Optional[str] = None,
    ) -> InterviewPlanModel:
        """Create a new interview plan or update an existing one owned by the user."""
        if plan_id:
            existing = await self.get_plan(user_id=user_id, plan_id=plan_id)
            if existing:
                existing.role_title = role_title
                existing.company_name = company_name
                existing.seniority = seniority
                existing.company_research_summary = company_research_summary
                existing.curriculum = curriculum
                existing.job_id = job_id or existing.job_id
                existing.updated_at = utc_now()
                await self.session.flush()
                return existing

        new_plan = InterviewPlanModel(
            id=plan_id or str(uuid.uuid4()),
            user_id=user_id,
            job_id=job_id,
            role_title=role_title,
            company_name=company_name,
            seniority=seniority,
            company_research_summary=company_research_summary,
            curriculum=curriculum,
        )
        self.session.add(new_plan)
        await self.session.flush()
        return new_plan

    async def get_plan(
        self, user_id: str, plan_id: str
    ) -> Optional[InterviewPlanModel]:
        """Retrieve an interview plan scoped strictly to user_id."""
        stmt = select(InterviewPlanModel).where(
            InterviewPlanModel.id == plan_id,
            InterviewPlanModel.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def list_plans(
        self,
        user_id: str,
        job_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[InterviewPlanModel]:
        """List interview plans for a user ordered by most recent."""
        stmt = select(InterviewPlanModel).where(InterviewPlanModel.user_id == user_id)
        if job_id:
            stmt = stmt.where(InterviewPlanModel.job_id == job_id)
        stmt = stmt.order_by(desc(InterviewPlanModel.created_at)).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def delete_plan(self, user_id: str, plan_id: str) -> bool:
        """Delete an interview plan owned by the user."""
        stmt = delete(InterviewPlanModel).where(
            InterviewPlanModel.id == plan_id,
            InterviewPlanModel.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return bool(result.rowcount > 0)

    async def save_mock_interview(
        self,
        user_id: str,
        plan_id: str,
        question_text: str,
        category: str,
        recommended_framing: str = "STAR",
        rubric: Optional[Dict[str, Any]] = None,
        user_answer: Optional[str] = None,
        rubric_score: Optional[float] = None,
        feedback: Optional[Dict[str, Any]] = None,
        mock_id: Optional[str] = None,
    ) -> MockInterviewModel:
        """Persist a mock interview question attempt and its rubric feedback."""
        if mock_id:
            existing = await self.get_mock_interview(user_id=user_id, mock_id=mock_id)
            if existing:
                existing.user_answer = user_answer
                existing.rubric_score = rubric_score
                existing.feedback = feedback or {}
                existing.updated_at = utc_now()
                await self.session.flush()
                return existing

        new_mock = MockInterviewModel(
            id=mock_id or str(uuid.uuid4()),
            plan_id=plan_id,
            user_id=user_id,
            question_text=question_text,
            category=category,
            recommended_framing=recommended_framing,
            rubric=rubric or {},
            user_answer=user_answer,
            rubric_score=rubric_score,
            feedback=feedback or {},
        )
        self.session.add(new_mock)
        await self.session.flush()
        return new_mock

    async def get_mock_interview(
        self, user_id: str, mock_id: str
    ) -> Optional[MockInterviewModel]:
        """Retrieve a single mock interview record scoped to user_id."""
        stmt = select(MockInterviewModel).where(
            MockInterviewModel.id == mock_id,
            MockInterviewModel.user_id == user_id,
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def list_mock_interviews(
        self,
        user_id: str,
        plan_id: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[MockInterviewModel]:
        """List mock interview records for a user, optionally filtered by plan_id."""
        stmt = select(MockInterviewModel).where(MockInterviewModel.user_id == user_id)
        if plan_id:
            stmt = stmt.where(MockInterviewModel.plan_id == plan_id)
        stmt = stmt.order_by(desc(MockInterviewModel.created_at)).limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())
