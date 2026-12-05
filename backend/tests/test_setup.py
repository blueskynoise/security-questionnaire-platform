"""A fresh workspace starts empty: setup creates only the workspace and its first administrator."""

from __future__ import annotations

from sqlalchemy import func, select, text

from sqp.core.events import events_of_type
from tests.conftest import do_setup


def test_setup_status_before_and_after(client) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/api/setup").json() == {"setup_required": True, "environment": "production"}
    do_setup(client)
    assert client.get("/api/setup").json()["setup_required"] is False


def test_fresh_workspace_is_empty(client, db) -> None:  # type: ignore[no-untyped-def]
    body = do_setup(client)
    assert body["authenticated"] is True
    assert sorted(body["person"]["roles"]) == ["admin", "compliance"]
    counts = {
        t: db.scalar(text(f"select count(*) from {t}"))
        for t in ["people", "scope_entities", "identity_links", "local_credentials", "workspace"]
    }
    assert counts == {
        "people": 1,
        "scope_entities": 0,
        "identity_links": 1,
        "local_credentials": 1,
        "workspace": 1,
    }
    types = sorted(db.scalars(text("select type from events")).all())
    assert types == [
        "auth.login_succeeded",
        "person.created",
        "role.granted",
        "role.granted",
        "workspace.created",
    ]


def test_setup_only_once(client) -> None:  # type: ignore[no-untyped-def]
    do_setup(client)
    r = client.post(
        "/api/setup",
        json={
            "workspace_name": "Again",
            "admin_display_name": "X",
            "admin_email": "x@example.test",
            "admin_password": "another long password",
        },
    )
    assert r.status_code == 409


def test_setup_enforces_password_policy(client, db) -> None:  # type: ignore[no-untyped-def]
    r = client.post(
        "/api/setup",
        json={
            "workspace_name": "W",
            "admin_display_name": "A",
            "admin_email": "a@example.test",
            "admin_password": "short",
        },
    )
    assert r.status_code == 422
    assert db.scalar(text("select count(*) from workspace")) == 0


def test_setup_requires_client_header(client) -> None:  # type: ignore[no-untyped-def]
    r = client.post("/api/setup", headers={"x-sqp-client": "other"}, json={})
    assert r.status_code == 400


def test_workspace_settings_default_and_events(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.get("/api/settings")
    assert r.status_code == 200
    s = r.json()["settings"]
    assert s["recurrence_min_occurrences"] == 3 and s["retention"]["debug_ai_logs_enabled"] is False
    r = admin_client.patch("/api/settings", json={"settings": {"retention": {"historical_files_months": 12}}})
    assert r.status_code == 200 and r.json()["settings"]["retention"]["historical_files_months"] == 12
    assert r.json()["settings"]["retention"]["sme_communications_months"] == 24
    assert events_of_type(db, "settings.changed")[0].payload == {
        "paths": ["retention.historical_files_months"]
    }
    assert admin_client.patch("/api/settings", json={"settings": {"bogus": 1}}).status_code == 422
    assert (
        admin_client.patch("/api/settings", json={"settings": {"maintained_freshness_days": 0}}).status_code
        == 422
    )
    assert (
        db.scalar(select(func.count()).select_from(text("events")).where(text("type='settings.changed'")))
        == 1
    )
