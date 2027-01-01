"""Regression tests for the independent M1 review findings (docs/evidence/M1-review.md)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from starlette.routing import Route

from sqp.api.deps import verify_route_actions
from sqp.app import create_app
from sqp.cli import main as cli_main
from sqp.models import Event, IdempotencyRecord, LocalCredential, LoginAttempt, Person, UserSession

from .conftest import (
    ADMIN_PASSWORD,
    create_login_person,
    login,
    login_ready,
    make_settings,
    new_client,
)

EMAIL = "admin@example.test"


# F1 -------------------------------------------------------------------------------------------------
def test_temporary_password_cannot_be_kept(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    create_login_person(admin_client, "kp1@example.test", ["viewer"], password="temporary words 77")
    c = new_client(app)
    assert login(c, "kp1@example.test", "temporary words 77").status_code == 200
    r = c.post(
        "/api/auth/password",
        json={"current_password": "temporary words 77", "new_password": "temporary words 77"},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "password_reused"
    assert c.get("/api/scopes").status_code == 403  # still forced to change


# F2 -------------------------------------------------------------------------------------------------
def test_parallel_guessing_cannot_exceed_account_limit(app, admin_client, db, settings) -> None:  # type: ignore[no-untyped-def]
    attempts = 30

    def guess(i: int) -> int:
        c = new_client(app)
        return int(login(c, EMAIL, f"wrong guess number {i}").status_code)

    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(guess, range(attempts)))
    assert Counter(codes) == {401: attempts}
    # Only the first N attempts were checked against the password; the ledger proves it.
    checked = db.scalar(
        select(func.count())
        .select_from(Event)
        .where(Event.type == "auth.login_failed", Event.payload["reason"].astext == "bad_password")
    )
    assert checked == settings.login_max_failures_per_account


# F5 -------------------------------------------------------------------------------------------------
def test_two_admins_cannot_demote_each_other_concurrently(app, admin_client, db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import sqp.api.routes.people as people_routes

    me = admin_client.get("/api/auth/session").json()["person"]["id"]
    other_id = create_login_person(
        admin_client, "admin2@example.test", ["admin"], password="second admin pass 9"
    )
    other = new_client(app)
    login_ready(other, "admin2@example.test", "second admin pass 9")

    # Force the race the reviewer found: both transactions reach the last-admin count together. With the
    # serialization in place the second cannot get there until the first commits, so the barrier times out.
    meet = threading.Barrier(2)
    original = people_routes._active_admins

    def rendezvous(session):  # type: ignore[no-untyped-def]
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait(timeout=2)
        return original(session)

    monkeypatch.setattr(people_routes, "_active_admins", rendezvous)

    def demote(client, target):  # type: ignore[no-untyped-def]
        return client.patch(f"/api/people/{target}", json={"roles": ["viewer"]}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(demote, admin_client, other_id)
        b = pool.submit(demote, other, me)
        results = sorted([a.result(), b.result()])
    db.expire_all()
    admins = db.scalar(
        select(func.count())
        .select_from(Person)
        .where(Person.roles.contains(["admin"]), Person.status == "active")
    )
    assert admins == 1
    assert results[0] == 200 and results[1] in (401, 403, 409)


# F6 -------------------------------------------------------------------------------------------------
def test_absolute_expiry_alone_ends_session(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    db.execute(
        update(UserSession).values(
            last_seen_at=datetime.now(UTC), expires_at=datetime.now(UTC) - timedelta(seconds=1)
        )
    )
    db.commit()
    assert admin_client.get("/api/people").status_code == 401


# F7 -------------------------------------------------------------------------------------------------
def test_password_change_rotates_current_session(admin_client) -> None:  # type: ignore[no-untyped-def]
    old_cookie = admin_client.cookies.get("sqp_session")
    old_csrf = admin_client.cookies.get("sqp_csrf")
    r = admin_client.post(
        "/api/auth/password",
        json={"current_password": ADMIN_PASSWORD, "new_password": "rotated passphrase here"},
    )
    assert r.status_code == 204
    assert admin_client.cookies.get("sqp_session") != old_cookie
    assert admin_client.cookies.get("sqp_csrf") != old_csrf
    assert admin_client.get("/api/people").status_code == 200
    replay = new_client(admin_client.app)
    replay.cookies.set("sqp_session", old_cookie)
    assert replay.get("/api/people").status_code == 401


def test_role_increase_requires_new_sign_in(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    pid = create_login_person(admin_client, "kp2@example.test", ["viewer"], password="growing role pass 1")
    c = new_client(app)
    login_ready(c, "kp2@example.test", "growing role pass 1")
    assert c.get("/api/scopes").status_code == 200
    assert admin_client.patch(f"/api/people/{pid}", json={"roles": ["viewer", "approver"]}).status_code == 200
    assert c.get("/api/scopes").status_code == 401


# F8 -------------------------------------------------------------------------------------------------
def test_failures_outside_window_do_not_lock(app, admin_client, db, settings) -> None:  # type: ignore[no-untyped-def]
    c = new_client(app)
    for _ in range(settings.login_max_failures_per_account - 1):
        login(c, EMAIL, "wrong password value")
    old = datetime.now(UTC) - timedelta(days=7)
    db.execute(update(LoginAttempt).values(attempted_at=old))
    db.commit()
    login(c, EMAIL, "wrong password value")  # one more, a week later
    db.expire_all()
    assert db.scalar(select(LocalCredential.locked_until)) is None
    assert login(c, EMAIL, ADMIN_PASSWORD).status_code == 200


def test_lockout_is_distinct_from_rate_limit(app, admin_client, db, settings) -> None:  # type: ignore[no-untyped-def]
    c = new_client(app)
    for _ in range(settings.login_max_failures_per_account):
        login(c, EMAIL, "wrong password value")
    db.expire_all()
    assert db.scalar(select(LocalCredential.locked_until)) is not None
    db.execute(text("delete from login_attempts"))  # rate limit gone, lockout remains
    db.commit()
    assert login(c, EMAIL, ADMIN_PASSWORD).status_code == 401
    reasons = db.scalars(
        select(Event.payload["reason"].astext).where(Event.type == "auth.login_failed")
    ).all()
    assert reasons[-1] == "locked"


def test_admin_reset_clears_failure_ledger(app, admin_client, settings) -> None:  # type: ignore[no-untyped-def]
    pid = create_login_person(admin_client, "forgot@example.test", ["viewer"], password="original words 11")
    c = new_client(app)
    for _ in range(settings.login_max_failures_per_account - 1):
        login(c, "forgot@example.test", "wrong password value")
    r = admin_client.patch(f"/api/people/{pid}", json={"reset_password": "fresh temporary 22"})
    assert r.status_code == 200
    # A full allowance is available again: the old failures no longer count.
    for _ in range(settings.login_max_failures_per_account - 1):
        login(c, "forgot@example.test", "wrong password value")
    assert login(c, "forgot@example.test", "fresh temporary 22").status_code == 200


# F10 ------------------------------------------------------------------------------------------------
def test_plain_starlette_route_under_api_fails_startup(app) -> None:  # type: ignore[no-untyped-def]
    app.router.routes.insert(0, Route("/api/raw", lambda request: None))
    with pytest.raises(RuntimeError, match="unsupported route type"):
        verify_route_actions(app)


def test_openapi_schema_not_served(client) -> None:  # type: ignore[no-untyped-def]
    assert client.get("/api/openapi.json").status_code == 404


# F12 ------------------------------------------------------------------------------------------------
def test_sign_in_revokes_previous_cookie_session(admin_client) -> None:  # type: ignore[no-untyped-def]
    old = admin_client.cookies.get("sqp_session")
    assert login(admin_client, EMAIL, ADMIN_PASSWORD).status_code == 200
    replay = new_client(admin_client.app)
    replay.cookies.set("sqp_session", old)
    assert replay.get("/api/people").status_code == 401


# F13 ------------------------------------------------------------------------------------------------
def test_idempotency_fingerprint_is_keyed(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    body = {
        "display_name": "Keyed",
        "email": "keyed@example.test",
        "roles": ["viewer"],
        "login_enabled": True,
        "initial_password": "temporary words 33",
    }
    r = admin_client.post("/api/people", json=body, headers={"Idempotency-Key": "k-1"})
    assert r.status_code == 201
    stored = db.scalar(select(IdempotencyRecord.request_fingerprint))
    plain = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    assert stored and stored != plain


# F4 -------------------------------------------------------------------------------------------------
def test_wildcard_forwarded_allow_ips_refused(database_url) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(RuntimeError, match="FORWARDED_ALLOW_IPS"):
        create_app(make_settings(database_url, forwarded_allow_ips="*"))


# F9 -------------------------------------------------------------------------------------------------
def test_reset_admin_recovers_sign_in(app, admin_client, db, monkeypatch, capsys, database_url) -> None:  # type: ignore[no-untyped-def]
    create_login_person(admin_client, "kp4@example.test", ["viewer"], password="plain viewer pass 5")
    db.execute(update(Person).values(login_enabled=False))
    db.commit()
    for k, v in {
        "SQP_ENVIRONMENT": "production",
        "SQP_DATABASE_URL": database_url,
        "SQP_SECRET_KEY": "s" * 40,
        "SQP_ENCRYPTION_KEY": "e" * 40,
    }.items():
        monkeypatch.setenv(k, v)
    from sqp.config import get_settings

    get_settings.cache_clear()
    try:
        assert cli_main(["reset-admin", "--email", EMAIL]) == 0
    finally:
        get_settings.cache_clear()
    temporary = capsys.readouterr().out.strip().rsplit(" ", 1)[-1]
    c = new_client(app)
    assert login(c, EMAIL, temporary).status_code == 200
    assert c.get("/api/people").json()["error"]["code"] == "password_change_required"
    get_settings.cache_clear()
    try:
        assert cli_main(["reset-admin", "--email", "nobody@example.test"]) == 2
        # A non-admin is refused while an active administrator exists, even with --grant-admin.
        assert cli_main(["reset-admin", "--email", "kp4@example.test", "--grant-admin"]) == 2
    finally:
        get_settings.cache_clear()


# F18: temporary-password enforcement over every non-self-service route --------------------------------
def test_temporary_password_blocks_every_protected_route(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    from sqp.api.deps import route_declarations

    create_login_person(admin_client, "temp2@example.test", ["admin"], password="brief while secret 43")
    c = new_client(app)
    assert login(c, "temp2@example.test", "brief while secret 43").status_code == 200
    self_service = {
        ("GET", "/api/auth/session"),
        ("POST", "/api/auth/password"),
        ("POST", "/api/auth/logout"),
    }
    checked = 0
    for method, path, _action, reason in route_declarations(app):
        if reason is not None or (method, path) in self_service or "{rest" in path:
            continue
        url = re.sub(r"\{[^}]+\}", "00000000-0000-0000-0000-000000000000", path)
        r = c.request(method, url, json={})
        assert r.status_code == 403 and r.json()["error"]["code"] == "password_change_required", (
            method,
            path,
        )
        checked += 1
    assert checked >= 10


def test_deactivation_marks_sessions_revoked(app, admin_client, db) -> None:  # type: ignore[no-untyped-def]
    pid = create_login_person(admin_client, "kp3@example.test", ["viewer"], password="soon gone words 1")
    c = new_client(app)
    login_ready(c, "kp3@example.test", "soon gone words 1")
    assert admin_client.patch(f"/api/people/{pid}", json={"status": "deactivated"}).status_code == 200
    db.expire_all()
    open_sessions = db.scalar(
        select(func.count())
        .select_from(UserSession)
        .where(UserSession.person_id == pid, UserSession.revoked_at.is_(None))
    )
    assert open_sessions == 0


def test_worker_health_reflects_heartbeat(db, monkeypatch, database_url) -> None:  # type: ignore[no-untyped-def]
    for k, v in {
        "SQP_ENVIRONMENT": "production",
        "SQP_DATABASE_URL": database_url,
        "SQP_SECRET_KEY": "s" * 40,
        "SQP_ENCRYPTION_KEY": "e" * 40,
    }.items():
        monkeypatch.setenv(k, v)
    from sqp.config import get_settings

    get_settings.cache_clear()
    try:
        db.execute(text("delete from procrastinate_workers"))
        db.commit()
        assert cli_main(["worker-health"]) == 1
        db.execute(text("insert into procrastinate_workers default values"))
        db.commit()
        assert cli_main(["worker-health"]) == 0
        db.execute(text("update procrastinate_workers set last_heartbeat = now() - interval '5 minutes'"))
        db.commit()
        assert cli_main(["worker-health"]) == 1
    finally:
        db.execute(text("delete from procrastinate_workers"))
        db.commit()
        get_settings.cache_clear()


# Deployment: `sqp migrate` must work on a database that is behind the code -----------------------------
def test_migrate_upgrades_a_database_whose_workspace_table_is_older_than_the_model(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The environment check runs before migrations. It once loaded the whole workspace row, so a
    migration that added a workspace column could never be applied to an existing deployment."""
    import psycopg
    from alembic import command
    from alembic.config import Config

    from sqp.config import get_settings
    from tests.conftest import ADMIN_DSN, TEST_DB

    name = f"{TEST_DB}_behind"
    dsn = ADMIN_DSN.rsplit("/", 1)[0] + f"/{name}"
    url = dsn.replace("postgresql://", "postgresql+psycopg://", 1)
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'drop database if exists "{name}" with (force)')
        conn.execute(f'create database "{name}"')
    try:
        cfg = Config()
        cfg.set_main_option("script_location", "sqp:migrations")
        cfg.attributes["database_url"] = url
        cfg.attributes["configure_logger"] = False
        command.upgrade(cfg, "0009")  # the revision before `workspace.branding`
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(
                "insert into workspace (id, name, environment, settings, created_at)"
                " values (1, 'W', 'demo', '{}', now())"
            )
        for k, v in {
            "SQP_ENVIRONMENT": "demo",
            "SQP_DATABASE_URL": url,
            "SQP_SECRET_KEY": "s" * 40,
            "SQP_ENCRYPTION_KEY": "e" * 40,
        }.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()
        assert cli_main(["migrate"]) == 0
        with psycopg.connect(dsn, autocommit=True) as conn:
            assert conn.execute("select branding from workspace").fetchone() == ({},)
            head = conn.execute("select version_num from alembic_version").fetchone()
        assert head is not None and head[0] >= "0010"
        # The guard itself still refuses the other environment.
        monkeypatch.setenv("SQP_ENVIRONMENT", "production")
        get_settings.cache_clear()
        assert cli_main(["migrate"]) == 2
    finally:
        get_settings.cache_clear()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
            conn.execute(f'drop database if exists "{name}" with (force)')
