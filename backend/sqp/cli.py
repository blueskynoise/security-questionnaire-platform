"""Operational commands: `python -m sqp <command>`."""

from __future__ import annotations

import argparse
import asyncio
import sys
import time

from alembic.config import Config
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import OperationalError

from sqp.config import get_settings
from sqp.core.environment import EnvironmentMismatchError, require_demo, verify_environment
from sqp.core.events import record_event
from sqp.db import make_engine, make_sessionmaker
from sqp.models import Person, ScopeEntity

# Deliberately artificial names (08 §2). Seeded only into a demo deployment.
SYNTHCO_SCOPES: list[tuple[str, str, str | None]] = [
    ("business_unit", "SynthCo Platform", None),
    ("product", "Atlas", "SynthCo Platform"),
    ("product", "Beacon", "SynthCo Platform"),
    ("product", "Comet", "SynthCo Platform"),
    ("team", "Orion", None),
    ("team", "Lyra", None),
    ("service", "billing-legacy", None),
]
SYNTHCO_PEOPLE: list[tuple[str, str, list[str]]] = [
    ("Synth SME — Orion (synthetic)", "orion.sme@synthco.example", ["sme"]),
    ("Synth SME — Lyra (synthetic)", "lyra.sme@synthco.example", ["sme"]),
    ("Synth SME — Security (synthetic)", "security.sme@synthco.example", ["sme"]),
]


# Together with the lock timeout, less than the two minutes a deployment gets to become healthy.
MIGRATION_ATTEMPTS, MIGRATION_PAUSE_SECONDS = 8, 5.0
WAIT_FOR_MIGRATION_SECONDS = 600.0


