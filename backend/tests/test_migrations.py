"""Moving an existing workspace to this version, and going back to an earlier one."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import OperationalError

from sqp import cli
from tests.conftest import ADMIN_DSN, TEST_DB

BEFORE = "0011"  # the release before the answer library
HEAD = "0016"


@pytest.fixture
def dsn() -> Iterator[str]:
    name = f"{TEST_DB}_moves"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'drop database if exists "{name}" with (force)')
        conn.execute(f'create database "{name}"')
    yield ADMIN_DSN.rsplit("/", 1)[0] + f"/{name}"
    with psycopg.connect(ADMIN_DSN, autocommit=True) as conn:
        conn.execute(f'drop database if exists "{name}" with (force)')


def url(dsn: str) -> str:
    return dsn.replace("postgresql://", "postgresql+psycopg://", 1)


def config(dsn: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", "sqp:migrations")
    cfg.attributes["database_url"] = url(dsn)
    cfg.attributes["configure_logger"] = False
    return cfg


def rows(dsn: str, sql: str) -> list[tuple[Any, ...]]:
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql).fetchall()


WHO = "00000000-0000-0000-0000-00000000000a"
RUN = "00000000-0000-0000-0000-0000000000f1"
# What an earlier version left: suggestions in every state, and a policy.
SEED = f"""
set session_replication_role = replica;
insert into people (id, display_name, status, login_enabled, roles, restricted_access, curation_access,
                    processing_access, created_at, updated_at)
  values ('{WHO}', 'Reviewer (synthetic)', 'active', true, '{{compliance}}', true, true, true, now(), now());
insert into normalization_runs (id, display_id, status, mode, engine_version, config, input_count, stats,
                                created_at)
  values ('{RUN}', 'N-1', 'completed', 'deterministic', 'deterministic-1', '{{}}', 9, '{{}}', now());
insert into proposals (id, display_id, run_id, key, kind, route, proposed_statement, edited_statement,
                       notes, priority, flags, cleared_flags, status, decision_reason, derived_from,
                       decided_by, decided_at, revision, created_at)
  select gen_random_uuid(), 'C-' || n, '{RUN}', 'k' || n, 'new_item', x.route, 'Statement ' || n,
         case when x.status = 'edited_accepted' then 'Edited ' || n end, '[]', '{{"questionnaires": 2}}',
         x.flags, '{{}}', x.status, case when x.status <> 'open' then 'Reason ' || n end, '[]',
         case when x.status not in ('open', 'superseded') then '{WHO}'::uuid end,
         case when x.status not in ('open', 'superseded') then now() end, n, now()
  from (values (1, 'open', 'recurrence', '{{}}'::varchar[]),
               (2, 'open', 'attention', '{{}}'),
               (3, 'open', 'recurrence', '{{sensitive}}'), (4, 'deferred', 'recurrence', '{{}}'),
               (5, 'accepted', 'recurrence', '{{}}'), (6, 'edited_accepted', 'recurrence', '{{}}'),
               (7, 'rejected', 'recurrence', '{{}}'), (8, 'history_only', 'explicit', '{{}}'),
               (9, 'superseded', 'recurrence', '{{}}'), (10, 'merged', 'recurrence', '{{}}')
       ) x (n, status, route, flags);
insert into processing_policies (version, status, mode, sensitivity, identifiers, dual_approval, destinations,
                                 change, changes, created_by, created_at)
  values (1, 'active', 'authorized_sources', 'withhold_flagged', 'pseudonymize', false, '[]', 'initial', '[]',
          '{WHO}', now());
