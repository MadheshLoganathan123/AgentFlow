import json
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from packages.contracts.interview import InterviewPlan, PracticeFeedback
from packages.db.base import Base
from packages.db.repositories.interview_repo import InterviewRepository
from packages.db.repositories.user_repo import UserRepository
from packages.db.session import get_async_session
from services.api.config import settings
from services.api.main import app
from services.api.services.huggingface_client import HuggingFaceClient
from services.api.services.interview_coach import InterviewCoachService


@pytest.fixture(autouse=True)
def disable_live_huggingface_calls(monkeypatch):
    """Keep unit tests independent from local Hugging Face credentials."""
    monkeypatch.setattr(settings, "hf_token", None)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGINGFACEHUB_API_TOKEN", raising=False)


@pytest_asyncio.fixture
async def async_test_session():
    """In-memory SQLite async database session."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
def client_with_session(async_test_session: AsyncSession):
    """Test client configured with async DB session dependency override."""
    async def override_session():
        yield async_test_session

    app.dependency_overrides[get_async_session] = override_session
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_generate_interview_plan_seniority_calibration():
    """Verify role/seniority tailoring, 4 question categories, and cited WebResearchTool sources."""
    coach = InterviewCoachService()

    junior_plan = await coach.generate_interview_plan(
        company_name="CloudScale Data Technologies",
        role_title="Backend Engineer",
        seniority="junior",
        skills_required=["Python", "PostgreSQL"],
    )
    staff_plan = await coach.generate_interview_plan(
        company_name="CloudScale Data Technologies",
        role_title="Staff Backend Architect",
        seniority="staff",
        skills_required=["Python", "PostgreSQL", "Kafka"],
    )

    for plan in (junior_plan, staff_plan):
        assert isinstance(plan, InterviewPlan)
        assert len(plan.sources) > 0
        assert len(plan.citations) == len(plan.sources)
        assert len(plan.question_sets) == 4
        categories = {q.category for q in plan.questions}
        assert categories == {"technical", "system_design", "behavioral", "company_specific"}
        assert len(plan.focus_areas) >= 3
        assert len(plan.study_timeline) >= 3
        assert "CloudScale" in plan.company_research_summary

    # Seniority calibration check: junior vs staff system design differs in scope
    junior_sys = next(q for q in junior_plan.questions if q.category == "system_design")
    staff_sys = next(q for q in staff_plan.questions if q.category == "system_design")
    assert junior_sys.question != staff_sys.question
    assert "multi-tenant" in staff_sys.question.lower() or "durable" in staff_sys.question.lower()


@pytest.mark.asyncio
async def test_generate_interview_plan_uses_huggingface_questions():
    """Use valid Hugging Face questions while retaining the four deterministic categories."""
    categories = ["technical", "system_design", "behavioral", "company_specific"]
    generated_questions = [
        {
            "category": category,
            "question": f"HF-generated {category} interview question?",
            "recommended_framing": "technical_breakdown" if category in categories[:2] else "STAR",
            "rubric_points": ["First evaluation criterion", "Second evaluation criterion"],
        }
        for category in categories
    ]
    hf_client = HuggingFaceClient(token="hf_test_token")
    coach = InterviewCoachService(hf_client=hf_client)

    with patch.object(
        hf_client,
        "generate_text",
        new_callable=AsyncMock,
        return_value=json.dumps(generated_questions),
    ) as generate_text:
        plan = await coach.generate_interview_plan(
            company_name="Example Company",
            role_title="Backend Engineer",
            seniority="senior",
            skills_required=["Python", "PostgreSQL"],
        )

    generate_text.assert_awaited_once()
    assert {question.category for question in plan.questions} == set(categories)
    for category in categories:
        question = next(q for q in plan.questions if q.category == category)
        assert question.question == f"HF-generated {category} interview question?"
        assert question.id.startswith("q_hf_")


@pytest.mark.asyncio
async def test_invalid_huggingface_questions_fall_back():
    """Malformed model output is ignored in favor of deterministic questions."""
    hf_client = HuggingFaceClient(token="hf_test_token")
    coach = InterviewCoachService(hf_client=hf_client)

    with patch.object(
        hf_client,
        "generate_text",
        new_callable=AsyncMock,
        return_value='[{"category": [], "question": "invalid"}]',
    ):
        questions = await coach._generate_questions_with_huggingface(
            company_name="Example Company",
            role_title="Backend Engineer",
            seniority="senior",
            skills=["Python"],
            tech_stack_observations=[],
            culture_and_values=[],
        )

    assert questions is None


def test_mock_answer_evaluation_strong_vs_weak():
    """Verify transparent 1-5 rubric scoring (Clarity, Relevance, Depth, Evidence) and non-guarantee disclaimer."""
    coach = InterviewCoachService()
    q_text = (
        "How do you diagnose and resolve performance bottlenecks in a Python service "
        "backed by PostgreSQL under concurrent traffic?"
    )
    rubric = [
        "Profiling and query/latency measurement strategy",
        "Effective use of PostgreSQL indexing or connection pooling",
        "Concrete trade-offs between caching and consistency",
    ]

    strong_answer = (
        "Situation: In our high-throughput Python API, p99 latency spiked to 1200ms during peak traffic. "
        "Task: As lead engineer, I needed to isolate the database bottleneck without downtime. "
        "Action: First, I profiled async worker concurrency and identified missing composite indexes in PostgreSQL "
        "plus connection pool exhaustion. I implemented PgBouncer pooling, added covering indexes, and introduced "
        "a Redis cache-aside layer with bounded TTL trade-offs for stale reads. "
        "Result: I reduced p99 latency by 78% down to 260ms and increased throughput to 4500 rps with zero errors."
    )
    strong_fb = coach.evaluate_mock_answer(
        question_id="q_tech_1",
        question_text=q_text,
        answer_text=strong_answer,
        category="technical",
        recommended_framing="STAR",
        rubric_points=rubric,
    )

    assert isinstance(strong_fb, PracticeFeedback)
    assert len(strong_fb.dimension_scores) == 4
    dims = {d.dimension: d.score for d in strong_fb.dimension_scores}
    assert set(dims.keys()) == {"Clarity", "Relevance", "Depth", "Evidence"}
    for score in dims.values():
        assert 1 <= score <= 5
    assert dims["Clarity"] >= 4
    assert dims["Evidence"] >= 4
    assert strong_fb.rubric_score >= 75.0
    assert len(strong_fb.strengths) >= 2
    assert "does not guarantee" in strong_fb.disclaimer.lower()

    # Weak / minimal answer
    weak_fb = coach.evaluate_mock_answer(
        question_id="q_tech_1",
        question_text=q_text,
        answer_text="I would probably restart the server and check logs.",
        category="technical",
        recommended_framing="STAR",
        rubric_points=rubric,
    )
    weak_dims = {d.dimension: d.score for d in weak_fb.dimension_scores}
    assert all(s <= 2 for s in weak_dims.values())
    assert weak_fb.rubric_score <= 40.0
    assert len(weak_fb.gaps) >= 3
    assert len(weak_fb.next_actions) >= 1
    assert "does not guarantee" in weak_fb.disclaimer.lower()


@pytest.mark.asyncio
async def test_interview_repository_crud_and_isolation(async_test_session: AsyncSession):
    """Verify InterviewRepository CRUD and strict multi-tenant user isolation."""
    user_repo = UserRepository(async_test_session)
    user_a = await user_repo.create(email="alice@example.com", full_name="Alice A")
    user_b = await user_repo.create(email="bob@example.com", full_name="Bob B")

    repo = InterviewRepository(async_test_session)

    plan_a = await repo.save_plan(
        user_id=user_a.id,
        role_title="Senior Python Engineer",
        company_name="Synthetix Labs",
        seniority="senior",
        company_research_summary="Synthetix summary",
        curriculum={"focus_areas": ["LangGraph"], "questions": []},
    )
    assert plan_a.id is not None

    # Save mock interview for user_a
    mock_a = await repo.save_mock_interview(
        user_id=user_a.id,
        plan_id=plan_a.id,
        question_text="Tell me about a time you resolved a conflict.",
        category="behavioral",
        recommended_framing="STAR",
        rubric={"question_id": "q_behav_1", "rubric_points": ["STAR structure"]},
        user_answer="Situation: ...",
        rubric_score=85.0,
        feedback={
            "question_id": "q_behav_1",
            "answer_text": "Situation: ...",
            "rubric_score": 85.0,
            "strengths": ["Clear STAR"],
            "gaps": [],
        },
    )
    assert mock_a.id is not None

    # User A can retrieve plan and mock history
    assert await repo.get_plan(user_id=user_a.id, plan_id=plan_a.id) is not None
    assert len(await repo.list_plans(user_id=user_a.id)) == 1
    assert len(await repo.list_mock_interviews(user_id=user_a.id, plan_id=plan_a.id)) == 1

    # Cross-account isolation: User B cannot see or delete User A's data
    assert await repo.get_plan(user_id=user_b.id, plan_id=plan_a.id) is None
    assert len(await repo.list_plans(user_id=user_b.id)) == 0
    assert len(await repo.list_mock_interviews(user_id=user_b.id)) == 0
    assert await repo.delete_plan(user_id=user_b.id, plan_id=plan_a.id) is False

    # User A deletes plan (cascades mock interviews)
    assert await repo.delete_plan(user_id=user_a.id, plan_id=plan_a.id) is True
    assert await repo.get_plan(user_id=user_a.id, plan_id=plan_a.id) is None


@pytest.mark.asyncio
async def test_interview_rest_api_end_to_end(
    client_with_session: TestClient, async_test_session: AsyncSession
):
    """Test FastAPI REST endpoints under /api/v1/interviews with persisted DB state."""
    user_repo = UserRepository(async_test_session)
    user = await user_repo.create(email="coach_api@example.com", full_name="Coach API User")
    other_user = await user_repo.create(email="other_api@example.com", full_name="Other API User")

    # 1. POST /api/v1/interviews/plan
    plan_resp = client_with_session.post(
        "/api/v1/interviews/plan",
        json={
            "user_id": user.id,
            "company_name": "CloudScale Data Technologies",
            "role_title": "Senior Backend Engineer",
            "seniority": "senior",
            "skills_required": ["Python", "FastAPI", "PostgreSQL"],
            "save_to_db": True,
        },
    )
    assert plan_resp.status_code == 200, plan_resp.text
    plan_data = plan_resp.json()
    plan_id = plan_data["id"]
    assert plan_id is not None
    assert len(plan_data["sources"]) > 0
    assert len(plan_data["questions"]) >= 5

    first_q = plan_data["questions"][0]

    # 2. GET /api/v1/interviews/plans
    list_resp = client_with_session.get(f"/api/v1/interviews/plans?user_id={user.id}")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    # 3. GET /api/v1/interviews/plans/{plan_id} (owner vs cross-tenant 404)
    get_resp = client_with_session.get(f"/api/v1/interviews/plans/{plan_id}?user_id={user.id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["company_name"] == "CloudScale Data Technologies"

    iso_resp = client_with_session.get(
        f"/api/v1/interviews/plans/{plan_id}?user_id={other_user.id}"
    )
    assert iso_resp.status_code == 404

    # 4. POST /api/v1/interviews/mock/evaluate
    eval_resp = client_with_session.post(
        "/api/v1/interviews/mock/evaluate",
        json={
            "user_id": user.id,
            "plan_id": plan_id,
            "question_id": first_q["id"],
            "question_text": first_q["question"],
            "category": first_q["category"],
            "recommended_framing": first_q["recommended_framing"],
            "rubric_points": first_q["rubric_points"],
            "answer_text": (
                "First, I benchmarked the Python FastAPI service and PostgreSQL queries, "
                "added async connection pooling and covering indexes, and verified rollback "
                "safety with migration tests. I reduced p95 latency by 45% across 2000 rps."
            ),
            "save_to_db": True,
        },
    )
    assert eval_resp.status_code == 200, eval_resp.text
    fb_data = eval_resp.json()
    assert fb_data["id"] is not None
    assert len(fb_data["dimension_scores"]) == 4
    assert fb_data["rubric_score"] >= 60.0

    # 5. GET /api/v1/interviews/mock/history
    hist_resp = client_with_session.get(
        f"/api/v1/interviews/mock/history?user_id={user.id}&plan_id={plan_id}"
    )
    assert hist_resp.status_code == 200
    hist_data = hist_resp.json()
    assert len(hist_data) == 1
    assert hist_data[0]["rubric_score"] == fb_data["rubric_score"]

    # 6. DELETE /api/v1/interviews/plans/{plan_id}
    del_resp = client_with_session.delete(
        f"/api/v1/interviews/plans/{plan_id}?user_id={user.id}"
    )
    assert del_resp.status_code == 200
    assert client_with_session.get(f"/api/v1/interviews/plans/{plan_id}?user_id={user.id}").status_code == 404
