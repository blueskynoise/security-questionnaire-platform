"""The processing-authorization boundary (D27, docs/12 §5).

`authorize` is the only constructor of `Permit`. It loads the authorization state for a request,
evaluates it with the pure `eligibility.evaluate`, writes one append-only `processing_decisions` row
(identifiers, digests, policy version and reason codes; never text) and commits it, then either returns
a permit or raises `ProcessingDenied`.

Callers describe *what* to send as content items, never as free text alone:

- `Ref(kind, id)`: a stored record; the boundary loads its text.
- `Metadata(questionnaire_id, field)`: an allow-listed questionnaire field.
- `Excerpt(of, text)`: a verbatim span of a stored record (verified).
- `Derived(text, sources)`: text derived from the listed sources (model output, summaries). It is
  eligible only if every source is; its provenance is declared by the calling code.
"""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import re
import uuid
import weakref
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from sqp.config import Settings
from sqp.history.restriction import RESTRICTED_FLAGS
from sqp.models import (
    AIDestination,
    AnswerRestriction,
    AnswerVersion,
    Cluster,
    ClusterMember,
    KnowledgeItem,
    KnowledgeRevision,
    KnowledgeSource,
    ProcessingDecision,
    ProcessingHold,
    ProcessingPolicy,
    ProcessingRecordAuthorization,
    ProcessingSourceAuthorization,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
    Workspace,
)
from sqp.models._types import utcnow
from sqp.processing.eligibility import (
    BaseRecord,
    Decision,
    DestinationGrant,
    DestinationState,
    Identifiers,
    ItemDecision,
    ItemState,
    Mode,
    PolicyState,
    Reason,
    RecordAuth,
    Sensitivity,
    Snapshot,
    SourceAuth,
    Subject,
    Workload,
    evaluate,
)

METADATA_FIELDS = ("title", "customer_name", "customer_ref")
# Lexicon flags that restrict; "manual" is a deliberate human mark and is handled as an access restriction.
_SENSITIVITY_FLAGS = RESTRICTED_FLAGS - {"manual"}
# Disclosure decisions that let a statement leave the organization (customer and NDA rules still apply).
EXTERNALLY_DISCLOSABLE = ("external", "nda")


@dataclass(frozen=True)
class Ref:
    kind: Literal["question", "answer_version", "proposal", "cluster", "knowledge_revision"]
    id: uuid.UUID


@dataclass(frozen=True)
class Metadata:
    questionnaire_id: uuid.UUID
    field: str


@dataclass(frozen=True)
class Excerpt:
    of: Ref
    text: str = field(repr=False)


@dataclass(frozen=True)
class Derived:
    text: str = field(repr=False)
    sources: tuple[Item, ...] = ()  # nested Excerpt and Derived items are resolved recursively


Item = Ref | Metadata | Excerpt | Derived


class ProcessingDenied(Exception):
    """Raised when a request is not eligible. Carries identifiers and reason codes only."""

    def __init__(self, decision_id: uuid.UUID, reasons: Sequence[str], items: Sequence[ItemDecision]):
        self.decision_id = decision_id
        self.reasons = tuple(reasons)
        self.items = tuple(items)
        super().__init__(f"processing denied ({', '.join(self.reasons)}); decision {decision_id}")


_ISSUER = object()
# Every permit `authorize` issued and that is still alive. Identity-based (Permit has eq=False), so a copy
# made with dataclasses.replace() is not in it and is refused by the gateway and OutboundRequest.
_ISSUED: weakref.WeakSet[Permit] = weakref.WeakSet()
CALLER_REF = re.compile(r"^[A-Za-z0-9:._/-]{1,200}$")


@dataclass(frozen=True)
class Prompt:
    """A registered, versioned prompt: fixed instructions and output schema written in code.

    Free text never travels outside content items: the gateway accepts only a prompt id from its registry,
    and the decision log records the id and the digest of the text and schema."""

    id: str
    workload: Workload
    text: str = field(repr=False)
    schema: str | None = None
    # Items are shown to the model as 1, 2, 3 instead of by record id. Shorter, and nothing to mistype.
    numbered: bool = False

    @property
    def digest(self) -> str:
        body: dict[str, Any] = {"text": self.text, "schema": self.schema}
        if self.numbered:
            body["numbered"] = True
        return digest(json.dumps(body, sort_keys=True))


