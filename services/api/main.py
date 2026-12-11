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

    # CORS configuration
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

