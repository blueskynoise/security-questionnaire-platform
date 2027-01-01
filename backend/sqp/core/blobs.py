"""Content-addressed, write-once blob store on the blob volume (D16).

A blob's key is its SHA-256. Writing never replaces an existing file, and reading verifies the hash,
so an original upload cannot drift or be silently corrupted without the export refusing (V4).
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import text

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

KEY_RE = re.compile(r"^[0-9a-f]{64}$")


class BlobIntegrityError(RuntimeError):
    pass


class BlobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        if not KEY_RE.match(key):
            raise ValueError("invalid blob key")
        return self.root / key[:2] / key

    def put(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()
        path = self._path(key)
        if path.exists():
            self.get(key)  # an existing blob must still match its name
            return key
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # A private temporary file per call: concurrent puts of the same bytes (threads of one process
        # included) must never share one (review M5).
        fd, tmp_name = tempfile.mkstemp(prefix=f".{key}.", suffix=".tmp", dir=path.parent)
        tmp = Path(tmp_name)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o400)
        try:
            os.link(tmp, path)  # atomic and never overwrites
        except FileExistsError:
            pass  # another writer won; the existing file is verified below
        finally:
            tmp.unlink(missing_ok=True)
        self.get(key)
        return key

    def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            data = path.read_bytes()
        except FileNotFoundError as exc:
            raise BlobIntegrityError(f"blob {key[:12]}… is missing") from exc
        if hashlib.sha256(data).hexdigest() != key:
            raise BlobIntegrityError(f"blob {key[:12]}… does not match its hash")
        return data

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


class PostgresBlobStore(BlobStore):
    """The same write-once, hash-verified contract, in the `blobs` table, on the caller's session.

    Writing on the caller's session means a blob is committed exactly when the record that references
    it is (no orphaned or missing originals after a failure), and both are in one database backup. The
    API and the worker share it without a shared volume."""

    def __init__(self, db: Session) -> None:
        super().__init__("/nonexistent")
        self._db = db

    def put(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()
        self._db.execute(
            text(
                "insert into blobs (key, data, size, created_at) values (:k, :d, :n, now()) "
                "on conflict (key) do nothing"
            ),
            {"k": key, "d": data, "n": len(data)},
        )
        self.get(key)  # an existing row must still match its name
        return key

    def get(self, key: str) -> bytes:
        if not KEY_RE.match(key):
            raise ValueError("invalid blob key")
        row = self._db.execute(text("select data from blobs where key = :k"), {"k": key}).first()
        if row is None:
            raise BlobIntegrityError(f"blob {key[:12]}… is missing")
        data = bytes(row[0])
        if hashlib.sha256(data).hexdigest() != key:
            raise BlobIntegrityError(f"blob {key[:12]}… does not match its hash")
        return data

    def exists(self, key: str) -> bool:
        if not KEY_RE.match(key):
            raise ValueError("invalid blob key")
        return self._db.execute(text("select 1 from blobs where key = :k"), {"k": key}).first() is not None


def blob_store(backend: str, path: str, db: Session) -> BlobStore:
    if backend == "postgres":
        return PostgresBlobStore(db)
    if backend == "filesystem":
        return BlobStore(path)
    raise ValueError(f"unknown blob backend '{backend}'")
