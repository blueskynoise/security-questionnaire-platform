from __future__ import annotations

from collections.abc import Iterator

from psycopg import errors as pg
from sqlalchemy import Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def make_engine(url: str) -> Engine:
    # hide_parameters: a failed statement's bound values (historical answer text) never reach logs.
    return create_engine(url, pool_pre_ping=True, future=True, hide_parameters=True)


def make_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def transient(exc: BaseException) -> bool:
    """Whether the database ended the work only because someone else was changing the same rows. It was rolled
    back completely, so doing it again is safe."""
    kinds = (pg.DeadlockDetected, pg.SerializationFailure, pg.LockNotAvailable)
    return isinstance(exc, kinds) or isinstance(getattr(exc, "orig", None), kinds)
