"""Transactional enqueue (ADR 0001 rule 1): the job row is inserted on the session's own connection,
so it exists only if the state change it belongs to commits."""

from __future__ import annotations

import json
from typing import Any

from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import text
from sqlalchemy.orm import Session


def defer(session: Session, task: Any, *, queueing_lock: str | None = None, **kwargs: Any) -> bool:
    """Enqueue `task(**kwargs)` inside the session's transaction. Arguments must be IDs only (A10).

    Returns False when an equivalent job is already queued (its queueing lock is held), which is
    success for an idempotent job.
    """
    conn = session.connection().connection.driver_connection
    try:
        # A savepoint keeps the outer transaction usable if the queueing lock rejects the insert.
        with session.begin_nested():
            task.configure(connection=conn, queueing_lock=queueing_lock).defer(**kwargs)
    except AlreadyEnqueued:
        return False
    return True


def waiting(session: Session, task: Any, **kwargs: Any) -> bool:
    """Whether a job for exactly this is still to be done: it waits behind others, or has just begun."""
    found = session.scalar(
        text(
            "select exists (select 1 from procrastinate_jobs where task_name = :task "
            "and status in ('todo', 'doing') and args @> cast(:args as jsonb))"
        ),
        {"task": task.name, "args": json.dumps(kwargs)},
    )
    return bool(found)
