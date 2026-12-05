from __future__ import annotations

from sqlalchemy import func, select

from sqp.core.events import events_of_type
from sqp.models import IdempotencyRecord, Person, ScopeEntity


def _admin_id(client) -> str:  # type: ignore[no-untyped-def]
    return str(client.get("/api/auth/session").json()["person"]["id"])


def test_last_admin_cannot_be_removed(admin_client) -> None:  # type: ignore[no-untyped-def]
    me = _admin_id(admin_client)
    for patch in ({"roles": ["compliance"]}, {"status": "deactivated"}, {"login_enabled": False}):
        r = admin_client.patch(f"/api/people/{me}", json=patch)
        assert r.status_code == 409 and r.json()["error"]["code"] == "last_admin", patch


def test_sme_without_login(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.post(
        "/api/people", json={"display_name": "Engineer", "roles": ["sme"], "slack_user_id": "U123"}
    )
    assert r.status_code == 201 and r.json()["login_enabled"] is False
    assert (
        admin_client.post("/api/people", json={"display_name": "Dup", "slack_user_id": "U123"}).status_code
        == 409
    )


def test_login_person_needs_credentials(admin_client) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.post("/api/people", json={"display_name": "X", "login_enabled": True})
    assert r.status_code == 422


def test_role_changes_are_audited(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.post("/api/people", json={"display_name": "Y", "roles": ["viewer"]})
    pid = r.json()["id"]
    admin_client.patch(f"/api/people/{pid}", json={"roles": ["approver"]})
    granted = [e.payload["role"] for e in events_of_type(db, "role.granted") if e.subject_id == pid]
    revoked = [e.payload["role"] for e in events_of_type(db, "role.revoked") if e.subject_id == pid]
    assert granted == ["viewer", "approver"] and revoked == ["viewer"]


def test_idempotency_key_replays_create(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    headers = {"idempotency-key": "create-scope-1"}
    a = admin_client.post("/api/scopes", json={"kind": "product", "name": "Atlas"}, headers=headers)
    b = admin_client.post("/api/scopes", json={"kind": "product", "name": "Atlas"}, headers=headers)
    assert a.status_code == b.status_code == 201 and a.json() == b.json()
    assert db.scalar(select(func.count()).select_from(ScopeEntity)) == 1
    c = admin_client.post("/api/scopes", json={"kind": "product", "name": "Other"}, headers=headers)
    assert c.status_code == 422 and c.json()["error"]["code"] == "idempotency_key_reused"
    assert db.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1


def test_scope_hierarchy_rejects_cycles(admin_client) -> None:  # type: ignore[no-untyped-def]
    a = admin_client.post("/api/scopes", json={"kind": "business_unit", "name": "BU"}).json()
    b = admin_client.post("/api/scopes", json={"kind": "product", "name": "P", "parent_id": a["id"]}).json()
    assert b["parent_id"] == a["id"]
    r = admin_client.patch(f"/api/scopes/{a['id']}", json={"parent_id": b["id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "scope_cycle"
    assert admin_client.post("/api/scopes", json={"kind": "product", "name": "P"}).status_code == 409
    assert admin_client.post("/api/scopes", json={"kind": "galaxy", "name": "G"}).status_code == 422


def test_audit_log_lists_events(admin_client) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.get("/api/audit/events", params={"category": "audit"})
    assert r.status_code == 200
    assert {e["type"] for e in r.json()["items"]} >= {"workspace.created", "person.created"}


def test_jobs_summary(admin_client) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.get("/api/jobs/summary")
    assert r.status_code == 200 and r.json() == {"queues": {}}


def test_person_email_unique_case_insensitive(admin_client, db) -> None:  # type: ignore[no-untyped-def]
    r = admin_client.post("/api/people", json={"display_name": "Z", "email": "ADMIN@example.test"})
    assert r.status_code == 409
    assert db.scalar(select(func.count()).select_from(Person)) == 1


def test_periodic_maintenance_tasks_registered() -> None:
    import sqp.jobs.tasks  # noqa: F401
    from sqp.jobs.app import app

    names = {t.name for t in app.tasks.values()}
    assert {
        "sqp.jobs.tasks.retry_stalled_jobs",
        "sqp.jobs.tasks.prune_finished_jobs",
        "sqp.jobs.tasks.prune_auth_records",
    } <= names
