"""Worker entry point for generation runs."""

from __future__ import annotations

import uuid
from functools import lru_cache

from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.access import gateway_for
from sqp.ai.gateway import AIGateway
from sqp.config import Settings, get_settings
from sqp.db import make_engine, make_sessionmaker
from sqp.generation import runs


def check_connection(
    provider: str,
    model: str,
    credential_ref: str | None,
    factory: sessionmaker[Session],
    settings: Settings,
) -> str | None:
    """Test an AI connection through the gateway. None when it works, else a short error code."""
    return gateway_for(factory, settings).check(provider, model, credential_ref)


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
    return runs.execute(uuid.UUID(run_id), make, cfg, gateway or gateway_for(make, cfg))
