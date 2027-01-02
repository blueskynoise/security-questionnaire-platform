"""Application factory."""

from __future__ import annotations

import logging
import secrets
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from sqp.api.deps import verify_route_actions
from sqp.api.errors import (
    ApiError,
    api_error_handler,
    database_error_handler,
    error_body,
    validation_error_handler,
)
from sqp.api.routes import (
    admin,
    auth,
    branding,
    generation,
    health,
    history,
    knowledge,
    people,
    processing,
    questionnaires,
    scenarios,
    scopes,
    search,
    setup,
)
from sqp.auth.sessions import SessionService
from sqp.config import Settings, get_settings
from sqp.core.environment import check_environment
from sqp.db import make_engine, make_sessionmaker
from sqp.knowledge import semantic
from sqp.models import Workspace
from sqp.processing.admin import AdminError
from sqp.questionnaires.common import ServiceError
from sqp.wiring import register_adapters

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)


def _setup_token(app: FastAPI, settings: Settings) -> str:
    """The token first-run setup requires. Without SQP_SETUP_TOKEN, a random one-time token is generated
    and logged while setup is still pending (it is useless once a workspace exists)."""
    if settings.setup_token is not None:
        return settings.setup_token.get_secret_value()
    token = secrets.token_urlsafe(24)
    try:
        with app.state.sessionmaker() as db:
            pending = db.scalar(select(Workspace.id).where(Workspace.id == 1)) is None
    except SQLAlchemyError:
        pending = True  # not migrated yet
    if pending:
        logging.getLogger("sqp.setup").warning(
            "First-run setup is pending. One-time setup token for this process: %s "
            "(set SQP_SETUP_TOKEN to choose your own)",
            token,
        )
    return token


def create_app(settings: Settings | None = None, *, check_env: bool = True) -> FastAPI:
    settings = settings or get_settings()
    if "*" in [p.strip() for p in settings.forwarded_allow_ips.split(",")]:
        # Trusting X-Forwarded-For from anyone lets clients choose their source address and bypass the
        # per-source login limit (review F4). Name the proxy instead.
        raise RuntimeError("SQP_FORWARDED_ALLOW_IPS must not be '*'; set the reverse proxy's address")
    app = FastAPI(
        title="Security Questionnaire Operations Platform",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # the schema is not served (review F10); app.openapi() still works internally
    )
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    app.state.session_service = SessionService(settings)

    if check_env:
        with app.state.sessionmaker() as db:
            check_environment(
                db, settings.environment
            )  # INV-11: refuse to start against the other environment

    # Semantic retrieval on but its model missing or altered: refuse to start instead of failing later.
    semantic.ranker(settings)

    app.state.setup_token = _setup_token(app, settings)
    register_adapters()
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(ServiceError, api_error_handler)
    app.add_exception_handler(AdminError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(DBAPIError, database_error_handler)

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)  # brand assets set a stricter one
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.url.path.startswith("/api"):
            response.headers.setdefault("Cache-Control", "no-store")
        if settings.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    for module in (
        health,
        setup,
        auth,
        people,
        scopes,
        admin,
        branding,
        questionnaires,
        history,
        processing,
        knowledge,
        generation,
        search,
        scenarios,
    ):
        app.include_router(module.router)

    @app.api_route(
        "/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False
    )
    async def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse(error_body("not_found", "No such API endpoint."), status_code=404)

    api_not_found.__sqp_public__ = "catch-all 404 for unknown API paths"  # type: ignore[attr-defined]

    if settings.frontend_dist:
        dist = Path(settings.frontend_dist).resolve()

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(dist):
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")

    verify_route_actions(app)
    return app
