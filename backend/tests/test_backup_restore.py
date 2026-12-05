"""Runs the real ops/backup.sh and ops/restore.sh (review F3: restore must not revive access).

Needs pg_dump, pg_restore and psql on PATH. Skipped when they are missing unless
SQP_REQUIRE_OPS_TESTS=1 (set in CI), in which case their absence fails the run.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import func, select

from sqp.app import create_app
from sqp.cli import migrate
from sqp.db import make_engine, make_sessionmaker
from sqp.models import Event, Person, UserSession

from .conftest import ADMIN_DSN, create_login_person, login, login_ready, make_settings, new_client

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ("pg_dump", "pg_restore", "psql")

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in TOOLS) and os.environ.get("SQP_REQUIRE_OPS_TESTS") != "1",
    reason="PostgreSQL client tools not installed",
)


def _libpq(db: str) -> str:
    return ADMIN_DSN.rsplit("/", 1)[0] + f"/{db}"


def _sqla(db: str) -> str:
    return _libpq(db).replace("postgresql://", "postgresql+psycopg://", 1)


def _recreate(db: str) -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'drop database if exists "{db}" with (force)')
        conn.execute(f'create database "{db}"')


def test_backup_restore_suspends_access_changed_after_backup(tmp_path: Path) -> None:
    src, dst = "sqp_ops_src", "sqp_ops_dst"
    _recreate(src)
    migrate(_sqla(src))
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    (blobs / "ab").mkdir()
    (blobs / "ab" / "abcdef").write_bytes(b"original upload bytes")

    app = create_app(make_settings(_sqla(src)))
    admin = new_client(app)
    r = admin.post(
        "/api/setup",
        json={
            "workspace_name": "Ops",
            "admin_display_name": "Admin",
            "admin_email": "ops-admin@example.test",
            "admin_password": "correct horse battery staple",
        },
    )
    assert r.status_code == 201
    pid = create_login_person(admin, "kv1@example.test", ["viewer"], password="viewer words here 1")
    viewer = new_client(app)
    login_ready(viewer, "kv1@example.test", "viewer words here 1", "viewer final words 2")

    env = {**os.environ, "PG_DSN": _libpq(src), "SQP_BLOB_PATH": str(blobs)}
    out = subprocess.run(
        [str(ROOT / "ops/backup.sh"), str(tmp_path / "backups")],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    backup_dir = Path(out.stdout.strip().splitlines()[-1])
    assert oct(backup_dir.stat().st_mode & 0o777) == "0o700"  # review F15

    # After the backup: the viewer is deactivated (e.g. they left the company).
    assert admin.patch(f"/api/people/{pid}", json={"status": "deactivated"}).status_code == 200
    app.state.engine.dispose()

    _recreate(dst)
    restored_blobs = tmp_path / "restored-blobs"
    env = {**os.environ, "PG_DSN": _libpq(dst), "SQP_BLOB_PATH": str(restored_blobs)}
    res = subprocess.run(
        [str(ROOT / "ops/restore.sh"), str(backup_dir)], env=env, capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    assert "suspended sign-in for 2 person(s)" in res.stdout
    assert (restored_blobs / "ab" / "abcdef").read_bytes() == b"original upload bytes"

    restored = create_app(make_settings(_sqla(dst)))
    try:
        # The backup still has the viewer active, but nobody can sign in until an admin reviews access.
        assert login(new_client(restored), "kv1@example.test", "viewer final words 2").status_code == 401
        assert (
            login(new_client(restored), "ops-admin@example.test", "correct horse battery staple").status_code
            == 401
        )
        factory = make_sessionmaker(make_engine(_sqla(dst)))
        with factory() as db:
            assert (
                db.scalar(
                    select(func.count()).select_from(UserSession).where(UserSession.revoked_at.is_(None))
                )
                == 0
            )
            assert db.scalar(select(func.count()).select_from(Person).where(Person.login_enabled)) == 0
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(Event)
                    .where(Event.type == "person.login_suspended_by_restore")
                )
                == 2
            )

        # Restoring into a non-empty database is refused.
        again = subprocess.run(
            [str(ROOT / "ops/restore.sh"), str(backup_dir)], env=env, capture_output=True, text=True
        )
        assert again.returncode == 2
    finally:
        restored.state.engine.dispose()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
            conn.execute(f'drop database if exists "{src}" with (force)')
            conn.execute(f'drop database if exists "{dst}" with (force)')
