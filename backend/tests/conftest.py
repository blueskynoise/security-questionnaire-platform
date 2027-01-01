"""Test harness: a dedicated PostgreSQL database migrated with the real migrations.

Set SQP_TEST_ADMIN_DSN to point at a server where the tests may create the `sqp_test` database.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from sqp.app import create_app
from sqp.cli import migrate
from sqp.config import Environment, Settings
from sqp.db import make_engine, make_sessionmaker

ADMIN_DSN = os.environ.get("SQP_TEST_ADMIN_DSN", "postgresql://postgres@localhost:5432/postgres")
TEST_DB = os.environ.get("SQP_TEST_DB", "sqp_test")
TEST_URL = ADMIN_DSN.rsplit("/", 1)[0].replace("postgresql://", "postgresql+psycopg://", 1) + f"/{TEST_DB}"

APP_TABLES = [
    "brand_assets",
    "generation_results",
    "generation_runs",
    "ai_usage",
    "blobs",
    "answer_citations",
    "disclosure_grants",
    "reverification_flags",
    "knowledge_relations",
    "knowledge_sources",
    "knowledge_approvals",
    "knowledge_revisions",
    "knowledge_items",
    "processing_decisions",
    "processing_holds",
    "processing_record_authorizations",
    "processing_source_authorizations",
    "processing_policies",
    "ai_destinations",
    "proposal_sources",
    "proposals",
    "cluster_conflicts",
    "cluster_members",
    "clusters",
    "normalization_runs",
    "questionnaire_relations",
    "reimport_outcomes",
    "exports",
    "value_acknowledgments",
    "answer_approvals",
    "answer_versions",
    "questions",
    "source_records",
    "questionnaires",
    "documents",
    "import_batches",
    "template_mappings",
    "format_templates",
    "events",
    "idempotency_records",
    "identity_links",
    "local_credentials",
    "login_attempts",
    "sessions",
    "scope_entities",
    "people",
    "workspace",
]
ADMIN_PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="session")
def database_url() -> str:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'drop database if exists "{TEST_DB}" with (force)')
        conn.execute(f'create database "{TEST_DB}"')
    migrate(TEST_URL)
    return TEST_URL


@pytest.fixture(autouse=True)
def clean_db(database_url: str) -> Iterator[None]:
    yield
    engine = make_engine(database_url)
    with engine.begin() as conn:
        # Processing authorization history refuses truncation (append-only triggers); test cleanup is the
        # explicit maintenance path, so it disables user triggers for this statement only.
        conn.execute(text("set local session_replication_role = replica"))
        conn.execute(text(f"truncate {', '.join(APP_TABLES)}, procrastinate_jobs cascade"))
    engine.dispose()


BLOB_ROOT = os.environ.get("SQP_TEST_BLOB_PATH", "/tmp/sqp-test-blobs")  # noqa: S108 (test-only path)


SETUP_TOKEN = "test-setup-token-0123456789abcdef"


def make_settings(
    database_url: str, environment: Environment = Environment.PRODUCTION, **kw: Any
) -> Settings:
    kw.setdefault("cookie_secure", False)
    kw.setdefault("blob_path", BLOB_ROOT)
    kw.setdefault("setup_token", SETUP_TOKEN)
    return Settings(
        environment=environment,
        database_url=database_url,
        secret_key="s" * 40,  # type: ignore[arg-type]
        encryption_key="e" * 40,  # type: ignore[arg-type]
        **kw,
    )


@pytest.fixture
def settings(database_url: str) -> Settings:
    return make_settings(database_url)


@pytest.fixture
def db(database_url: str) -> Iterator[Session]:
    engine = make_engine(database_url)
    with make_sessionmaker(engine)() as session:
        yield session
    engine.dispose()


class Client(TestClient):
    """A browser-like client: sends the SPA client header and echoes the CSRF cookie."""

    def request(self, method: str, url: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        headers = dict(kwargs.pop("headers", None) or {})
        if method.upper() not in {"GET", "HEAD", "OPTIONS"}:
            headers.setdefault("x-sqp-client", "web")
            if "/api/setup" in str(url):
                headers.setdefault("x-sqp-setup-token", SETUP_TOKEN)
            csrf = self.cookies.get("sqp_csrf")
            if csrf:
                headers.setdefault("x-csrf-token", csrf)
        return super().request(method, url, headers=headers, **kwargs)


@pytest.fixture
def app(settings: Settings) -> Any:
    application = create_app(settings)
    yield application
    application.state.engine.dispose()


@pytest.fixture
def client(app: Any) -> Iterator[Client]:
    with Client(app) as c:
        yield c


def new_client(app: Any) -> Client:
    return Client(app)


def do_setup(client: Client, email: str = "admin@example.test") -> dict[str, Any]:
    r = client.post(
        "/api/setup",
        json={
            "workspace_name": "Test workspace",
            "admin_display_name": "Admin",
            "admin_email": email,
            "admin_password": ADMIN_PASSWORD,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


@pytest.fixture
def admin_client(client: Client) -> Client:
    do_setup(client)
    return client


def create_login_person(
    admin: Client, email: str, roles: list[str], password: str = "a fine long password 1"
) -> str:
    r = admin.post(
        "/api/people",
        json={
            "display_name": email.split("@")[0],
            "email": email,
            "roles": roles,
            "login_enabled": True,
            "initial_password": password,
        },
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def login(client: Client, email: str, password: str) -> Any:
    return client.post("/api/auth/login", json={"email": email, "password": password})


def login_ready(client: Client, email: str, temporary: str, final: str | None = None) -> str:
    """Sign in with an admin-set temporary password and replace it, as the UI requires."""
    r = login(client, email, temporary)
    assert r.status_code == 200, r.text
    final = final or temporary + " changed"
    r = client.post("/api/auth/password", json={"current_password": temporary, "new_password": final})
    assert r.status_code == 204, r.text
    return final


def grant(
    admin: Client,
    person_id: str | None = None,
    *,
    curation: bool = True,
    restricted: bool = False,
    processing: bool = False,
) -> str:
    """Set a person's explicit grants (default: the signed-in admin). Roles never imply them."""
    if person_id is None:
        person_id = str(admin.get("/api/auth/session").json()["person"]["id"])
    r = admin.patch(
        f"/api/people/{person_id}",
        json={"curation_access": curation, "restricted_access": restricted, "processing_access": processing},
    )
    assert r.status_code == 200, r.text
    return person_id


def create_curator(
    admin: Client,
    email: str,
    roles: list[str],
    password: str = "a fine long password 1",
    *,
    restricted: bool = False,
) -> str:
    """A login person with the curation grant (historical material and candidates)."""
    pid = create_login_person(admin, email, roles, password)
    grant(admin, pid, curation=True, restricted=restricted)
    return pid


@pytest.fixture
def curator_admin(client: Client) -> Client:
    """The setup admin with the curation and restricted-access grants, as an operator would set up a
    knowledge curator. Setup itself grants neither."""
    do_setup(client)
    grant(client, curation=True, restricted=True)
    return client
