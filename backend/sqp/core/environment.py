"""Production/demo separation (D1, T15, INV-11)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.config import Environment
from sqp.models import Workspace


class EnvironmentMismatchError(RuntimeError):
    pass


def verify_environment(session: Session, configured: Environment) -> None:
    """Refuse to operate when the database belongs to the other environment.

    Reads the one column it needs. It runs before migrations, when the table can lack columns the
    model already has, so it must not load the whole row.
    """
    stored = session.scalar(select(Workspace.environment).where(Workspace.id == 1))
    if stored is not None and stored != configured.value:
        raise EnvironmentMismatchError(
            f"Configured environment is '{configured.value}' but this database belongs to a "
            f"'{stored}' workspace. Synthetic and production data must never mix."
        )


def check_environment(session: Session, configured: Environment) -> Workspace | None:
    """The same refusal, for a migrated database; returns the workspace."""
    verify_environment(session, configured)
    return session.scalar(select(Workspace).where(Workspace.id == 1))


def require_demo(session: Session, configured: Environment) -> None:
    """Guard for synthetic seeding: both configuration and database must say demo."""
    if configured is not Environment.DEMO:
        raise EnvironmentMismatchError("Synthetic data may only be loaded when SQP_ENVIRONMENT=demo.")
    ws = check_environment(session, configured)
    if ws is None:
        raise EnvironmentMismatchError("Run the setup wizard first; the demo workspace does not exist yet.")
    if ws.environment != Environment.DEMO.value:
        raise EnvironmentMismatchError("This database is not a demo workspace.")
