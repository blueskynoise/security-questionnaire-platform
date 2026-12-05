"""INV-11: production and demo never share a database; synthetic seeding is guarded."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from sqp import cli
from sqp.app import create_app
from sqp.config import Environment
from sqp.core.environment import EnvironmentMismatchError, require_demo
from sqp.models import Person, ScopeEntity, Workspace
from tests.conftest import Client, do_setup, make_settings


def _app(database_url: str, env: Environment):  # type: ignore[no-untyped-def]
    return create_app(make_settings(database_url, env))


def test_setup_records_configured_environment(database_url, db) -> None:  # type: ignore[no-untyped-def]
    with Client(_app(database_url, Environment.DEMO)) as c:
        do_setup(c)
    assert db.get(Workspace, 1).environment == "demo"


def test_app_refuses_to_start_against_other_environment(database_url) -> None:  # type: ignore[no-untyped-def]
    with Client(_app(database_url, Environment.DEMO)) as c:
        do_setup(c)
    with pytest.raises(EnvironmentMismatchError):
        _app(database_url, Environment.PRODUCTION)


def test_environment_column_is_immutable(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(DBAPIError, match="immutable"):
        db.execute(text("update workspace set environment = 'demo'"))
    db.rollback()


def test_settings_api_cannot_change_environment(admin_client) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.patch("/api/settings", json={"environment": "demo"})
    assert r.status_code == 422


def test_require_demo_refuses_production_config(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(EnvironmentMismatchError):
        require_demo(db, Environment.PRODUCTION)


def test_require_demo_refuses_production_database_even_with_demo_config(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(EnvironmentMismatchError):
        require_demo(db, Environment.DEMO)


def test_require_demo_refuses_before_setup(db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(EnvironmentMismatchError):
        require_demo(db, Environment.DEMO)


def test_demo_seed_refused_in_production(admin_client, db, database_url, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(cli, "get_settings", lambda: make_settings(database_url, Environment.PRODUCTION))
    assert cli.demo_seed() == 2
    assert db.scalar(select(func.count()).select_from(ScopeEntity)) == 0
    assert db.scalar(select(func.count()).select_from(Person)) == 1


def test_demo_seed_in_demo_is_synthetic_and_idempotent(database_url, db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    with Client(_app(database_url, Environment.DEMO)) as c:
        do_setup(c)
    monkeypatch.setattr(cli, "get_settings", lambda: make_settings(database_url, Environment.DEMO))
    assert cli.demo_seed() == 0
    assert cli.demo_seed() == 0
    scopes = db.scalars(select(ScopeEntity)).all()
    assert len(scopes) == len(cli.SYNTHCO_SCOPES)
    assert all(s.attributes.get("synthetic") is True for s in scopes)
    seeded = db.scalars(select(Person).where(Person.email.like("%@synthco.example"))).all()
    assert len(seeded) == len(cli.SYNTHCO_PEOPLE)
    assert not any(p.login_enabled for p in seeded)
