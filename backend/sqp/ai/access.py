"""Where features get an AI gateway. The composition root (`sqp.wiring`) registers how to build one; the
features that use AI ask here, and never see a provider."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.gateway import AIGateway
from sqp.config import Settings

GatewayFactory = Callable[[sessionmaker[Session], Settings], AIGateway]
_gateway_factory: GatewayFactory | None = None


def set_gateway_factory(factory: GatewayFactory) -> None:
    """Called by the composition root in the API and worker processes."""
    global _gateway_factory
    _gateway_factory = factory


def gateway_for(sessions: sessionmaker[Session], settings: Settings) -> AIGateway:
    if _gateway_factory is None:
        raise RuntimeError("no AI gateway is registered in this process (sqp.wiring.register_adapters)")
    return _gateway_factory(sessions, settings)
