from datetime import datetime, timezone

from fastapi import APIRouter, status
from pydantic import BaseModel

from services.api.config import settings

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    environment: str
    llm_provider: str
    llm_model: str
    groq_configured: bool
    tavily_configured: bool
    timestamp: datetime


@router.get("/health", response_model=HealthResponse, status_code=status.HTTP_200_OK)
async def health_check():
    """Health check endpoint to verify API readiness, LLM, and search status."""
    from services.api.services.groq_client import GroqClient

    groq = GroqClient()
    return HealthResponse(
        status="healthy",
        service=settings.app_name,
        version="0.1.0",
        environment=settings.environment,
        llm_provider=settings.llm_provider,
        llm_model=settings.groq_model_name if settings.llm_provider == "groq" else settings.llm_model_name,
        groq_configured=groq.is_configured,
        tavily_configured=bool(settings.tavily_api_key) and settings.environment != "testing",
        timestamp=datetime.now(timezone.utc),
    )

