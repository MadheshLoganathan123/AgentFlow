import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from packages.contracts.job import RawJobPayload
from packages.contracts.profile import WorkModePreference
from services.api.main import app
from services.api.services.extractor import ResumeExtractorService
from services.api.services.groq_client import GroqClient
from services.api.services.job_adapters.ingestion_service import IngestionRunSummary
from services.api.services.web_research import WebResearchTool
from services.orchestrator.job_discovery_workflow import node_job_discovery


def test_groq_client_initialization_and_testing_guard():
    """Verify explicit token enables GroqClient while testing default disables live calls."""
    client = GroqClient(token="test-groq-token-000", model="llama-3.3-70b-versatile")
    assert client.token == "test-groq-token-000"
    assert client.model == "llama-3.3-70b-versatile"
    assert client.is_configured is True
    assert client._get_headers()["Authorization"] == "Bearer test-groq-token-000"

    empty_client = GroqClient(token="", model="llama-3.3-70b-versatile")
    assert empty_client.is_configured is False
    assert "Authorization" not in empty_client._get_headers()


@pytest.mark.asyncio
async def test_groq_extract_structured_resume_success():
    """Verify structured resume parsing via Groq OpenAI-compatible completions endpoint."""
    client = GroqClient(token="test-groq-token-000", model="llama-3.3-70b-versatile")
    fake_payload = {
        "choices": [
            {
                "message": {
                    "content": json.dumps({
                        "full_name": "Priya Nair",
                        "email": "priya@example.com",
                        "phone": "555-0142",
                        "primary_location": "Bengaluru, IN",
                        "work_modes": ["remote"],
                        "target_job_titles": ["Staff Backend Engineer"],
                        "total_years_experience": 8.0,
                        "skills": [{"name": "Python", "category": "technical"}],
                    })
                }
            }
        ]
    }
    mock_resp = httpx.Response(200, json=fake_payload)
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_resp)):
        parsed = await client.extract_structured_resume("Priya Nair Staff Backend Engineer")

    assert parsed is not None
    assert parsed["full_name"] == "Priya Nair"
    assert parsed["total_years_experience"] == 8.0


@pytest.mark.asyncio
async def test_groq_generate_job_search_queries_with_fallback_and_llm():
    """Verify deterministic query fallback when unconfigured and JSON query parsing when live."""
    profile = {
        "target_job_titles": ["Staff Python Engineer", "Platform Architect"],
        "skills": [{"name": "Python"}, {"name": "FastAPI"}, {"name": "Kubernetes"}],
        "primary_location": "Remote",
        "work_modes": ["remote"],
    }

    offline_client = GroqClient(token="")
    fallback_queries = await offline_client.generate_job_search_queries(profile, max_queries=3)
    assert len(fallback_queries) >= 1
    assert any("Staff Python Engineer" in q for q in fallback_queries)

    online_client = GroqClient(token="test-groq-token-000")
    mock_resp = httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": '["Staff Python Engineer FastAPI Remote", "Platform Architect Kubernetes"]'
                    }
                }
            ]
        },
    )
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_resp)):
        llm_queries = await online_client.generate_job_search_queries(profile, max_queries=3)

    assert llm_queries == [
        "Staff Python Engineer FastAPI Remote",
        "Platform Architect Kubernetes",
    ]


@pytest.mark.asyncio
async def test_extractor_defaults_to_groq_model_version():
    """Verify ResumeExtractorService tags parsed profiles with groq_ when using GroqClient."""
    service = ResumeExtractorService()
    mock_groq = GroqClient(token="test-groq-token-000", model="llama-3.3-70b-versatile")
    mock_groq.extract_structured_resume = AsyncMock(
        return_value={
            "full_name": "Priya Nair",
            "email": "priya@example.com",
            "work_modes": ["remote"],
            "target_job_titles": ["Backend Engineer"],
            "total_years_experience": 5.0,
            "skills": [],
            "work_experience": [],
            "education": [],
            "certifications": [],
            "projects": [],
        }
    )

    profile = await service.parse_profile_async(
        "Priya Nair Backend Engineer 5 years Python",
        llm_client=mock_groq,
    )
    assert profile.full_name == "Priya Nair"
    assert WorkModePreference.REMOTE in profile.work_modes
    assert profile.model_version == "groq_llama-3.3-70b-versatile"


