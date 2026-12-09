"""A deterministic provider that records every request it receives, for policy-enforcement tests.

It never contacts any network. `respond` computes the result; `failures` makes the first N calls fail
with a retryable `ProviderError`; `before_call` runs before each call is recorded (tests use it to
change authorization state between attempts).
"""

from __future__ import annotations

from collections.abc import Callable

from sqp.ai.providers.base import OutboundRequest, ProviderError, ProviderResult


class RecordingProvider:
    def __init__(
        self,
        respond: Callable[[OutboundRequest], object] | None = None,
        failures: int = 0,
        before_call: Callable[[int], None] | None = None,
    ) -> None:
        self.requests: list[OutboundRequest] = []
        self.calls = 0
        self._respond = respond or (lambda r: {"ok": True, "items": len(r.items)})
        self._failures = failures
        self._before_call = before_call

    def complete(self, request: OutboundRequest) -> ProviderResult:
        self.calls += 1
        if self._before_call is not None:
            self._before_call(self.calls)
        self.requests.append(request)
        if self.calls <= self._failures:
            raise ProviderError("simulated_failure")
        return ProviderResult(output=self._respond(request))

    @property
    def sent_texts(self) -> list[str]:
        return [i.text for r in self.requests for i in r.items]
