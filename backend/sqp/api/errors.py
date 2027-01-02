from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError

from sqp.db import transient


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


async def api_error_handler(_: Request, exc: Exception) -> JSONResponse:
    """Serves ApiError and the services' ServiceError, which carry the same four fields."""
    status, code, message, details = exc.status, exc.code, exc.message, exc.details  # type: ignore[attr-defined]
    return JSONResponse(error_body(code, message, details), status_code=status)


async def database_error_handler(_: Request, exc: Exception) -> JSONResponse:
    """Two people changing the same thing at once is nobody's fault: one of them is asked to repeat it. A NUL
    character, which no text column can hold, is a mistake in what was sent."""
    if isinstance(exc, DataError) and "NUL" in str(exc.orig):
        return JSONResponse(
            error_body("validation_error", "The text contains a character that can't be stored."),
            status_code=422,
        )
    if not transient(exc):
        raise exc
    message = "Someone else was changing the same thing at that moment, so nothing was saved. Try again."
    return JSONResponse(error_body("busy", message), status_code=409)


async def validation_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    details = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()]
    return JSONResponse(error_body("validation_error", "The request is not valid.", details), status_code=422)


def not_found(what: str = "Resource") -> ApiError:
    return ApiError(404, "not_found", f"{what} not found.")


def forbidden() -> ApiError:
    return ApiError(403, "forbidden", "You don't have permission to do this.")


def unauthenticated() -> ApiError:
    return ApiError(401, "unauthenticated", "Sign in to continue.")
