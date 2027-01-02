"""Published list prices used to *estimate* cost (USD per million tokens), and the reservation estimate.

These are estimates for budgeting, not invoices: the provider's billing is authoritative. A model not
listed here has no estimate, and the budget refuses to call it (an unknown price could be anything).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float
    # Prompts above this many input tokens are billed at the `long_*` rates (if any).
    long_threshold: int | None = None
    long_input_per_mtok: float | None = None
    long_output_per_mtok: float | None = None


PRICES: dict[str, Price] = {
    "claude-opus-5-6": Price(4.0, 20.0),
    "claude-sonnet-5-6": Price(2.0, 10.0),
    "claude-opus-5-5": Price(4.0, 20.0),
    "claude-sonnet-5-5": Price(2.0, 10.0),
    "claude-haiku-5-5": Price(0.10, 0.50, 100_000, 0.50, 2.50),
    # Deterministic local providers cost nothing.
    "deterministic-v1": Price(0.0, 0.0),
}

SELECTABLE_MODELS = (
    "claude-sonnet-5-6",
    "claude-opus-5-6",
    "claude-haiku-5-5",
    "claude-sonnet-5-5",
    "claude-opus-5-5",
)

# Conservative: real English text averages about 4 characters per token; assume 2.5 so the reservation
# over- rather than under-estimates the prompt.
CHARS_PER_TOKEN = 2.5


def price(model: str) -> Price | None:
    return PRICES.get(model)


def micros(p: Price, input_tokens: int, output_tokens: int) -> int:
    long = p.long_threshold is not None and input_tokens > p.long_threshold
    pin = p.long_input_per_mtok if long and p.long_input_per_mtok is not None else p.input_per_mtok
    pout = p.long_output_per_mtok if long and p.long_output_per_mtok is not None else p.output_per_mtok
    # USD per Mtok == micro-USD per token.
    return int(round(input_tokens * pin + output_tokens * pout))


def estimate_input_tokens(chars: int) -> int:
    return int(chars / CHARS_PER_TOKEN) + 50


# The reservation uses the long-context rates once the estimate comes within this fraction of the
# threshold, because the estimate is approximate and billing switches rate on the exact count.
LONG_RATE_MARGIN = 0.8


def worst_case_micros(p: Price, prompt_chars: int, max_output_tokens: int) -> int:
    tokens = estimate_input_tokens(prompt_chars)
    if p.long_threshold is not None and tokens > p.long_threshold * LONG_RATE_MARGIN:
        pin = p.long_input_per_mtok if p.long_input_per_mtok is not None else p.input_per_mtok
        pout = p.long_output_per_mtok if p.long_output_per_mtok is not None else p.output_per_mtok
        return int(round(tokens * pin + max_output_tokens * pout))
    return micros(p, tokens, max_output_tokens)
