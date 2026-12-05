"""Pruning of short-lived authentication metadata (D11: sensitive metadata is not kept indefinitely).

The same statements run from the worker (sqp.jobs.tasks.prune_auth_records) and from tests.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

# Failed-login ledger rows only matter inside the rate-limit window (minutes); keep one day for review.
# Revoked or expired sessions are kept 30 days for incident investigation, then removed.
# Idempotency records only need to outlive client retries.
PRUNE_STATEMENTS: dict[str, str] = {
    "login_attempts": "delete from login_attempts where attempted_at < now() - interval '1 day'",
    "sessions": ("delete from sessions where coalesce(revoked_at, expires_at) < now() - interval '30 days'"),
    "idempotency_records": "delete from idempotency_records where created_at < now() - interval '7 days'",
}


def prune_auth_records(session: Session) -> dict[str, int]:
    counts = {}
    for name, sql in PRUNE_STATEMENTS.items():
        counts[name] = session.execute(text(sql)).rowcount  # type: ignore[attr-defined]
    return counts