@pytest.mark.asyncio
async def test_web_research_live_tavily_allowlist_and_groq_enrichment():
    """Verify Tavily live sources undergo strict allowlist checks before Groq enrichment."""
    groq = GroqClient(token="test-groq-token-000")
    groq.extract_company_insights = AsyncMock(
        return_value={
            "tech_stack": ["Rust + Python high-throughput ledger"],
            "culture": ["Written RFC-driven engineering decisions"],
            "milestones": ["Expanded global multi-currency payouts"],
        }
    )
    tool = WebResearchTool(
        tavily_api_key="test-tavily-token-000",
        groq_client=groq,
    )

    tavily_payload = {
        "results": [
            {
                "title": "Stripe Engineering Blog — Ledger Architecture",
                "url": "https://engineering.stripe.com/ledger",
                "content": "How Stripe builds deterministic payment ledgers.",
                "score": 0.96,
            },
            {
                "title": "Unverified Forum Rumors",
                "url": "https://glassdoor.com/Reviews/Stripe.htm",
                "content": "Random anonymous reviews.",
                "score": 0.4,
            },
        ]
    }
    mock_resp = httpx.Response(200, json=tavily_payload)
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_resp)):
        summary = await tool.research_company("Stripe", role_title="Backend Engineer")

    urls = [s.source_url for s in summary.sources]
    assert "https://engineering.stripe.com/ledger" in urls
    assert all("glassdoor.com" not in u for u in urls)
    assert any("glassdoor.com" in w for w in summary.warnings)
    assert "Rust + Python high-throughput ledger" in summary.tech_stack_observations


def test_node_job_discovery_runs_groq_queries_and_deduplicates_tavily():
    """Verify node_job_discovery builds Groq queries, runs Tavily across queries, and deduplicates."""
    sample_job_1 = RawJobPayload(
        source_name="tavily",
        source_job_id="tavily-acme-123",
        source_url="https://jobs.lever.co/acme/123",
        destination_url="https://jobs.lever.co/acme/123",
        title="Staff Python Engineer",
        organization="Acme",
        location="Remote",
        description_raw="Build FastAPI systems",
    )
    sample_job_2 = RawJobPayload(
        source_name="tavily",
        source_job_id="tavily-beta-456",
        source_url="https://boards.greenhouse.io/beta/456",
        destination_url="https://boards.greenhouse.io/beta/456",
        title="Platform Architect",
        organization="Beta",
        location="Remote",
        description_raw="Own Kubernetes infra",
    )

    call_queries = []

    async def fake_ingest_jobs(self, query=None, location=None, sources=None, limit_per_source=15):
        call_queries.append((query, list(sources or [])))
        if len(call_queries) == 1:
            return IngestionRunSummary(
                total_jobs=1,
                jobs=[sample_job_1],
                source_counts={"tavily": 1},
                duration_seconds=0.1,
                retrieved_at="2026-01-01T00:00:00Z",
            )
        return IngestionRunSummary(
            total_jobs=2,
            jobs=[sample_job_1, sample_job_2],
            source_counts={"tavily": 2},
            duration_seconds=0.1,
            retrieved_at="2026-01-01T00:00:00Z",
        )

    fake_registry = type("Reg", (), {"list_source_names": lambda self: ["mock_adapter", "tavily", "greenhouse"]})()

    with patch("services.api.config.settings.environment", "development"), patch(
        "services.api.services.job_adapters.default_adapter_registry",
        fake_registry,
    ), patch(
        "services.api.services.job_adapters.JobIngestionService.ingest_jobs",
        new=fake_ingest_jobs,
    ), patch(
        "services.api.services.groq_client.GroqClient.generate_job_search_queries",
        new=AsyncMock(return_value=["Staff Python Engineer", "Platform Architect"]),
    ):
        result = node_job_discovery({
            "workflow_id": "wf_test_groq_tavily",
            "user_id": "usr_1",
            "extracted_profile": {
                "target_job_titles": ["Staff Python Engineer"],
                "skills": [{"name": "Python"}],
                "primary_location": "Remote",
            },
            "discovery_limit": 10,
            "audit_trail": [],
            "errors": [],
        })

    assert len(result["raw_job_payloads"]) == 2
    assert call_queries[0] == ("Staff Python Engineer", ["tavily", "greenhouse"])
    assert call_queries[1] == ("Platform Architect", ["tavily"])
    assert result["audit_trail"][-1]["generated_queries"] == [
        "Staff Python Engineer",
        "Platform Architect",
    ]


def test_discovery_providers_endpoint_exposes_no_secrets():
    """Verify /api/v1/discovery/providers exposes boolean provider flags only."""
    client = TestClient(app)
    res = client.get("/api/v1/discovery/providers")
    assert res.status_code == 200
    body = res.json()
    assert body["llm_provider"] == "groq"
    assert "llm_model" in body
    assert isinstance(body["groq_configured"], bool)
    assert isinstance(body["tavily_configured"], bool)
    assert isinstance(body["active_job_sources"], list)
    serialized = json.dumps(body)
    assert "gsk_" not in serialized
    assert "tvly-" not in serialized
