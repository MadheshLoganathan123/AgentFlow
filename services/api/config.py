from typing import List, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Authoritative application settings loaded from environment or .env file."""
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "AgentFlow API"
    environment: str = "development"
    debug: bool = True
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: List[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"])

    database_url: str = "postgresql+asyncpg://agentflow:agentflow_dev_password@localhost:5432/agentflow"
    database_url_sync: str = "postgresql+psycopg2://agentflow:agentflow_dev_password@localhost:5432/agentflow"

    langgraph_checkpoint_saver: str = "memory"
    max_upload_size_mb: int = 15
    local_storage_path: str = "./uploads"

    # Open Source Lightweight Provider Configuration (Groq Open-Weight Model + Deterministic Fallback)
    llm_provider: str = "groq"
    llm_model_name: str = "qwen/qwen3.8-27b"
    embedding_model_name: str = "tfidf_local"
    embedding_provider: str = "tfidf"

    # Groq API Configuration
    groq_api_key: Optional[str] = None
    groq_model_name: str = "qwen/qwen3.8-27b"

    # Legacy Hugging Face Configuration (kept for backwards-compatibility with existing mocks)
    hf_token: Optional[str] = None
    hf_model_name: str = "Qwen/Qwen2.5-1.5B-Instruct"
    hf_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    # Tavily web search configuration
    tavily_api_key: Optional[str] = None

    # Week 5 Security, Rate Limiting & Model Budget Guardrails
    rate_limit_enabled: bool = True
    rate_limit_rpm: int = 120
    rate_limit_llm_rpm: int = 30
    daily_token_budget: int = 500_000
    daily_llm_request_limit: int = 250


settings = Settings()

