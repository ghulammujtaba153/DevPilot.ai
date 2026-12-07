"""FastAPI application. API processes never execute repository code."""

from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes import (
    account,
    auth,
    console,
    credentials,
    github,
    members,
    notifications,
    organizations,
    repo_features,
    tasks,
    webhooks,
)
from app.config import Settings, get_settings
from app.core.logging import bind_context, configure_logging, reset_context
from app.core.ratelimit import RateLimiter


def create_app(settings: Settings | None = None, session_factory: sessionmaker[Session] | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging()
    if session_factory is None:
        from app.db.session import get_sessionmaker

        session_factory = get_sessionmaker()

    app = FastAPI(title="DevPilot AI", version="0.1.0")
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.webhook_limiter = RateLimiter(rate_per_minute=600, burst=200)
    app.state.user_limiter = RateLimiter(rate_per_minute=120, burst=60)

    @app.middleware("http")
    async def correlation(request: Request, call_next):
        cid = request.headers.get("x-request-id") or str(uuid.uuid4())
        token = bind_context(correlation_id=cid)
        try:
            response = await call_next(request)
        finally:
            reset_context(token)
        response.headers["x-request-id"] = cid
        return response

    @app.get("/health")
    def health():
        db_ok = True
        try:
            with session_factory() as s:
                s.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "unavailable",
            "kill_switch": settings.global_kill_switch,
        }

    app.include_router(webhooks.router)
    app.include_router(tasks.router)
    app.include_router(organizations.router)
    app.include_router(credentials.router)
    app.include_router(credentials.catalog_router)
    app.include_router(members.router)
    app.include_router(account.router)
    app.include_router(auth.router)
    app.include_router(github.router)
    app.include_router(repo_features.router)
    app.include_router(notifications.router)
    app.include_router(console.router)
    return app
# Run with: uvicorn app.main:create_app --factory
