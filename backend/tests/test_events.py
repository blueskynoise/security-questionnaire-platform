from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from sqp.core.events import EventPayloadError, record_event
from sqp.models import Event


def _write(db, key: str = "k1", **kw):  # type: ignore[no-untyped-def]
    return record_event(
        db,
        type="test.happened",
        subject_type="test",
        subject_id="1",
        idempotency_key=key,
        actor_type="system",
        **kw,
    )


def test_same_idempotency_key_stores_one_row(db) -> None:  # type: ignore[no-untyped-def]
    first = _write(db)
    second = _write(db)
    db.commit()
    assert first is not None and second is None
    assert db.scalar(select(func.count()).select_from(Event)) == 1


def test_replay_in_separate_transactions_is_dropped(db) -> None:  # type: ignore[no-untyped-def]
    _write(db, payload={"n": 1})
    db.commit()
    assert _write(db, payload={"n": 2}) is None
    db.commit()
    assert db.scalar(select(Event.payload)) == {"n": 1}


@pytest.mark.parametrize("key", ["text", "email", "answer_text", "customer_name", "password"])
def test_content_keys_are_rejected(db, key: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(EventPayloadError):
        _write(db, payload={key: "x"})


def test_events_are_append_only(db) -> None:  # type: ignore[no-untyped-def]
    _write(db)
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("update events set type = 'changed'"))
    db.rollback()


def test_event_rolls_back_with_state_change(db) -> None:  # type: ignore[no-untyped-def]
    _write(db)
    db.rollback()
    assert db.scalar(select(func.count()).select_from(Event)) == 0