@dataclass(frozen=True)
class PermittedItem:
    kind: str
    id: str
    digest: str
    text: str = field(repr=False)


@dataclass(frozen=True, eq=False)
class Permit:
    """Proof that one request was authorized at one moment. Only `authorize` can construct it."""

    decision_id: uuid.UUID
    workload: Workload
    destination_id: str
    provider: str
    model: str
    policy_version: int
    identifiers: Identifiers
    items: tuple[PermittedItem, ...]
    attempt: int
    prompt: Prompt
    known_identifiers: tuple[str, ...] = field(default=(), repr=False)
    # The destination's credential *reference* (never a secret), pinned by its config digest.
    credential_ref: str | None = field(default=None, repr=False)
    _issuer: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._issuer is not _ISSUER:
            raise TypeError("a Permit can only be issued by sqp.processing.boundary.authorize")


def is_issued(permit: object) -> bool:
    return isinstance(permit, Permit) and permit in _ISSUED


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def answer_content(av: AnswerVersion) -> str:
    """The text of an answer version as sent to a model: the choice, then the free text."""
    parts = [p for p in ((av.choice or "").strip(), (av.text or "").strip()) if p]
    return "\n".join(parts)


def _metadata(qn: Questionnaire) -> dict[str, str | None]:
    return {f: getattr(qn, f) for f in METADATA_FIELDS}


def questionnaire_digest(qn: Questionnaire) -> str:
    return digest(json.dumps(_metadata(qn), sort_keys=True))


def record_digest(db: Session, kind: str, record_id: uuid.UUID) -> str | None:
    """Current content digest of a record that can carry an explicit record authorization."""
    if kind == "question":
        q = db.get(Question, record_id)
        return digest(q.text) if q else None
    if kind == "answer_version":
        av = db.get(AnswerVersion, record_id)
        return digest(answer_content(av)) if av else None
    if kind == "questionnaire":
        qn = db.get(Questionnaire, record_id)
        return questionnaire_digest(qn) if qn else None
    if kind == "knowledge_revision":
        rev = db.get(KnowledgeRevision, record_id)
        return digest(rev.statement) if rev else None
    return None


def _missing(kind: str, record_id: str) -> BaseRecord:
    return BaseRecord(
        kind=kind,
        id=record_id,
        digest=None,
        lineage=((kind, record_id),),
        questionnaire_id=None,
        batch_id=None,
    )


