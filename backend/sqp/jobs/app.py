"""Background worker (ADR 0001). Task arguments carry IDs only (A10)."""

from __future__ import annotations

import os

import procrastinate

STALLED_AFTER_SECONDS = 30
FINISHED_JOB_RETENTION_DAYS = 14


def _conninfo(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


# The connector does not connect until the app is opened, so reading the URL at import time is safe.
# Tasks and periodic schedules are bound to this one app instance (a `with_connector` copy is not enough
# for procrastinate's periodic deferrer), so the worker and the web process both use it directly.
app = procrastinate.App(
    connector=procrastinate.PsycopgConnector(conninfo=_conninfo(os.environ.get("SQP_DATABASE_URL", ""))),
    import_paths=["sqp.jobs.tasks"],
)
