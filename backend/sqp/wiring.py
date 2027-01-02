"""Composition root: the one place that connects adapters to the core (11 §2).

Format adapters are registered here, and the AI gateway is assembled here with its provider adapters,
registered prompts and usage ledger. Features receive a gateway; they never import a provider.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqp.core.format_port import REGISTRY, register

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from sqp.ai.gateway import AIGateway
    from sqp.config import Settings


def register_adapters() -> None:
    from sqp.ai.access import set_gateway_factory
    from sqp.formats.csv.adapter import CsvAdapter

    if "csv" not in REGISTRY:
        register(CsvAdapter())
    set_gateway_factory(build_gateway)


def build_gateway(sessions: sessionmaker[Session], settings: Settings) -> AIGateway:
    from sqp.ai.budget import UsageLedger
    from sqp.ai.gateway import AIGateway
    from sqp.ai.providers.anthropic import AnthropicProvider
    from sqp.ai.providers.base import ModelProvider
    from sqp.ai.providers.deterministic import DeterministicProvider
    from sqp.generation import prompts as generation
    from sqp.library import prompts as library

    providers: dict[str, ModelProvider] = {
        "anthropic": AnthropicProvider(settings.ai_request_timeout_seconds)
    }
    if settings.ai_deterministic_provider:
        providers["deterministic"] = DeterministicProvider()
    prompts = [*generation.PROMPTS, *library.PROMPTS]
    return AIGateway(sessions, settings, providers, prompts, usage=UsageLedger(sessions, settings))