class _Loader:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._questionnaires: dict[uuid.UUID, Questionnaire | None] = {}

    def _qn(self, qid: uuid.UUID) -> Questionnaire | None:
        if qid not in self._questionnaires:
            self._questionnaires[qid] = self.db.get(Questionnaire, qid)
        return self._questionnaires[qid]

    def _ancestry(self, qn_id: uuid.UUID) -> tuple[tuple[Subject, ...], str | None, str | None]:
        qn = self._qn(qn_id)
        if qn is None:
            return (("questionnaire", str(qn_id)),), str(qn_id), None
        lineage: list[Subject] = [("questionnaire", str(qn.id))]
        if qn.batch_id is not None:
            lineage.append(("import_batch", str(qn.batch_id)))
        return tuple(lineage), str(qn.id), str(qn.batch_id) if qn.batch_id else None

    def question(self, qid: uuid.UUID) -> tuple[BaseRecord, str | None]:
        q = self.db.get(Question, qid)
        if q is None:
            return _missing("question", str(qid)), None
        anc, qn_id, batch = self._ancestry(q.questionnaire_id)
        base = BaseRecord(
            "question", str(q.id), digest(q.text), (("question", str(q.id)), *anc), qn_id, batch
        )
        return base, q.text

    def answer(self, avid: uuid.UUID) -> tuple[BaseRecord, str | None]:
        av = self.db.get(AnswerVersion, avid)
        if av is None:
            return _missing("answer_version", str(avid)), None
        q = self.db.get(Question, av.question_id)
        if q is None:  # pragma: no cover - foreign key
            return _missing("answer_version", str(avid)), None
        anc, qn_id, batch = self._ancestry(q.questionnaire_id)
        row = self.db.get(AnswerRestriction, av.id)
        flags: frozenset[str] | None
        if row is None or row.classifier_version is None:
            flags, manual = None, row is not None and row.manual == "restricted"  # not classified
        else:
            flags = frozenset((set(row.flags) - set(row.cleared_flags)) & _SENSITIVITY_FLAGS)
            manual = row.manual == "restricted"
        text = answer_content(av)
        lineage = (("answer_version", str(av.id)), ("question", str(q.id)), *anc)
        return BaseRecord(
            "answer_version", str(av.id), digest(text), lineage, qn_id, batch, flags, manual
        ), text

    def questionnaire(self, qn_id: uuid.UUID) -> tuple[BaseRecord, Questionnaire | None]:
        qn = self._qn(qn_id)
        if qn is None:
            return _missing("questionnaire", str(qn_id)), None
        anc, qid, batch = self._ancestry(qn.id)
        return BaseRecord("questionnaire", str(qn.id), questionnaire_digest(qn), anc, qid, batch), qn

    def _answers(self, ids: Iterable[uuid.UUID]) -> tuple[BaseRecord, ...]:
        return tuple(self.answer(a)[0] for a in dict.fromkeys(ids))

    def resolve(self, item: Item) -> tuple[ItemState, str | None]:
        if isinstance(item, Ref):
            return self._ref(item)
        if isinstance(item, Metadata):
            base, qn = self.questionnaire(item.questionnaire_id)
            item_id = f"{item.questionnaire_id}:{item.field}"
            if item.field not in METADATA_FIELDS:
                return ItemState("metadata", item_id, None, (base,), integrity=Reason.METADATA_FIELD), None
            value = getattr(qn, item.field) if qn is not None else None
            return ItemState("metadata", item_id, digest(value) if value else None, (base,)), value
        if isinstance(item, Excerpt):
            src, text = self._ref(item.of)
            ok = bool(item.text.strip()) and text is not None and item.text in text
            state = ItemState(
                "excerpt",
                f"{item.of.kind}:{item.of.id}",
                digest(item.text),
                src.bases,
                src.hold_subjects,
                None if ok else Reason.EXCERPT_MISMATCH,
            )
            return state, item.text
        if isinstance(item, Derived):
            bases: list[BaseRecord] = []
            holds: list[Subject] = []
            integrity: Reason | None = None
            flags: set[str] = set()
            unclassified = manual = unpinned = False
            for s in item.sources:
                st, _ = self.resolve(s)
                bases.extend(st.bases if st.bases else (_missing(st.kind, st.id),))
                if st.digest is None:  # a source whose own value is missing (an empty metadata field)
                    bases.append(_missing(st.kind, st.id))
                holds.extend(st.hold_subjects)
                integrity = integrity or st.integrity
                unclassified |= st.flags is None
                flags |= st.flags or set()
                manual |= st.manual_restricted
                unpinned |= st.unpinned_text
            return ItemState(
                "derived",
                digest(item.text),
                digest(item.text),
                tuple(bases),
                tuple(holds),
                integrity,
                None if unclassified else frozenset(flags),
                manual,
                unpinned,
            ), item.text
        raise TypeError(f"unsupported content item: {type(item).__name__}")

    def _proposal_lineage(self, root: Proposal) -> tuple[list[uuid.UUID], list[Subject], list[Proposal]]:
        """Every answer a candidate's text may rest on: its current sources, its wording source, and,
        transitively, the sources of the candidates it was split or merged from (`derived_from`). Split
        moves sources out of a candidate without changing its statement, so current sources alone are not
        enough. Holds on any ancestor candidate or its cluster carry over."""
        answers: list[uuid.UUID] = []
        holds: list[Subject] = []
        seen: set[uuid.UUID] = set()
        proposals: list[Proposal] = []
        stack = [root]
        while stack:
            p = stack.pop()
            if p.id in seen:
                continue
            seen.add(p.id)
            proposals.append(p)
            holds.append(("proposal", str(p.id)))
            if p.cluster_id is not None:
                holds.append(("cluster", str(p.cluster_id)))
            answers.extend(
                self.db.scalars(
                    select(ProposalSource.answer_version_id)
                    .where(ProposalSource.proposal_id == p.id)
                    .order_by(ProposalSource.answer_version_id)
                ).all()
            )
            if p.wording_source_id is not None:
                answers.append(p.wording_source_id)
            for ref in p.derived_from or []:
                parent = self.db.scalar(select(Proposal).where(Proposal.display_id == str(ref)))
                if parent is not None:
                    stack.append(parent)
                    continue
                av = self.db.scalar(select(AnswerVersion).where(AnswerVersion.display_id == str(ref)))
                if av is None:
                    try:
                        av = self.db.get(AnswerVersion, uuid.UUID(str(ref)))
                    except ValueError:
                        av = None
                if av is not None:
                    answers.append(av.id)
                else:  # an ancestor we cannot resolve: fail closed
                    answers.append(uuid.uuid5(uuid.NAMESPACE_URL, f"unresolved:{ref}"))
        return answers, holds, proposals

    def _ref(self, ref: Ref) -> tuple[ItemState, str | None]:
        rid = str(ref.id)
        if ref.kind == "question":
            base, text = self.question(ref.id)
            return ItemState("question", rid, base.digest, (base,)), text
        if ref.kind == "answer_version":
            base, text = self.answer(ref.id)
            return ItemState("answer_version", rid, base.digest, (base,)), text
        if ref.kind == "proposal":
            p = self.db.get(Proposal, ref.id)
            if p is None:
                return ItemState("proposal", rid, None, (_missing("proposal", rid),)), None
            answers, holds, proposals = self._proposal_lineage(p)
            text = p.edited_statement or p.proposed_statement
            flags: set[str] = set()
            manual = False
            for q in proposals:  # the candidate's own text, and every parent's, as classified
                own = set(q.flags) - set(q.cleared_flags)
                manual |= "manual" in own
                flags |= own & _SENSITIVITY_FLAGS
            state = ItemState(
                "proposal",
                rid,
                digest(text),
                self._answers(answers),
                tuple(holds),
                flags=frozenset(flags),
                manual_restricted=manual,
                unpinned_text=bool(p.edited_statement),
            )
            return state, text
        if ref.kind == "cluster":
            c = self.db.get(Cluster, ref.id)
            if c is None:
                return ItemState("cluster", rid, None, (_missing("cluster", rid),)), None
            members = self.db.scalars(
                select(ClusterMember.answer_version_id)
                .where(ClusterMember.cluster_id == c.id)
                .order_by(ClusterMember.answer_version_id)
            ).all()
            return (
                ItemState("cluster", rid, digest(c.leader_text), self._answers(members), (("cluster", rid),)),
                c.leader_text,
            )
        if ref.kind == "knowledge_revision":
            return self._knowledge(ref.id)
        raise TypeError(f"unsupported reference kind: {ref.kind}")

    def _knowledge(self, rev_id: uuid.UUID) -> tuple[ItemState, str | None]:
        """A knowledge statement rests on itself (authorized individually, digest-pinned) and on every
        recorded source: approval of a statement does not lift its sources' processing restrictions.

        Consolidation folds items into a target. The target then also rests on each folded item: its
        latest statement (which must be authorized in its own right), its holds and its sources,
        transitively. A merged item therefore never has broader processing rights than any item that
        contributed to it, and a hold on a folded item keeps applying after the merge."""
        rid = str(rev_id)
        rev = self.db.get(KnowledgeRevision, rev_id)
        if rev is None:
            return ItemState("knowledge_revision", rid, None, (_missing("knowledge_revision", rid),)), None
        bases: list[BaseRecord] = []
        holds: list[Subject] = []
        self._knowledge_lineage(rev, bases, holds, set())
        item = self.db.get(KnowledgeItem, rev.item_id)
        if item is None or item.status != "approved" or item.approved_revision_id != rev.id:
            # Only the wording in force is covered by a standing authorization.
            bases[0] = dataclasses.replace(bases[0], approved=False)
        own = bases[0]
        return ItemState("knowledge_revision", rid, own.digest, tuple(bases), tuple(holds)), rev.statement

    def _knowledge_lineage(
        self,
        rev: KnowledgeRevision,
        bases: list[BaseRecord],
        holds: list[Subject],
        seen: set[uuid.UUID],
    ) -> None:
        if rev.item_id in seen:
            return
        seen.add(rev.item_id)
        rid = str(rev.id)
        item_subject: Subject = ("knowledge_item", str(rev.item_id))
        bases.append(
            BaseRecord(
                "knowledge_revision",
                rid,
                digest(rev.statement),
                (("knowledge_revision", rid), item_subject),
                None,
                None,
                approved=True,
                disclosure=rev.disclosure,
            )
        )
        holds.append(item_subject)
        sources = self.db.scalars(
            select(KnowledgeSource).where(KnowledgeSource.item_id == rev.item_id).order_by(KnowledgeSource.id)
        ).all()
        answers = [s.source_id for s in sources if s.source_type in ("historical_answer", "live_answer")]
        for s in sources:
            if s.via_item_id is not None:  # copied from a folded item: that item's holds still apply
                holds.append(("knowledge_item", str(s.via_item_id)))
            if s.source_type == "proposal" and s.source_id is not None:
                p = self.db.get(Proposal, s.source_id)
                if p is None:
                    bases.append(_missing("proposal", str(s.source_id)))
                    continue
                more, more_holds, _ = self._proposal_lineage(p)
                answers.extend(more)
                holds.extend(more_holds)
            elif s.source_type == "knowledge_item" and s.source_id is not None:
                folded = self.db.get(KnowledgeItem, s.source_id)
                latest = (
                    self.db.get(KnowledgeRevision, folded.latest_revision_id)
                    if folded is not None and folded.latest_revision_id
                    else None
                )
                if latest is None:  # an ancestor we cannot resolve: fail closed
                    bases.append(_missing("knowledge_item", str(s.source_id)))
                    continue
                self._knowledge_lineage(latest, bases, holds, seen)
        bases.extend(self._answers(a for a in answers if a is not None))