"""


def columns(dsn: str, table: str) -> set[str]:
    found = rows(dsn, f"select column_name from information_schema.columns where table_name = '{table}'")
    return {r[0] for r in found}


def test_a_database_newer_than_the_application_is_left_alone(dsn: str, capsys: Any) -> None:
    assert cli.migrate(url(dsn)) is True
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("update alembic_version set version_num = '9999'")
    assert cli.migrate(url(dsn)) is False
    assert rows(dsn, "select version_num from alembic_version") == [("9999",)]
    assert "newer than this version" in capsys.readouterr().err


def test_a_worker_waits_for_the_migration_and_not_for_an_older_release(dsn: str, monkeypatch: Any) -> None:
    command.upgrade(config(dsn), BEFORE)
    monkeypatch.setattr(cli, "WAIT_FOR_MIGRATION_SECONDS", 0.0)
    assert cli.schema_state(url(dsn)) == (BEFORE, "behind")
    assert cli.wait_for_migration(url(dsn)) is False
    monkeypatch.setattr(cli, "check_env", lambda: 0)
    monkeypatch.setattr(cli, "get_settings", lambda: SimpleNamespace(database_url=url(dsn)))
    monkeypatch.setattr(cli, "worker", lambda: 7)
    assert cli.main(["worker"]) == 2
    assert cli.migrate(url(dsn)) is True
    assert cli.main(["worker"]) == 7
    assert cli.schema_state(url(dsn)) == (HEAD, "current") and cli.wait_for_migration(url(dsn)) is True
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("update alembic_version set version_num = '9999'")
    assert cli.wait_for_migration(url(dsn)) is True


def test_a_migration_waits_briefly_for_a_table_in_use_and_tries_again(dsn: str, monkeypatch: Any) -> None:
    command.upgrade(config(dsn), BEFORE)
    monkeypatch.setattr(cli, "MIGRATION_PAUSE_SECONDS", 0.1)
    holding, go = threading.Event(), threading.Event()

    def hold() -> None:
        with psycopg.connect(dsn) as conn:
            conn.execute("lock table proposals in access share mode")
            holding.set()
            go.wait(30)

    reader = threading.Thread(target=hold)
    reader.start()
    try:
        assert holding.wait(10)
        tries: list[float] = []
        upgrade = command.upgrade

        def counted(cfg: Config, to: str) -> None:
            tries.append(time.monotonic())
            if len(tries) == 2:  # nothing of the first try is left behind
                assert rows(dsn, "select version_num from alembic_version") == [(BEFORE,)]
                go.set()
                reader.join(10)
            upgrade(cfg, to)

        monkeypatch.setattr(command, "upgrade", counted)
        assert cli.migrate(url(dsn)) is True
        assert len(tries) == 2 and 4 < tries[1] - tries[0] < 15
    finally:
        go.set()
        reader.join(10)
    assert rows(dsn, "select version_num from alembic_version") == [(HEAD,)]


def test_a_migration_that_never_gets_its_table_fails_and_changes_nothing(dsn: str, monkeypatch: Any) -> None:
    command.upgrade(config(dsn), BEFORE)
    monkeypatch.setattr(cli, "MIGRATION_PAUSE_SECONDS", 0.0)
    monkeypatch.setattr(cli, "MIGRATION_ATTEMPTS", 1)
    with psycopg.connect(dsn) as conn:
        conn.execute("lock table proposals in access share mode")
        with pytest.raises(OperationalError):
            cli.migrate(url(dsn))
    assert rows(dsn, "select version_num from alembic_version") == [(BEFORE,)]
    assert "topic_id" not in columns(dsn, "proposals")


def snapshot(dsn: str, only: dict[str, set[str]] | None = None) -> dict[str, list[str]]:
    """Every row of every table, limited to the columns in `only`."""
    with psycopg.connect(dsn) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "select tablename from pg_tables"
                " where schemaname = 'public' and tablename <> 'alembic_version'"
            )
        ]
        out = {}
        for t in only or tables:
            names = sorted(only[t]) if only else []
            what = f"jsonb_build_object({', '.join(f"'{c}', {c}" for c in names)})" if only else "to_jsonb(x)"
            out[t] = sorted(str(r[0]) for r in conn.execute(f'select ({what})::text from "{t}" x'))  # type: ignore[arg-type]
    return out


def test_everything_recorded_before_is_there_afterwards_and_after_going_back(dsn: str) -> None:
    command.upgrade(config(dsn), BEFORE)
    with psycopg.connect(dsn) as conn:
        conn.execute(SEED)
    tables = [t for t in snapshot(dsn) if not t.startswith("procrastinate")]
    known = {t: columns(dsn, t) for t in tables}
    before = snapshot(dsn, known)
    assert len(before["proposals"]) == 10 and len(before["processing_policies"]) == 1

    assert cli.migrate(url(dsn)) is True
    assert snapshot(dsn, known) == before

    # Each suggestion that is not itself replaced belongs to one decision, in the state it was in.
    made = rows(
        dsn,
        "select p.display_id, t.status, t.category, t.decided_by is not null and t.decided_at = p.decided_at"
        " from proposals p join library_topics t on t.id = p.topic_id order by p.revision",
    )
    assert made == [
        ("C-1", "open", "ready", False),
        ("C-2", "open", "conflict", False),
        ("C-3", "open", "kept_out", False),
        ("C-4", "deferred", "ready", True),
        ("C-5", "settled", "ready", True),
        ("C-6", "settled", "ready", True),
        ("C-7", "settled", "ready", True),
        ("C-8", "settled", "ready", True),
    ]
    # Nothing becomes usable by AI that was not, and nothing is authorized ahead.
    assert rows(dsn, "select standing, knowledge_excluded from processing_policies") == [({}, ["internal"])]

    command.downgrade(config(dsn), BEFORE)
    assert snapshot(dsn, known) == before
    assert columns(dsn, "proposals") == known["proposals"]
