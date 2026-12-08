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
from collections.abc import Mapping, Sequence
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
    ) -> None:
        self._sessions = sessions
        self._settings = settings
        self._providers = dict(providers)
        self._cache = cache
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
    ) -> ProviderResult:
        """Send `items` with a registered prompt. There is deliberately no free-text parameter: anything
        a feature wants the model to read must be an authorized content item."""
        prompt = self._prompts.get(prompt_id)
        if prompt is None:
            raise UnknownPrompt(f"prompt '{prompt_id}' is not registered")
        last: ProviderError | None = None
        for attempt in range(1, max(1, max_attempts) + 1):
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
            request = self._build(permit)
            key = self._cache_key(request) if self._cache is not None else None
            if self._cache is not None and key is not None:
                hit = self._cache.get(key)
                if hit is not None:
                    self._event("ai.call.cached", permit, {})
                    # A cached output takes the provenance of the request now authorized, never of the
                    # request that first produced it.
                    return dataclasses.replace(hit, provenance=tuple(items))
            started = time.monotonic()
            try:
                result = provider.complete(request)
            except ProviderError as exc:
                last = exc
                self._event(
                    "ai.call.failed",
                    permit,
                    {"error": type(exc).__name__, "code": exc.code[:60], "retryable": exc.retryable},
                )
                if not exc.retryable:
                    raise
                continue
            self._event(
                "ai.call.completed",
                permit,
                {
                    "latency_ms": int((time.monotonic() - started) * 1000),
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                },
            )
            result = dataclasses.replace(result, provenance=tuple(items))
            if self._cache is not None and key is not None:
                self._cache.put(key, dataclasses.replace(result, provenance=()))
            return result
        raise last if last is not None else RuntimeError("no attempt was made")

    def _build(self, permit: Permit) -> OutboundRequest:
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
        return OutboundRequest(permit, tuple(items), _token=_GATEWAY_TOKEN)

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