def _alembic(database_url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", "sqp:migrations")
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    return cfg


def schema_state(database_url: str) -> tuple[str | None, str]:
    """The database's revision, and whether it is `behind` this version, `current` or `newer`."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    engine = make_engine(database_url)
    try:
        with engine.connect() as connection:
            now = MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()
    scripts = ScriptDirectory.from_config(_alembic(database_url))
    if now == scripts.get_current_head():
        return now, "current"
    known = {r.revision for r in scripts.walk_revisions()}
    return now, "behind" if now is None or now in known else "newer"


def migrate(database_url: str) -> bool:
    """Bring the database up to this version. False when it is already newer than this version, as after
    going back to an earlier release: that is no reason not to start, and nothing is changed.

    A change to a table waits a few seconds at most for whoever is using it (`env.py`), because everybody
    else would wait behind it. Then it is undone and tried again."""
    from alembic import command

    now, state = schema_state(database_url)
    if state == "newer":
        print(f"The database is at {now}, which is newer than this version. Left as it is.", file=sys.stderr)
        return False
    for attempt in range(1, MIGRATION_ATTEMPTS + 1):
        try:
            command.upgrade(_alembic(database_url), "head")
            print(f"The database is at {schema_state(database_url)[0]}.", file=sys.stderr)
            return True
        except OperationalError as exc:
            # Lock timeout, or the database chose this one to end a deadlock. Nothing was changed.
            if getattr(exc.orig, "sqlstate", None) not in ("55P03", "40P01") or attempt == MIGRATION_ATTEMPTS:
                raise
            print("A table is in use. Trying the migration again shortly.", file=sys.stderr)
            time.sleep(MIGRATION_PAUSE_SECONDS)
    raise AssertionError("unreachable")


def wait_for_migration(database_url: str) -> bool:
    """A worker that starts before the web service has migrated would fail every job it takes."""
    until = time.monotonic() + WAIT_FOR_MIGRATION_SECONDS
    said = False
    while schema_state(database_url)[1] == "behind":
        if time.monotonic() > until:
            print("refused: the database has not been migrated (python -m sqp migrate)", file=sys.stderr)
            return False
        if not said:
            print("Waiting for the database to be migrated.", file=sys.stderr)
            said = True
        time.sleep(min(2.0, WAIT_FOR_MIGRATION_SECONDS))
    return True


def demo_seed() -> int:
    settings = get_settings()
    factory = make_sessionmaker(make_engine(settings.database_url))
    with factory() as db:
        try:
            require_demo(db, settings.environment)
        except EnvironmentMismatchError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        by_name: dict[str, ScopeEntity] = {}
        for kind, name, parent in SYNTHCO_SCOPES:
            existing = db.scalar(
                select(ScopeEntity).where(ScopeEntity.kind == kind, ScopeEntity.name == name)
            )
            if existing is None:
                existing = ScopeEntity(
                    kind=kind,
                    name=name,
                    parent_id=by_name[parent].id if parent else None,
                    attributes={"synthetic": True},
                )
                db.add(existing)
                db.flush()
                record_event(
                    db,
                    type="scope.created",
                    origin="system",
                    subject_type="scope",
                    subject_id=existing.id,
                    idempotency_key=f"scope.created:{existing.id}",
                    actor_type="system",
                    payload={"kind": kind, "synthetic": True},
                )
            by_name[name] = existing
        for display, email, roles in SYNTHCO_PEOPLE:
            if db.scalar(select(Person.id).where(Person.email == email)) is None:
                person = Person(display_name=display, email=email, roles=roles, login_enabled=False)
                db.add(person)
                db.flush()
                record_event(
                    db,
                    type="person.created",
                    origin="system",
                    category="audit",
                    subject_type="person",
                    subject_id=person.id,
                    idempotency_key=f"person.created:{person.id}",
                    actor_type="system",
                    payload={"login_enabled": False, "synthetic": True},
                )
        db.commit()
    print("demo seed complete (synthetic SynthCo scopes and SME people)")
    return 0


def check_env() -> int:
    settings = get_settings()
    engine = make_engine(settings.database_url)
    if not inspect(engine).has_table("workspace"):
        return 0  # not migrated yet: nothing to mix with
    factory = make_sessionmaker(engine)
    with factory() as db:
        try:
            # Before migrations: the schema can be older than the models.
            verify_environment(db, settings.environment)
        except EnvironmentMismatchError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2
    return 0


def reset_admin(email: str, grant_admin: bool) -> int:
    """Break-glass recovery (review F9): give one administrator a temporary password and sign-in.

    Operator-only: it needs shell access to the deployment. `--grant-admin` is allowed only when no
    active administrator who can sign in exists (for example after a restore or a lockout of the last one).
    """
    from sqp.auth.local import PROVIDER, clear_failures, normalize_email
    from sqp.auth.passwords import hash_password
    from sqp.auth.sessions import SessionService
    from sqp.auth.tokens import new_token
    from sqp.ids import uuid7
    from sqp.models import IdentityLink, LocalCredential
    from sqp.models._types import utcnow

    settings = get_settings()
    factory = make_sessionmaker(make_engine(settings.database_url))
    email = normalize_email(email)
    with factory() as db:
        if check_env() != 0:
            return 2
        person = db.scalar(select(Person).where(Person.email == email))
        if person is None:
            print("refused: no person with that email", file=sys.stderr)
            return 2
        active_admins = db.scalar(
            select(func.count())
            .select_from(Person)
            .where(
                Person.status == "active", Person.login_enabled.is_(True), Person.roles.contains(["admin"])
            )
        )
        granted = False
        if "admin" not in person.roles:
            if not grant_admin or active_admins:
                print(
                    "refused: not an administrator (--grant-admin works only when no active administrator "
                    "can sign in)",
                    file=sys.stderr,
                )
                return 2
            person.roles = sorted({*person.roles, "admin"})
            granted = True
        temporary = new_token()[:24]
        cred = db.get(LocalCredential, person.id)
        if cred is None:
            db.add(IdentityLink(person_id=person.id, provider=PROVIDER, subject=email, email_at_link=email))
            db.add(
                LocalCredential(person_id=person.id, password_hash=hash_password(temporary), must_change=True)
            )
        else:
            cred.password_hash = hash_password(temporary)
            cred.password_changed_at = utcnow()
            cred.must_change = True
            cred.locked_until = None
        clear_failures(db, settings, email)
        person.status = "active"
        person.login_enabled = True
        person.updated_at = utcnow()
        SessionService(settings).revoke_all_for(db, person.id)
        record_event(
            db,
            type="person.updated",
            origin="system",
            category="audit",
            subject_type="person",
            subject_id=person.id,
            idempotency_key=f"person.updated:{person.id}:{uuid7()}",
            actor_type="system",
            payload={
                "fields": ["password_reset", "login_enabled", "status"],
                "by": "reset-admin",
                "granted_admin": granted,
            },
        )
        db.commit()
    print(f"temporary password (shown once; must be changed at first sign-in): {temporary}")
    return 0


def worker_health(max_age_seconds: int = 60) -> int:
    """Container health check for the worker: a worker heartbeat in the queue tables is recent."""
    from sqlalchemy import text

    engine = make_engine(get_settings().database_url)
    with engine.connect() as conn:
        recent = conn.scalar(
            text(
                "select count(*) from procrastinate_workers "
                "where last_heartbeat > now() - make_interval(secs => :age)"
            ),
            {"age": max_age_seconds},
        )
    engine.dispose()
    return 0 if recent else 1


def embeddings() -> int:
    """Build the semantic index: a vector for every approved statement that lacks a current one."""
    from sqp.knowledge import semantic
    from sqp.knowledge.embedding import EmbeddingUnavailable

    settings = get_settings()
    try:
        ranker = semantic.ranker(settings)
    except EmbeddingUnavailable as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if ranker is None:
        print("semantic retrieval is off (SQP_SEMANTIC_RETRIEVAL); nothing to do")
        return 0
    count = semantic.index_all(make_sessionmaker(make_engine(settings.database_url)), ranker)
    print(f"semantic index is current: {count} approved statements ({ranker.embedder.model_id})")
    return 0


def worker() -> int:
    from sqp.jobs.app import app
    from sqp.wiring import register_adapters

    # The worker is a composition root too: historical imports detect formats in job bodies (M3).
    register_adapters()

    async def run() -> None:
        async with app.open_async():
            await app.run_worker_async(install_signal_handlers=True)

    if check_env() != 0:
        return 2
    # With semantic retrieval on: fail now if the model is unusable, and index before the first job.
    if embeddings() != 0:
        return 2
    asyncio.run(run())
    return 0


def scenario(action: str, confirmed: bool, out: str | None) -> int:
    """Evaluation scenarios (demo deployments only): reset, seed-c, files."""
    import os
    from pathlib import Path

    from sqp import scenarios

    settings = get_settings()
    try:
        scenarios.require_demo(settings)
        if action == "files":
            dest = Path(out or ".")
            dest.mkdir(parents=True, exist_ok=True)
            for name in scenarios.FILES:
                (dest / name).write_bytes(scenarios.read_file(name))
                print(dest / name)
            return 0
        factory = make_sessionmaker(make_engine(settings.database_url))
        with factory() as db:
            if action == "reset":
                scenarios.reset(
                    db,
                    settings,
                    allow=os.environ.get("SQP_ALLOW_SCENARIO_RESET", "").lower() == "true",
                    confirmed=confirmed,
                )
                migrate(settings.database_url)
                print(
                    "reset complete: the database is empty; open the app and run setup with the setup token"
                )
                return 0
            if action == "seed-c":
                print(scenarios.seed_c(db, settings))
                return 0
    except scenarios.ScenarioRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sqp")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply database migrations")
    sub.add_parser("check-env", help="verify the database belongs to the configured environment")
    sub.add_parser("demo-seed", help="load synthetic SynthCo scopes and people (demo deployments only)")
    sub.add_parser("worker", help="run the background job worker")
    sub.add_parser("embeddings", help="build the semantic retrieval index (when the feature is on)")
    sub.add_parser("worker-health", help="exit 0 if a worker heartbeat is recent (container health check)")
    ra = sub.add_parser(
        "reset-admin", help="break-glass: temporary password and sign-in for an administrator"
    )
    ra.add_argument("--email", required=True)
    ra.add_argument("--grant-admin", action="store_true", help="only when no active administrator exists")
    sc = sub.add_parser("scenario", help="M5 evaluation scenarios (demo deployments only)")
    sc.add_argument("action", choices=["reset", "seed-c", "files"])
    sc.add_argument("--yes-erase-everything", action="store_true", help="confirm a reset")
    sc.add_argument("--out", help="directory for `files`")
    args = parser.parse_args(argv)
    if args.command == "migrate":
        if check_env() != 0:
            return 2
        migrate(get_settings().database_url)
        return 0
    if args.command == "check-env":
        return check_env()
    if args.command == "demo-seed":
        return demo_seed()
    if args.command == "worker":
        if check_env() != 0 or not wait_for_migration(get_settings().database_url):
            return 2
        return worker()
    if args.command == "embeddings":
        return check_env() or embeddings()
    if args.command == "worker-health":
        return worker_health()
    if args.command == "scenario":
        return scenario(args.action, args.yes_erase_everything, args.out)
    if args.command == "reset-admin":
        return reset_admin(args.email, args.grant_admin)
    return 1
