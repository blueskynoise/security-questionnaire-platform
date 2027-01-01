"""Content-addressed blobs stored in PostgreSQL (hosted deployments without a shared volume, M5).

Same contract as the filesystem store (D16): the key is the SHA-256 of the bytes, rows are write-once
and every read verifies the hash. Keeping originals in the database also puts them in the database
backup, so one backup restores both records and the files they came from.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from sqp.db import Base
from sqp.models._types import Timestamp


class StoredBlob(Base):
    __tablename__ = "blobs"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    size: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[Timestamp]
