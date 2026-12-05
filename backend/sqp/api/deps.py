"""Request dependencies: database session, principal resolution, CSRF, declared route actions.

Every /api route must depend on either `require(action)` or `public(...)`. `verify_route_actions`
fails application start-up otherwise (INV-19).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session, sessionmaker

from sqp.api.errors import ApiError, forbidden, unauthenticated
from sqp.auth.sessions import CSRF_HEADER, SESSION_COOKIE, SessionService
from sqp.auth.tokens import constant_time_equal
from sqp.config import Settings
from sqp.core.authz import Action, Principal, can
from sqp.core.events import record_event
from sqp.ids import uuid7
from sqp.models import UserSession

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CLIENT_HEADER = "x-sqp-client"


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_db(request: Request) -> Iterator[Session]:
    factory: sessionmaker[Session] = request.app.state.sessionmaker
    db = factory()
    try:
        yield db
    finally:
        db.rollback()  # handlers commit explicitly; anything uncommitted is discarded
        db.close()


def source_of(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_origin(request: Request, settings: Settings) -> None:
    origin = request.headers.get("origin")
    if not origin:
        return
    allowed = set(settings.allowed_origins)
    host = request.headers.get("host", "")
    parsed = urlsplit(origin)
    if origin in allowed or parsed.netloc == host:
        return
    raise ApiError(403, "origin_rejected", "Cross-origin request rejected.")


def _resolve(request: Request, db: Session) -> tuple[Principal, UserSession] | None:
    cached = getattr(request.state, "auth", None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]
    service: SessionService = request.app.state.session_service
    resolved = service.resolve(db, request.cookies.get(SESSION_COOKIE))
    request.state.auth = resolved
    return resolved


def optional_principal(request: Request, db: Session = Depends(get_db)) -> Principal | None:
    resolved = _resolve(request, db)
    if resolved is not None:
        db.commit()  # persist last_seen updates
    return resolved[0] if resolved else None


def _audit_denial(request: Request, principal: Principal, action: Action) -> None:
    factory: sessionmaker[Session] = request.app.state.sessionmaker
    with factory() as audit_db:  # separate transaction: the request's work is discarded
        record_event(
            audit_db,
            type="authz.denied",
            category="audit",
            subject_type="action",
            subject_id=action.value,
            idempotency_key=f"authz.denied:{uuid7()}",
            actor_type="user",
            actor_id=principal.person_id,
            payload={
                "method": request.method,
                "route": request.scope.get("route").path_format  # type: ignore[union-attr]
                if request.scope.get("route")
                else request.url.path,
            },
        )
        audit_db.commit()


def require(action: Action) -> Any:
    def dependency(request: Request, db: Session = Depends(get_db)) -> Principal:
        settings: Settings = request.app.state.settings
        resolved = _resolve(request, db)
        if resolved is None:
            raise unauthenticated()
        principal, session_row = resolved
        if request.method not in SAFE_METHODS:
            _check_origin(request, settings)
            sent = request.headers.get(CSRF_HEADER, "")
            if not sent or not constant_time_equal(sent, session_row.csrf_token):
                raise ApiError(403, "csrf_failed", "Your session token is missing or stale. Reload the page.")
        if principal.must_change_password and action not in (Action.ME_READ, Action.PASSWORD_CHANGE):
            raise ApiError(403, "password_change_required", "Change your temporary password to continue.")
        if not can(principal, action):
            _audit_denial(request, principal, action)
            raise forbidden()
        db.commit()  # persist last_seen updates before handler work
        return principal

    dependency.__sqp_action__ = action  # type: ignore[attr-defined]
    return Depends(dependency)


def public(reason: str) -> Any:
    """Marks a route as intentionally unauthenticated. Mutating public routes need the client header."""

    def dependency(request: Request) -> None:
        if request.method not in SAFE_METHODS:
            _check_origin(request, request.app.state.settings)
            if request.headers.get(CLIENT_HEADER) != "web":
                raise ApiError(400, "client_header_required", "Missing client header.")

    dependency.__sqp_public__ = reason  # type: ignore[attr-defined]
    return Depends(dependency)


def _declared(route: APIRoute) -> tuple[str | None, str | None]:
    stack = list(route.dependant.dependencies)
    action = None
    public_reason = getattr(route.endpoint, "__sqp_public__", None)
    while stack:
        dep = stack.pop()
        call: Callable[..., Any] | None = dep.call
        if call is not None:
            action = action or getattr(call, "__sqp_action__", None)
            public_reason = public_reason or getattr(call, "__sqp_public__", None)
        stack.extend(dep.dependencies)
    return action, public_reason


def _api_routes(routes: list[Any]) -> Iterator[APIRoute]:
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            # FastAPI >= 0.16x wraps included routers. Our routers carry their own prefix and route-level
            # dependencies, so include-time prefixes or dependencies would bypass this walk: refuse them.
            ctx = getattr(route, "include_context", None)
            if getattr(ctx, "prefix", "") or getattr(ctx, "dependencies", None):
                raise RuntimeError(
                    "include_router(prefix=/dependencies=) is not supported; set them on the router"
                )
            yield from _api_routes(route.original_router.routes)
        elif getattr(route, "path", "").startswith("/api"):
            # Plain Starlette routes, websocket routes and mounts carry no declared action and are not in
            # the OpenAPI cross-check, so nothing but APIRoute may serve /api (review F10).
            raise RuntimeError(f"unsupported route type {type(route).__name__} at {route.path}")


def route_declarations(app: FastAPI) -> list[tuple[str, str, str | None, str | None]]:
    out = []
    for route in _api_routes(app.router.routes):
        if route.path.startswith("/api"):
            action, reason = _declared(route)
            for method in sorted(route.methods or []):
                out.append((method, route.path, action, reason))
    return out


def verify_route_actions(app: FastAPI) -> None:
    declared = route_declarations(app)
    missing = [(m, p) for m, p, a, r in declared if a is None and r is None]
    if missing:
        raise RuntimeError(f"API routes without a declared authorization action: {missing}")
    # Fail closed if the route walk missed anything the application actually serves.
    seen = {(m, p) for m, p, _, _ in declared}
    for path, ops in app.openapi().get("paths", {}).items():
        for method in ops:
            if path.startswith("/api") and (method.upper(), path) not in seen:
                raise RuntimeError(f"route {method.upper()} {path} was not inspected for authorization")