def _latest(db: Session, model: Any, subjects: set[Subject]) -> dict[Subject, Any]:
    """The latest row per (subject_kind, subject_id) among `subjects` of an append-only table."""
    keys = []
    for kind, sid in subjects:
        try:
            keys.append((kind, uuid.UUID(sid)))
        except ValueError:
            continue
    if not keys:
        return {}
    rows: Sequence[Any] = db.scalars(
        select(model).where(tuple_(model.subject_kind, model.subject_id).in_(keys)).order_by(model.seq)
    ).all()
    out: dict[Subject, Any] = {}
    for r in rows:  # ascending: later rows overwrite earlier ones
        out[(r.subject_kind, str(r.subject_id))] = r
    return out


def current_policy(db: Session) -> ProcessingPolicy | None:
    return db.scalar(
        select(ProcessingPolicy)
        .where(ProcessingPolicy.status == "active")
        .order_by(ProcessingPolicy.version.desc())
        .limit(1)
    )


def excluded_since(db: Session, row: ProcessingPolicy | None) -> dict[str, datetime]:
    """Since when the policy in force, and every one before it without a break, left a kind out."""
    left = set(row.knowledge_excluded) if row is not None else set()
    out: dict[str, datetime] = {}
    in_force = select(ProcessingPolicy).where(ProcessingPolicy.effective_at.is_not(None))
    for p in db.scalars(in_force.order_by(ProcessingPolicy.version.desc())) if left else ():
        left &= set(p.knowledge_excluded)
        out |= {kind: p.effective_at for kind in left if p.effective_at is not None}
    return out


