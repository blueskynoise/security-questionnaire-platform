"""The single path to an external AI provider (D27, docs/12 §5.5).

For every attempt (first try, retry, queued job), `invoke`:

1. opens a fresh database session and calls `processing.boundary.authorize`, which re-evaluates the
   current policy, destination, workload, source and record authorizations and holds, logs a decision
   and returns a permit or raises `ProcessingDenied`;
2. builds the payload from the permit only, verifies every item's text against its permitted digest,
   and minimizes known customer identifiers unless the policy allows originals;
3. consults the response cache, if any, only after authorization;
4. calls the provider and records `ai.call.completed` / `ai.call.failed` with ids and codes, no text.

A denial stops immediately: no later attempt runs.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.providers.base import (
    _GATEWAY_TOKEN,
    ModelProvider,
    OutboundItem,
    OutboundRequest,
    ProviderError,
    ProviderResult,
)
from sqp.config import Settings
from sqp.core.events import record_event
from sqp.ids import uuid7
from sqp.processing.boundary import Item, Permit, Prompt, authorize, digest, is_issued
from sqp.processing.eligibility import Identifiers, Workload
from sqp.processing.identifiers import Pseudonymizer


class UnknownPrompt(Exception):
    """The prompt id is not registered with the gateway. Nothing was authorized or sent."""


class ProviderUnavailable(Exception):
    """No adapter is registered for the destination's provider. Nothing was sent."""


class UsageGuard(Protocol):
    def reserve(
        self, permit: Permit, prompt_chars: int, max_output_tokens: int, run_id: uuid.UUID | None
    ) -> Any: ...
    def settle(
        self,
        reservation: Any,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        duration_ms: int,
        billed: bool | None = True,
        error_code: str | None = None,
    ) -> None: ...


class Cancelled(Exception):
    """The caller cancelled before the next attempt. Nothing more was sent."""


# Providers that charge money. They are never called without a usage guard.
PAID_PROVIDERS = frozenset({"anthropic"})


class ResponseCache(Protocol):
    def get(self, key: str) -> ProviderResult | None: ...
    def put(self, key: str, result: ProviderResult) -> None: ...


