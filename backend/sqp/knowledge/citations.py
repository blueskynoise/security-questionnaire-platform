"""Citations from live answers to knowledge revisions, and the disposition they imply (PRD §5).

Answer text never contains citation markers. A citation is carried to a new answer version only while
the cited statement still appears verbatim in the new text, so editing a statement away removes its
citation instead of leaving a claim of support the text no longer has.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.models import AnswerCitation, AnswerVersion, KnowledgeItem, KnowledgeRevision

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def for_version(
    db: Session, version_id: uuid.UUID | None
) -> list[tuple[AnswerCitation, KnowledgeRevision, KnowledgeItem]]:
    if version_id is None:
        return []
    rows = db.execute(
        select(AnswerCitation, KnowledgeRevision, KnowledgeItem)
        .join(KnowledgeRevision, KnowledgeRevision.id == AnswerCitation.knowledge_revision_id)
        .join(KnowledgeItem, KnowledgeItem.id == AnswerCitation.knowledge_item_id)
        .where(AnswerCitation.answer_version_id == version_id)
        .order_by(AnswerCitation.created_at, AnswerCitation.id)
    ).all()
    return [(r[0], r[1], r[2]) for r in rows]


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def carry(db: Session, parent: AnswerVersion | None, new: AnswerVersion) -> int:
    """Copy the parent's citations whose statement is still in the new text."""
    if parent is None:
        return 0
    text = _norm(new.text)
    n = 0
    for c, rev, _ in for_version(db, parent.id):
        if _norm(rev.statement) in text:
            db.add(
                AnswerCitation(
                    answer_version_id=new.id,
                    knowledge_item_id=c.knowledge_item_id,
                    knowledge_revision_id=rev.id,
                )
            )
            n += 1
    if n:
        db.flush()
    return n


def disposition(text: str, statements: list[str]) -> str | None:
    """Derived suggestion, never a mandatory field. None when no citation exists (caller decides between
    manual, N/A and restricted from the question's status)."""
    if not statements:
        return None
    if len(statements) >= 2:
        return "answered_by_composition"
    sentences = [s for s in (_norm(x) for x in _SENTENCE.split(text.strip())) if s]
    supported = _norm(statements[0])
    if sentences and all(s.rstrip(".!?") in supported for s in sentences):
        return "answered_from_knowledge"
    return "answered_by_composition"  # one item plus the operator's own wording


def describe(db: Session, version: AnswerVersion | None) -> dict[str, Any]:
    if version is None:
        return {"citations": [], "disposition": None}
    rows = for_version(db, version.id)
    return {
        "citations": [
            {
                "item_id": str(item.id),
                "display_id": item.display_id,
                "revision_id": str(rev.id),
                "rev": rev.rev,
                "statement": rev.statement,
                "current": item.approved_revision_id == rev.id and item.status == "approved",
            }
            for _, rev, item in rows
        ],
        "disposition": disposition(version.text, [rev.statement for _, rev, _ in rows]),
    }