def policy_state(
    row: ProcessingPolicy | None, since: Mapping[str, datetime] | None = None
) -> PolicyState | None:
    if row is None:
        return None
    grants = {
        dest_id: DestinationGrant(frozenset(g.get("workloads", [])), str(g.get("config_digest", "")))
        for dest_id, g in (row.destinations or {}).items()
    }
    return PolicyState(
        version=row.version,
        mode=Mode(row.mode),
        sensitivity=Sensitivity(row.sensitivity),
        identifiers=Identifiers(row.identifiers),
        destinations=grants,
        standing={k: frozenset(v) for k, v in (row.standing or {}).items()},
        knowledge_excluded=frozenset(row.knowledge_excluded),
        excluded_since=since or {},
    )


def _destination(db: Session, destination_id: str) -> AIDestination | None:
    try:
        return db.get(AIDestination, uuid.UUID(destination_id))
    except ValueError:
        return None


def _environment_ok(db: Session, settings: Settings) -> bool:
    ws = db.get(Workspace, 1)
    return ws is not None and ws.environment == settings.environment.value


def snapshot(
    db: Session, settings: Settings, workload: Workload, destination_id: str, items: Sequence[Item]
) -> tuple[Snapshot, list[str | None], AIDestination | None, ProcessingPolicy | None]:
    loader = _Loader(db)
    resolved = [loader.resolve(i) for i in items]
    states = tuple(s for s, _ in resolved)
    hold_subjects: set[Subject] = set()
    source_subjects: set[Subject] = set()
    record_subjects: set[Subject] = set()
    for st in states:
        hold_subjects.update(st.hold_subjects)
        for b in st.bases:
            hold_subjects.update(b.lineage)
            record_subjects.add((b.kind, b.id))
            if b.questionnaire_id:
                source_subjects.add(("questionnaire", b.questionnaire_id))
            if b.batch_id:
                source_subjects.add(("import_batch", b.batch_id))
    holds = frozenset(s for s, h in _latest(db, ProcessingHold, hold_subjects).items() if h.active)
    source_auths = {
        s: SourceAuth(
            a.status == "authorized",
            frozenset(a.workloads) if a.workloads is not None else None,
        )
        for s, a in _latest(db, ProcessingSourceAuthorization, source_subjects).items()
    }
    record_auths = {
        s: RecordAuth(a.status == "authorized", a.content_digest, a.created_at)
        for s, a in _latest(db, ProcessingRecordAuthorization, record_subjects).items()
    }
    policy_row = current_policy(db)
    dest = _destination(db, destination_id)
    snap = Snapshot(
        workload=workload.value,
        destination_id=destination_id,
        environment_ok=_environment_ok(db, settings),
        policy=policy_state(policy_row, excluded_since(db, policy_row)),
        destination=DestinationState(str(dest.id), dest.status == "enabled", dest.config_digest)
        if dest
        else None,
        items=states,
        holds=holds,
        source_auths=source_auths,
        record_auths=record_auths,
    )
    return snap, [t for _, t in resolved], dest, policy_row


