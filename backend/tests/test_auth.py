"""Local authentication controls (D3): Argon2id storage, rate limiting, revocation, CSRF."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update

from sqp.core.events import events_of_type
from sqp.models import LocalCredential, UserSession
from tests.conftest import ADMIN_PASSWORD, Client, create_login_person, login, login_ready, new_client

EMAIL = "admin@example.test"


def test_passwords_stored_only_as_argon2id(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    create_login_person(admin_client, "sme@example.test", ["sme"], password="distinct secret phrase 5")
    hashes = db.scalars(select(LocalCredential.password_hash)).all()
    assert len(hashes) == 2 and all(h.startswith("$argon2id$") for h in hashes)
    dump = " ".join(
        str(v)
        for t in [
            "people",
            "local_credentials",
            "identity_links",
            "events",
            "sessions",
            "idempotency_records",
        ]
        for row in db.execute(text(f"select * from {t}"))
        for v in row
    )
    assert ADMIN_PASSWORD not in dump and "distinct secret phrase 5" not in dump


def test_session_tokens_stored_hashed(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    token = admin_client.cookies.get("sqp_session")
    stored = db.scalars(select(UserSession.token_hash)).all()
    assert token and token not in stored and len(stored) == 1


def test_login_success_and_generic_failure(app, admin_client, db) -> None:  # type: ignore[no-untyped-def]
    c = new_client(app)
    assert login(c, EMAIL, ADMIN_PASSWORD).status_code == 200
    bad_pw = login(new_client(app), EMAIL, "wrong password value")
    unknown = login(new_client(app), "nobody@example.test", "wrong password value")
    assert bad_pw.status_code == unknown.status_code == 401
    assert bad_pw.json() == unknown.json()
    reasons = sorted(e.payload["reason"] for e in events_of_type(db, "auth.login_failed"))
    assert reasons == ["bad_password", "unknown_account"]
    assert all("email" not in e.payload for e in events_of_type(db, "auth.login_failed"))


def test_account_lockout_after_repeated_failures(app, admin_client, settings) -> None:  # type: ignore[no-untyped-def]
    c = new_client(app)
    for _ in range(settings.login_max_failures_per_account):
        assert login(c, EMAIL, "wrong password value").status_code == 401
    # Correct password is refused while locked or rate limited.
    assert login(c, EMAIL, ADMIN_PASSWORD).status_code == 401


def test_per_source_rate_limit(app, admin_client, settings) -> None:  # type: ignore[no-untyped-def]
    c = new_client(app)
    for i in range(settings.login_max_failures_per_source):
        login(c, f"probe{i}@example.test", "wrong password value")
    assert login(c, EMAIL, ADMIN_PASSWORD).status_code == 401


def test_lockout_expires(app, admin_client, db, settings) -> None:  # type: ignore[no-untyped-def]
    c = new_client(app)
    for _ in range(settings.login_max_failures_per_account):
        login(c, EMAIL, "wrong password value")
    past = datetime.now(UTC) - timedelta(minutes=settings.login_failure_window_minutes + 1)
    db.execute(update(LocalCredential).values(locked_until=past))
    db.execute(text("update login_attempts set attempted_at = :t"), {"t": past})
    db.commit()
    assert login(c, EMAIL, ADMIN_PASSWORD).status_code == 200


def test_logout_revokes_session(admin_client: Client) -> None:
    token = admin_client.cookies.get("sqp_session")
    assert admin_client.post("/api/auth/logout").status_code == 204
    replay = Client(admin_client.app)
    replay.cookies.set("sqp_session", token)
    assert replay.get("/api/people").status_code == 401
    assert replay.get("/api/auth/session").json()["authenticated"] is False


def test_idle_and_absolute_expiry(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    old = datetime.now(UTC) - timedelta(days=30)
    db.execute(update(UserSession).values(last_seen_at=old))
    db.commit()
    assert admin_client.get("/api/people").status_code == 401


def test_deactivation_revokes_sessions(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    pid = create_login_person(
        admin_client, "approver@example.test", ["approver"], password="approving words 22"
    )
    c = new_client(app)
    login_ready(c, "approver@example.test", "approving words 22")
    assert c.get("/api/people").status_code == 200
    assert admin_client.patch(f"/api/people/{pid}", json={"status": "deactivated"}).status_code == 200
    assert c.get("/api/people").status_code == 401
    assert login(new_client(app), "approver@example.test", "approving words 22 changed").status_code == 401


def test_password_change_revokes_other_sessions(app, admin_client) -> None:  # type: ignore[no-untyped-def]
    other = new_client(app)
    assert login(other, EMAIL, ADMIN_PASSWORD).status_code == 200
    r = admin_client.post(
        "/api/auth/password",
        json={"current_password": ADMIN_PASSWORD, "new_password": "a brand new passphrase"},
    )
    assert r.status_code == 204
    assert admin_client.get("/api/people").status_code == 200
    assert other.get("/api/people").status_code == 401


def test_password_change_requires_current_password(admin_client) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.post(
        "/api/auth/password",
        json={"current_password": "not it at all", "new_password": "a brand new passphrase"},
    )
    assert r.status_code == 403


def test_csrf_required_for_authenticated_mutations(admin_client) -> None:  # type: ignore[no-untyped-def]
    body = {"kind": "product", "name": "P"}
    assert admin_client.post("/api/scopes", json=body, headers={"x-csrf-token": ""}).status_code == 403
    assert admin_client.post("/api/scopes", json=body, headers={"x-csrf-token": "forged"}).status_code == 403
    r = admin_client.post("/api/scopes", json=body, headers={"x-csrf-token": "forged"})
    assert r.json()["error"]["code"] == "csrf_failed"
    assert admin_client.post("/api/scopes", json=body).status_code == 201


def test_cross_origin_mutation_rejected(admin_client) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.post(
        "/api/scopes", json={"kind": "team", "name": "T"}, headers={"origin": "https://evil.example"}
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "origin_rejected"
    r = admin_client.post(
        "/api/auth/login",
        json={"email": EMAIL, "password": ADMIN_PASSWORD},
        headers={"origin": "https://evil.example"},
    )
    assert r.status_code == 403


def test_login_requires_client_header(client) -> None:  # type: ignore[no-untyped-def]
    r = client.post("/api/auth/login", json={"email": EMAIL, "password": "x"}, headers={"x-sqp-client": ""})
    assert r.status_code == 400


def test_cookie_flags(app, admin_client, database_url) -> None:  # type: ignore[no-untyped-def]
    from sqp.app import create_app
    from tests.conftest import make_settings

    secure_app = create_app(make_settings(database_url, cookie_secure=True))
    with Client(secure_app, base_url="https://testserver") as c:
        r = login(c, EMAIL, ADMIN_PASSWORD)
        cookies = r.headers.get_list("set-cookie")
    session = next(h for h in cookies if h.startswith("sqp_session="))
    csrf = next(h for h in cookies if h.startswith("sqp_csrf="))
    assert "HttpOnly" in session and "Secure" in session and "SameSite=lax" in session
    assert "HttpOnly" not in csrf and "Secure" in csrf


def test_readiness_notice_for_admins_in_production(admin_client) -> None:  # type: ignore[no-untyped-def]
    s = admin_client.get("/api/auth/session").json()
    assert s["readiness_notice"] and "Not approved for real organizational data" in s["readiness_notice"]


def test_security_headers(client) -> None:  # type: ignore[no-untyped-def]
    r = client.get("/api/health")
    assert r.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