class AIGateway:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        settings: Settings,
        providers: Mapping[str, ModelProvider],
        prompts: Mapping[str, Prompt] | Sequence[Prompt] = (),
        cache: ResponseCache | None = None,
        usage: UsageGuard | None = None,
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._providers = dict(providers)
        self._cache = cache
        self._usage = usage
        self._key = settings.encryption_key.get_secret_value().encode()
        values = prompts.values() if isinstance(prompts, Mapping) else prompts
        self._prompts: dict[str, Prompt] = {p.id: p for p in values}

    def invoke(
        self,
        *,
        workload: Workload | str,
        destination_id: str | uuid.UUID,
        items: Sequence[Item],
        prompt_id: str,
        caller_ref: str | None = None,
        max_attempts: int = 1,
        max_output_tokens: int = 2000,
        effort: str = "low",
        run_id: uuid.UUID | None = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> ProviderResult:
        """Send `items` with a registered prompt. There is deliberately no free-text parameter: anything
        a feature wants the model to read must be an authorized content item."""
        prompt = self._prompts.get(prompt_id)
        if prompt is None:
            raise UnknownPrompt(f"prompt '{prompt_id}' is not registered")
        last: ProviderError | None = None
        for attempt in range(1, max(1, max_attempts) + 1):
            if cancelled is not None and cancelled():
                raise Cancelled()
            with self._sessions() as db:
                permit = authorize(
                    db,
                    self._settings,
                    workload=workload,
                    destination_id=destination_id,
                    items=items,
                    prompt=prompt,
                    caller_ref=caller_ref,
                    attempt=attempt,
                )
            if not is_issued(permit):  # pragma: no cover - authorize only returns issued permits
                raise RuntimeError("not an issued permit")
            provider = self._providers.get(permit.provider)
            if provider is None:
                self._event("ai.call.failed", permit, {"error": "provider_unavailable"})
                raise ProviderUnavailable(f"no adapter registered for provider '{permit.provider}'")
            request = self._build(permit, max_output_tokens, effort)
            key = self._cache_key(request) if self._cache is not None else None
            if self._cache is not None and key is not None:
                hit = self._cache.get(key)
                if hit is not None:
                    self._event("ai.call.cached", permit, {})
                    # A cached output takes the provenance of the request now authorized, never of the
                    # request that first produced it.
                    return dataclasses.replace(hit, provenance=tuple(items))
            reservation = None
            if self._usage is not None:
                try:
                    reservation = self._usage.reserve(permit, request.size_chars, max_output_tokens, run_id)
                except Exception as exc:
                    self._event("ai.call.blocked", permit, {"code": getattr(exc, "code", type(exc).__name__)})
                    raise
            elif permit.provider in PAID_PROVIDERS:
                self._event("ai.call.blocked", permit, {"code": "no_usage_guard"})
                raise ProviderUnavailable("a paid provider needs the usage ledger")
            started = time.monotonic()
            try:
                result = provider.complete(request)
            except ProviderError as exc:
                last = exc
                elapsed = int((time.monotonic() - started) * 1000)
                if self._usage is not None:
                    self._usage.settle(
                        reservation,
                        input_tokens=exc.input_tokens,
                        output_tokens=exc.output_tokens,
                        duration_ms=elapsed,
                        billed=exc.billed,
                        error_code=exc.code[:60],
                    )
                self._event(
                    "ai.call.failed",
                    permit,
                    {
                        "error": type(exc).__name__,
                        "code": exc.code[:60],
                        "retryable": exc.retryable,
                        "latency_ms": elapsed,
                        "input_tokens": exc.input_tokens,
                        "output_tokens": exc.output_tokens,
                        "usage_reported": exc.input_tokens is not None,
                    },
                )
                if not exc.retryable:
                    raise
                continue
            elapsed = int((time.monotonic() - started) * 1000)
            if self._usage is not None:
                self._usage.settle(
                    reservation,
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    duration_ms=elapsed,
                )
            self._event(
                "ai.call.completed",
                permit,
                {
                    "latency_ms": elapsed,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "usage_reported": result.input_tokens is not None and result.output_tokens is not None,
                    "stop_reason": (result.stop_reason or "")[:30] or None,
                },
            )
            result = dataclasses.replace(result, provenance=tuple(items))
            if self._cache is not None and key is not None:
                self._cache.put(key, dataclasses.replace(result, provenance=()))
            return result
        raise last if last is not None else RuntimeError("no attempt was made")

    def check(self, provider: str, model: str, credential_ref: str | None) -> str | None:
        """Test a connection: does the key work, and can it use the model? Returns None, or an error code.

        Nothing from the workspace is sent, so there is no content to authorize, and no tokens are used."""
        adapter = self._providers.get(provider)
        if adapter is None:
            return "provider_unavailable"
        try:
            adapter.check(model, credential_ref)
        except ProviderError as exc:
            return exc.code
        return None

    def _build(self, permit: Permit, max_output_tokens: int = 2000, effort: str = "low") -> OutboundRequest:
        sanitize = (
            Pseudonymizer(permit.known_identifiers, self._key)
            if permit.identifiers is Identifiers.PSEUDONYMIZE
            else None
        )
        items = []
        for p in permit.items:
            if digest(p.text) != p.digest:  # the payload is exactly what was authorized
                raise RuntimeError("payload does not match the permitted content")
            items.append(OutboundItem(p.kind, p.id, sanitize(p.text) if sanitize else p.text))
        return OutboundRequest(
            permit, tuple(items), _token=_GATEWAY_TOKEN, max_output_tokens=max_output_tokens, effort=effort
        )

    @staticmethod
    def _cache_key(request: OutboundRequest) -> str:
        p = request.permit
        body = {
            "workload": p.workload.value,
            "destination": p.destination_id,
            "model": p.model,
            "prompt": p.prompt.id,
            "prompt_digest": p.prompt.digest,
            "items": [digest(i.text) for i in request.items],
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()

    def _event(self, type_: str, permit: Permit, extra: dict[str, Any]) -> None:
        with self._sessions() as db:
            record_event(
                db,
                type=type_,
                subject_type="processing_decision",
                subject_id=permit.decision_id,
                idempotency_key=f"{type_}:{permit.decision_id}:{uuid7()}",
                actor_type="system",
                payload={
                    "workload": permit.workload.value,
                    "destination_id": permit.destination_id,
                    "provider": permit.provider,
                    "model": permit.model,
                    "policy_version": permit.policy_version,
                    "attempt": permit.attempt,
                    "prompt_id": permit.prompt.id,
                    "item_count": len(permit.items),
                    **extra,
                },
            )
            db.commit()
