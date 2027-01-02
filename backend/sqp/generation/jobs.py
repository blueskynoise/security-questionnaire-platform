"""Worker entry point for generation runs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from functools import lru_cache

from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.gateway import AIGateway
from sqp.config import Settings, get_settings
from sqp.db import make_engine, make_sessionmaker
from sqp.generation import runs

GatewayFactory = Callable[[sessionmaker[Session], Settings], AIGateway]
_gateway_factory: GatewayFactory | None = None


def set_gateway_factory(factory: GatewayFactory) -> None:
    """Called by the composition root (`sqp.wiring`) in the API and worker processes."""
    global _gateway_factory
    _gateway_factory = factory


def check_connection(
    provider: str,
    model: str,
    credential_ref: str | None,
    factory: sessionmaker[Session],
    settings: Settings,
) -> str | None:
    """Test an AI connection through the gateway. None when it works, else a short error code."""
    if _gateway_factory is None:
        raise RuntimeError("no AI gateway is registered in this process (sqp.wiring.register_adapters)")
    return _gateway_factory(factory, settings).check(provider, model, credential_ref)


@lru_cache(maxsize=1)
def _factory() -> sessionmaker[Session]:
    return make_sessionmaker(make_engine(get_settings().database_url))


def run_generation_job(
    run_id: str,
    factory: sessionmaker[Session] | None = None,
    settings: Settings | None = None,
    gateway: AIGateway | None = None,
) -> str:
    make = factory or _factory()
    cfg = settings or get_settings()
    if gateway is None:
        if _gateway_factory is None:
            raise RuntimeError("no AI gateway is registered in this process (sqp.wiring.register_adapters)")
        gateway = _gateway_factory(make, cfg)
    return runs.execute(uuid.UUID(run_id), make, cfg, gateway)
