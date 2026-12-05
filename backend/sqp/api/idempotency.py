"""Client-supplied Idempotency-Key support for create endpoints (02 §9)."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from sqp.api.errors import ApiError
from sqp.core.authz import Principal
from sqp.models import IdempotencyRecord

HEADER = "idempotency-key"


def run_idempotent(
    request: Request,
    db: Session,
    principal: Principal,
    body: Any,
    handler: Callable[[], tuple[int, Any]],
) -> JSONResponse:
    key = request.headers.get(HEADER)
    if not key:
        status, payload = handler()
        db.commit()
        return JSONResponse(jsonable_encoder(payload), status_code=status)
    if len(key) > 200:
        raise ApiError(400, "idempotency_key_invalid", "Idempotency-Key is too long.")
    scoped = f"{principal.person_id}:{request.method}:{request.url.path}:{key}"
    # Keyed, so request bodies that carry secrets (temporary passwords) cannot be brute-forced from a
    # database dump (review F13).
    secret = request.app.state.settings.secret_key.get_secret_value().encode()
    canonical = json.dumps(jsonable_encoder(body), sort_keys=True).encode()
    fingerprint = hmac.new(secret, b"idempotency:" + canonical, hashlib.sha256).hexdigest()
    existing = db.get(IdempotencyRecord, scoped)
    if existing is not None:
        if existing.request_fingerprint != fingerprint:
            raise ApiError(
                422, "idempotency_key_reused", "This Idempotency-Key was used with a different request."
            )
        return JSONResponse(existing.response_body, status_code=existing.status_code)
    status, payload = handler()
    encoded = jsonable_encoder(payload)
    db.add(
        IdempotencyRecord(
            key=scoped,
            person_id=principal.person_id,
            request_fingerprint=fingerprint,
            status_code=status,
            response_body=encoded,
        )
    )
    db.commit()
    return JSONResponse(encoded, status_code=status)
