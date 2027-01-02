"""The request type every provider adapter accepts, and the provider protocol (D27, docs/12 §5.5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from sqp.ai.pricing import CHARS_PER_TOKEN
from sqp.processing.boundary import Derived, Item, Permit, is_issued

# Held by `sqp.ai.gateway`. An OutboundRequest built without it (anywhere but the gateway) is refused.
_GATEWAY_TOKEN = object()


@dataclass(frozen=True)
class OutboundItem:
    kind: str
    id: str
    text: str = field(repr=False)  # after identifier minimization


@dataclass(frozen=True, eq=False)
class OutboundRequest:
    """What a provider adapter receives: the permit's registered prompt and the permitted items only."""

    permit: Permit
    items: tuple[OutboundItem, ...]
    _token: object = field(default=None, repr=False, compare=False)
    # Request options (no content): the output bound the budget reserved for, and reasoning effort.
    max_output_tokens: int = 2000
    effort: str = "low"

    def __post_init__(self) -> None:
        if self._token is not _GATEWAY_TOKEN:
            raise TypeError("OutboundRequest can only be built by sqp.ai.gateway.AIGateway")
        if not is_issued(self.permit):  # copies made with dataclasses.replace() are not issued permits
            raise TypeError("OutboundRequest needs a Permit issued by the processing boundary")
        if [(i.kind, i.id) for i in self.items] != [(p.kind, p.id) for p in self.permit.items]:
            raise ValueError("OutboundRequest items must be exactly the permitted items")

    @property
    def system(self) -> str:
        return self.permit.prompt.text

    @property
    def schema(self) -> str | None:
        return self.permit.prompt.schema

    @property
    def size_chars(self) -> int:
        """Prompt size in *ASCII-equivalent* characters, for the cost reservation. ASCII counts once;
        each UTF-8 byte of any other character counts as a whole token's worth (CJK and similar scripts
        can tokenize at a token or more per character, so a plain character count would under-reserve)."""
        texts = [self.system, self.schema or "", *(i.text for i in self.items)]
        return sum(_ascii_equivalent(t) for t in texts) + 80 * len(self.items)


def _ascii_equivalent(text: str) -> int:
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    other_bytes = len(text.encode("utf-8")) - ascii_chars
    return ascii_chars + int(other_bytes * CHARS_PER_TOKEN + 0.999)


@dataclass(frozen=True)
class ProviderResult:
    output: Any
    input_tokens: int | None = None
    output_tokens: int | None = None
    stop_reason: str | None = None
    provider_request_id: str | None = None
    # Set by the gateway, never by an adapter: the content items the request was authorized for. Model
    # output inherits its processing provenance from these automatically (docs/12 §3, R-PROV).
    provenance: tuple[Item, ...] = field(default=(), repr=False)

    def derived(self, text: str) -> Derived:
        """Content derived from this output, carrying every authorized input as its sources.

        Use this rather than declaring sources by hand: a feature cannot then give model output (or a
        summary, transformation or cached copy of it) broader processing rights than its inputs."""
        if not self.provenance:
            raise ValueError("this result has no recorded provenance (it did not come from the gateway)")
        return Derived(text, self.provenance)


class ProviderError(Exception):
    """A provider failure. `code` is a short machine code; messages must never contain request content.

    `billed` is False when the provider rejected the request before processing it, None when that is
    unknown (timeouts, dropped connections, server errors). Token counts are set only when the provider
    reported them (for example with a refusal)."""

    def __init__(
        self,
        code: str,
        retryable: bool = True,
        *,
        billed: bool | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self.code = code
        self.retryable = retryable
        self.billed = billed
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        super().__init__(code)


class ModelProvider(Protocol):
    def complete(self, request: OutboundRequest) -> ProviderResult: ...

    def check(self, model: str, credential_ref: str | None) -> None:
        """Whether the credential works and the model is available to it. Sends no workspace content and
        uses no tokens. Raises `ProviderError` when it does not."""
        ...
