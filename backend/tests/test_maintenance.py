from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from sqp.core.maintenance import prune_auth_records
from sqp.models import IdempotencyRecord, LoginAttempt, Person, UserSession


def test_prunes_only_old_auth_metadata(db) -> None:  # type: ignore[no-untyped-def]
    now = datetime.now(UTC)
    p = Person(display_name="P", login_enabled=True, roles=["viewer"])
    db.add(p)
    db.flush()
    db.add_all(
        [
            LoginAttempt(account_key="a", source_key="s", attempted_at=now - timedelta(days=2)),
            LoginAttempt(account_key="a", source_key="s", attempted_at=now - timedelta(minutes=5)),
            UserSession(
                token_hash="old",
                person_id=p.id,
                provider="local",
                csrf_token="c",
                created_at=now - timedelta(days=60),
                last_seen_at=now - timedelta(days=60),
                expires_at=now - timedelta(days=40),
            ),
            UserSession(
                token_hash="revoked-recently",
                person_id=p.id,
                provider="local",
                csrf_token="c",
                created_at=now - timedelta(days=3),
                last_seen_at=now - timedelta(days=3),
                expires_at=now + timedelta(days=4),
                revoked_at=now - timedelta(days=1),
            ),
            UserSession(
                token_hash="live",
                person_id=p.id,
                provider="local",
                csrf_token="c",
                created_at=now,
                last_seen_at=now,
                expires_at=now + timedelta(days=7),
            ),
            IdempotencyRecord(
                key="old",
                person_id=p.id,
                request_fingerprint="f",
                status_code=201,
                response_body={},
                created_at=now - timedelta(days=8),
            ),
            IdempotencyRecord(
                key="new", person_id=p.id, request_fingerprint="f", status_code=201, response_body={}
            ),
        ]
    )
    db.commit()
    counts = prune_auth_records(db)
    db.commit()
    assert counts == {"login_attempts": 1, "sessions": 1, "idempotency_records": 1}
    assert db.scalar(select(func.count()).select_from(LoginAttempt)) == 1
    assert set(db.scalars(select(UserSession.token_hash))) == {"revoked-recently", "live"}
    assert set(db.scalars(select(IdempotencyRecord.key))) == {"new"}
