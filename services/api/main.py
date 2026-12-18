from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from packages.db.session import ASYNC_DATABASE_URL, async_engine, init_db
from services.api.config import settings
from services.api.routers import (
    applications,
    audit,
    discovery,
    documents,
    emails,
    health,
    interviews,
    jobs,
    packages,
    profile,
    research,
)
from services.api.services.security import (
    default_rate_limiter,
    install_log_redaction_filter,
)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Auto-initialize SQLite schema in local dev without Docker Postgres."""
    if settings.environment != "testing" and (
        "sqlite" in ASYNC_DATABASE_URL
        or async_engine.url.get_backend_name() == "sqlite"
    ):
        await init_db()
    yield


def create_app() -> FastAPI:
    """Application factory for AgentFlow Backend API."""
    install_log_redaction_filter()

    app = FastAPI(
        title=settings.app_name,
        description=(
            "AgentFlow REST API - Multi-agent job-search copilot with human-in-the-loop "
            "approval gates, verifiable evidence grounding, and LangGraph workflow orchestration."
        ),
        version="0.1.0",
        debug=settings.debug,
        lifespan=_lifespan,
    )

    _llm_route_prefixes = (
        "/api/v1/profile/upload-resume",
        "/api/v1/discovery/start",
        "/api/v1/documents/",
        "/api/v1/emails/",
        "/api/v1/packages/",
        "/api/v1/interviews/",
        "/api/v1/research/",
    )

    @app.middleware("http")
    async def _security_and_rate_limit_middleware(request: Request, call_next):
        """Enforce cross-user X-User-Id checks, sliding-window rate limits, and security headers."""
        header_user_id = request.headers.get("X-User-Id")
        query_user_id = request.query_params.get("user_id")
        if header_user_id and query_user_id and header_user_id != query_user_id:
            return JSONResponse(
                status_code=403,
                content={"detail": "Forbidden: X-User-Id header does not match requested user_id."},
            )

        enforce_rate_limit = settings.rate_limit_enabled and (
            settings.environment != "testing"
            or request.headers.get("X-Enforce-Rate-Limit") == "true"
        )
        rate_remaining = None
        if enforce_rate_limit and not request.url.path.startswith("/health"):
            is_llm = any(request.url.path.startswith(prefix) for prefix in _llm_route_prefixes)
            client_ip = request.client.host if request.client else "unknown"
            bucket_key = f"{header_user_id or query_user_id or client_ip}:{'llm' if is_llm else 'gen'}"
            allowed, rate_remaining, retry_after = default_rate_limiter.check_and_record(
                bucket_key,
                is_llm_route=is_llm,
            )
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please retry shortly."},
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Remaining": "0",
                    },
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Cache-Control", "no-store")
        if rate_remaining is not None:
            response.headers["X-RateLimit-Remaining"] = str(rate_remaining)
        return response

    # CORS configuration (outermost middleware so CORS headers wrap 403/429/200 responses)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception):
        """Ensure unhandled 500 responses preserve CORS headers for local web clients."""
        origin = request.headers.get("origin")
        headers = {}
        if origin and (origin in settings.cors_origins or "*" in settings.cors_origins):
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
        return JSONResponse(
            status_code=500,
            content={"detail": f"Internal server error: {exc!s}"},
            headers=headers,
        )

    # Register Routers
    app.include_router(health.router)
    app.include_router(profile.router)
    app.include_router(jobs.router)
    app.include_router(discovery.router)
    app.include_router(documents.router)
    app.include_router(emails.router)
    app.include_router(research.router)
    app.include_router(interviews.router)
    app.include_router(packages.router)
    app.include_router(applications.router)
    app.include_router(audit.router)

    @app.get("/", tags=["Root"])
    async def root():
        return {
            "name": settings.app_name,
            "version": "0.1.0",
            "environment": settings.environment,
            "docs_url": "/docs",
            "health_url": "/health"
        }

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("services.api.main:app", host=settings.api_host, port=settings.api_port, reload=True)

