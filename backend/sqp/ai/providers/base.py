"""The request type every provider adapter accepts, and the provider protocol (D27, docs/12 §5.5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from sqp.processing.boundary import Permit

# Held by `sqp.ai.gateway`. An OutboundRequest built without it (anywhere but the gateway) is refused.
_GATEWAY_TOKEN = object()


@dataclass(frozen=True)
class OutboundItem:
    kind: str
    id: str
    text: str = field(repr=False)  # after identifier minimization


@dataclass(frozen=True)
class OutboundRequest:
    permit: Permit
    system: str = field(repr=False)  # fixed, versioned instructions from code; never record content
    items: tuple[OutboundItem, ...]
    schema: str | None = None
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _GATEWAY_TOKEN:
            raise TypeError("OutboundRequest can only be built by sqp.ai.gateway.AIGateway")
        if not isinstance(self.permit, Permit):
            raise TypeError("OutboundRequest needs a Permit")
        if [(i.kind, i.id) for i in self.items] != [(p.kind, p.id) for p in self.permit.items]:
            raise ValueError("OutboundRequest items must be exactly the permitted items")


@dataclass(frozen=True)
class ProviderResult:
    output: Any
    input_tokens: int | None = None
    output_tokens: int | None = None


class ProviderError(Exception):
    """A provider failure. `code` is a short machine code; messages must never contain request content."""

    def __init__(self, code: str, retryable: bool = True) -> None:
        self.code = code
        self.retryable = retryable
        super().__init__(code)


class ModelProvider(Protocol):
    def complete(self, request: OutboundRequest) -> ProviderResult: ...