def known_identifiers(db: Session) -> tuple[str, ...]:
    rows = db.execute(select(Questionnaire.customer_name, Questionnaire.customer_ref)).all()
    return tuple(sorted({v for r in rows for v in r if v}))


def log_digest(value: str | None, settings: Settings) -> str | None:
    """Keyed digest for the decision log, so short values cannot be confirmed by guessing."""
    if value is None:
        return None
    key = hmac.new(settings.encryption_key.get_secret_value().encode(), b"sqp:decision-log:v1", "sha256")
    return hmac.new(key.digest(), value.encode(), hashlib.sha256).hexdigest()


def _log(
    db: Session,
    settings: Settings,
    decision: Decision,
    workload: Workload,
    destination_id: str,
    caller_ref: str | None,
    attempt: int,
    prompt: Prompt | None,
) -> uuid.UUID:
    try:
        dest_uuid: uuid.UUID | None = uuid.UUID(destination_id)
    except ValueError:
        dest_uuid = None
    row = ProcessingDecision(
        workload=workload.value,
        destination_id=dest_uuid,
        policy_version=decision.policy_version,
        outcome="allowed" if decision.allowed else "denied",
        reasons=[r.value for r in decision.reasons],
        items=[
            {
                "kind": i.kind,
                "id": i.id if i.kind != "derived" else log_digest(i.id, settings),
                "digest": log_digest(i.digest, settings),
                "reasons": [r.value for r in i.reasons],
            }
            for i in decision.items
        ],
        caller_ref=caller_ref,
        prompt_id=prompt.id if prompt else None,
        prompt_digest=prompt.digest if prompt else None,
        attempt=attempt,
        decided_at=utcnow(),
    )
    db.add(row)
    db.flush()
    return row.id


