"""The sentences behind suggestions, as the analysis recognizes them from one run to the next.

A suggestion keeps the keys of the sentences it covers (`Proposal.digests`). Rows written before that was
recorded have none, and then the keys come from the past answers themselves."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.models import AnswerVersion, ClusterMember, Proposal, ProposalSource, Question
from sqp.normalization.engine import claim_keys


@dataclass(frozen=True)
class Said:
    """One sentence of a past answer that a suggestion rests on."""

    answer: uuid.UUID
    key: str  # what it was stored under
    now: frozenset[str]  # what the same place is called today: sentences may be divided differently since


def sources(db: Session, proposals: Collection[uuid.UUID]) -> Mapping[uuid.UUID, list[Said]]:
    """What each of these suggestions rests on."""
    return _said(db, ProposalSource.proposal_id, ProposalSource, proposals)


def members(db: Session, clusters: Collection[uuid.UUID]) -> Mapping[uuid.UUID, list[Said]]:
    """What the past answers say that an analysis put together."""
    return _said(db, ClusterMember.cluster_id, ClusterMember, clusters)


def _said(
    db: Session, of_: Any, model: type[ProposalSource] | type[ClusterMember], ids: Collection[uuid.UUID]
) -> Mapping[uuid.UUID, list[Said]]:
    out: dict[uuid.UUID, list[Said]] = defaultdict(list)
    wanted = list(ids)
    for i in range(0, len(wanted), 1000):
        rows = db.execute(
            select(
                of_,
                AnswerVersion.id,
                model.claim_text,
                Question.text,
                AnswerVersion.choice,
                AnswerVersion.text,
            )
            .select_from(model)
            .join(AnswerVersion, AnswerVersion.id == model.answer_version_id)
            .join(Question, Question.id == AnswerVersion.question_id)
            .where(of_.in_(wanted[i : i + 1000]))
        )
        for owner, answer, claim, question, choice, text in rows:
            key, now = claim_keys(question, choice, text, claim)
            out[owner].append(Said(answer, key, frozenset(now)))
    return out


def of(db: Session, p: Proposal) -> set[str]:
    """What a suggestion says, as keys of its sentences. They outlive the suggestion, which every analysis
    replaces by a new one."""
    return set(p.digests or []) or {k for s in sources(db, [p.id]).get(p.id, ()) for k in {s.key, *s.now}}
