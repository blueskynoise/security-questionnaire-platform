"""Ranking approved knowledge by meaning instead of shared words (D5, O5). Off unless enabled.

This module only orders statements. Which statements may be used is still decided, for every one of
them, by `retrieval._check`; nothing here can make a statement eligible.

Vectors are derived data, stored beside the statements and rebuilt when missing or stale. Customer
names are never embedded (A10): they are replaced by a fixed phrase in the statement and in the
question before either reaches the model.
"""

from __future__ import annotations

import hashlib
import threading
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased, sessionmaker

from sqp.config import Settings
from sqp.knowledge.embedding import Embedder, OnnxEmbedder, Vectors
from sqp.models import KnowledgeEmbedding, KnowledgeItem, KnowledgeRevision
from sqp.models._types import utcnow
from sqp.processing.identifiers import Pseudonymizer

NEUTRAL_CUSTOMER = "the customer"
# Vectors kept in memory per process, so a run of questions reads each stored vector once.
CACHE_LIMIT = 20_000
_CHUNK = 2_000


def embedded_text(statement: str, customer_names: Iterable[str | None]) -> str:
    return Pseudonymizer(customer_names, b"").mask(statement, NEUTRAL_CUSTOMER)


def neutral(texts: Iterable[str], customer_names: Iterable[str | None]) -> list[str]:
    """Many texts at once, without the names of customers."""
    names = Pseudonymizer(set(customer_names), b"")
    return [names.mask(t, NEUTRAL_CUSTOMER) for t in texts]


def _revision_text(rev: KnowledgeRevision) -> str:
    return embedded_text(rev.statement, [*(rev.customer_refs or []), *(rev.nda_customer_refs or [])])


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass
class Ranker:
    embedder: Embedder
    _cache: dict[uuid.UUID, tuple[str, Vectors]] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def similarities(
        self,
        db: Session,
        query: str,
        revisions: Sequence[KnowledgeRevision],
        customer_names: Iterable[str | None] = (),
    ) -> dict[uuid.UUID, float]:
        """Cosine similarity between the question and each statement, by revision id."""
        if not revisions:
            return {}
        vectors = self.vectors(db, revisions)
        question = self.embedder.embed([embedded_text(query, customer_names)], query=True)[0]
        ids = [r.id for r in revisions]
        scores = np.stack([vectors[i] for i in ids]) @ question
        return {i: float(s) for i, s in zip(ids, scores, strict=True)}

    def vectors(self, db: Session, revisions: Sequence[KnowledgeRevision]) -> dict[uuid.UUID, Vectors]:
        """A current vector for every revision: from memory, else from the database, else computed now
        and stored. A stored vector is used only if it was made by this model from this exact text."""
        texts = {r.id: _revision_text(r) for r in revisions}
        wanted = {rid: _digest(text) for rid, text in texts.items()}
        out: dict[uuid.UUID, Vectors] = {}
        with self._lock:
            for rid, digest in wanted.items():
                hit = self._cache.get(rid)
                if hit is not None and hit[0] == digest:
                    out[rid] = hit[1]
        missing = [rid for rid in wanted if rid not in out]
        size = self.embedder.dimensions * 4
        for start in range(0, len(missing), _CHUNK):
            rows = db.execute(
                select(
                    KnowledgeEmbedding.revision_id, KnowledgeEmbedding.text_hash, KnowledgeEmbedding.vector
                )
                .where(KnowledgeEmbedding.revision_id.in_(missing[start : start + _CHUNK]))
                .where(KnowledgeEmbedding.model == self.embedder.model_id)
            ).all()
            for rid, digest, raw in rows:
                if digest == wanted[rid] and len(raw) == size:
                    out[rid] = np.frombuffer(raw, dtype="<f4")
        fresh = [rid for rid in missing if rid not in out]
        if fresh:
            made = self.embedder.embed([texts[rid] for rid in fresh])
            for rid, vector in zip(fresh, made, strict=True):
                out[rid] = np.asarray(vector, dtype="<f4")
            self._store(db, {rid: (wanted[rid], out[rid]) for rid in fresh})
        with self._lock:
            if len(self._cache) + len(missing) > CACHE_LIMIT:
                self._cache.clear()
            for rid in missing:
                self._cache[rid] = (wanted[rid], out[rid])
        return out

    def _store(self, db: Session, rows: dict[uuid.UUID, tuple[str, Vectors]]) -> None:
        # Its own short transaction: the caller may be read-only, or may roll back before a model call.
        now = utcnow()
        values = [
            {
                "revision_id": rid,
                "model": self.embedder.model_id,
                "text_hash": digest,
                "vector": vector.tobytes(),
                "created_at": now,
            }
            for rid, (digest, vector) in rows.items()
        ]
        with Session(bind=db.get_bind()) as own:
            for start in range(0, len(values), _CHUNK):
                stmt = insert(KnowledgeEmbedding).values(values[start : start + _CHUNK])
                own.execute(
                    stmt.on_conflict_do_update(
                        index_elements=[KnowledgeEmbedding.revision_id],
                        set_={
                            "model": stmt.excluded.model,
                            "text_hash": stmt.excluded.text_hash,
                            "vector": stmt.excluded.vector,
                            "created_at": stmt.excluded.created_at,
                        },
                    )
                )
            own.commit()


@lru_cache(maxsize=2)
def _ranker_for(path: str) -> Ranker:
    return Ranker(OnnxEmbedder(path))


def ranker(settings: Settings) -> Ranker | None:
    """The process-wide ranker, or None when semantic retrieval is off. Raises `EmbeddingUnavailable`
    when it is on but the model files are missing or are not the pinned ones."""
    if not settings.semantic_retrieval:
        return None
    return _ranker_for(settings.embedding_model_path)


def index_all(sessions: sessionmaker[Session], using: Ranker) -> int:
    """Compute vectors for every approved statement that lacks a current one. Returns how many
    statements are now indexed. Retrieval does this on demand as well; this only moves the cost off
    the first question."""
    rev = aliased(KnowledgeRevision)
    with sessions() as db:
        revisions = db.scalars(
            select(rev)
            .join(KnowledgeItem, KnowledgeItem.approved_revision_id == rev.id)
            .where(KnowledgeItem.status == "approved")
        ).all()
        return len(using.vectors(db, revisions))