def authorize(
    db: Session,
    settings: Settings,
    *,
    workload: Workload | str,
    destination_id: str | uuid.UUID,
    items: Sequence[Item],
    prompt: Prompt,
    caller_ref: str | None = None,
    attempt: int = 1,
) -> Permit:
    """Decide, log and commit. Returns a permit, or raises `ProcessingDenied` after logging the denial.

    Uses and commits `db`: call it with a session of its own (the gateway opens one per attempt)."""
    wl = Workload(workload)  # an unknown workload is a programming error, not a decision
    if prompt.workload is not wl:
        raise ValueError("the prompt is registered for a different workload")
    if caller_ref is not None and not CALLER_REF.match(caller_ref):
        raise ValueError("caller_ref must be a short identifier (letters, digits, ':._/-')")
    dest_id = str(destination_id)
    snap, texts, dest, policy_row = snapshot(db, settings, wl, dest_id, items)
    decision = evaluate(snap)
    decision_id = _log(db, settings, decision, wl, dest_id, caller_ref, attempt, prompt)
    if not decision.allowed:
        db.commit()
        raise ProcessingDenied(decision_id, [r.value for r in decision.reasons], decision.items)
    if dest is None or policy_row is None or snap.policy is None:  # pragma: no cover - evaluate denies
        raise RuntimeError("inconsistent allowed decision")
    permitted = []
    for it, text in zip(decision.items, texts, strict=True):
        if text is None or it.digest is None or it.digest != digest(text):  # pragma: no cover
            raise RuntimeError("inconsistent allowed decision")
        permitted.append(PermittedItem(it.kind, it.id, it.digest, text))
    identifiers = snap.policy.identifiers
    permit = Permit(
        decision_id=decision_id,
        workload=wl,
        destination_id=dest_id,
        provider=dest.provider,
        model=dest.model,
        policy_version=policy_row.version,
        identifiers=identifiers,
        items=tuple(permitted),
        attempt=attempt,
        prompt=prompt,
        known_identifiers=known_identifiers(db) if identifiers is Identifiers.PSEUDONYMIZE else (),
        credential_ref=dest.credential_ref,
        _issuer=_ISSUER,
    )
    db.commit()
    _ISSUED.add(permit)
    return permit


def filter_eligible(
    db: Session,
    settings: Settings,
    *,
    workload: Workload | str,
    destination_id: str | uuid.UUID,
    items: Sequence[Item],
) -> list[tuple[Item, ItemDecision]]:
    """Per-item eligibility, for building an eligible subset (for example the eligible members of a
    mixed cluster). Not logged and grants nothing: sending still requires `authorize`, which re-checks
    and logs. Request-level failures make every item ineligible."""
    wl = Workload(workload)
    snap, _, _, _ = snapshot(db, settings, wl, str(destination_id), items)
    decision = evaluate(snap)
    request_level = [r for r in decision.reasons if r not in (Reason.ITEMS_INELIGIBLE, Reason.NO_ITEMS)]
    out = []
    for item, d in zip(items, decision.items, strict=True):
        if request_level:
            d = ItemDecision(d.kind, d.id, d.digest, tuple(request_level) + d.reasons)
        out.append((item, d))
    return out
