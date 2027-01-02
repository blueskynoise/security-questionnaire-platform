"""AI setup as one person thinks of it: a connection, what the AI helps with, and what it may read.

This is a layer over `processing.admin`, not a second authorization system. Turning a purpose on writes
one policy version that pins the connection, authorizes the purpose's workload, and records a standing
authorization for the kinds of data the purpose reads. Everything else stays as it is: expansions are
confirmed, dual approval applies, revocations and holds win, and every request is still decided by
`boundary.authorize`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sqp.knowledge.eligibility import can_view
from sqp.models import (
    AIDestination,
    AnswerVersion,
    Cluster,
    ImportBatch,
    KnowledgeItem,
    KnowledgeRevision,
    Person,
    ProcessingHold,
    ProcessingPolicy,
    ProcessingRecordAuthorization,
    ProcessingSourceAuthorization,
    Proposal,
    Question,
    Questionnaire,
)
from sqp.processing import admin
from sqp.processing.admin import AdminError, PolicyInput
from sqp.processing.boundary import current_policy, digest, excluded_since
from sqp.processing.eligibility import Identifiers, Mode, Sensitivity, is_exception, left_out


@dataclass(frozen=True)
class Purpose:
    workload: str
    # Kinds of data the purpose reads, or whose origin it depends on.
    reads: tuple[str, ...]


PURPOSES: dict[str, Purpose] = {
    # A statement written from past answers counts as coming from those imports (D27: derived content
    # never gains rights), so answering depends on the imports too although their text is not sent.
    "answers": Purpose("generation", ("knowledge", "questionnaire", "import_batch")),
    "library": Purpose("normalization", ("import_batch",)),
}
ACCESS_KINDS = ("import_batch", "questionnaire", "knowledge_item")


def primary_destination(db: Session, policy: ProcessingPolicy | None = None) -> AIDestination | None:
    """The connection the simple setup works on: the one in use, else the oldest enabled one."""
    policy = policy or current_policy(db)
    grants = (policy.destinations or {}) if policy else {}
    rows = list(db.scalars(select(AIDestination).order_by(AIDestination.created_at)))
    used = {p.workload for p in PURPOSES.values()}
    for d in rows:
        if d.status == "enabled" and used & set((grants.get(str(d.id)) or {}).get("workloads", [])):
            return d
    return next((d for d in rows if d.status == "enabled"), rows[0] if rows else None)


def serving(db: Session, policy: ProcessingPolicy | None) -> dict[str, AIDestination]:
    """The connection each purpose that is on uses. A purpose is on when its workload is authorized for an
    enabled connection as that is configured now. It is usually one connection for everything."""
    if policy is None or policy.mode == Mode.DISABLED.value:
        return {}
    out: dict[str, AIDestination] = {}
    for dest_id, grant in (policy.destinations or {}).items():
        dest = db.get(AIDestination, uuid.UUID(dest_id))
        if dest is None or dest.status != "enabled" or str(grant.get("config_digest")) != dest.config_digest:
            continue
        for name, p in PURPOSES.items():
            if p.workload in grant.get("workloads", []):
                out.setdefault(name, dest)
    return out


def purposes_on(db: Session, policy: ProcessingPolicy | None) -> dict[str, bool]:
    return {name: name in serving(db, policy) for name in PURPOSES}


def one_by_one(policy: ProcessingPolicy | None, on: dict[str, bool]) -> dict[str, bool]:
    """Purposes that are on but read only what somebody allowed item by item, which is how every workspace
    was set up before a purpose covered what is added later. Left alone, they stop finding anything new."""
    standing = (policy.standing or {}) if policy else {}
    one = policy is not None and policy.mode != Mode.AUTHORIZED_SOURCES.value
    return {
        k: on.get(k, False) and (one or any(p.workload not in standing.get(kind, []) for kind in p.reads))
        for k, p in PURPOSES.items()
    }


def _who(provider: str, model: str) -> str:
    return (
        f"{model} at {provider.capitalize()}" if provider != "deterministic" else "the built-in test provider"
    )


def describe(
    provider: str,
    model: str,
    on: dict[str, bool],
    limit_usd: float | None,
    *,
    elsewhere: Mapping[str, AIDestination] | None = None,
    single: Mapping[str, bool] | None = None,
    excluded: Collection[str] = ("internal",),
    sensitivity: Sensitivity = Sensitivity.WITHHOLD_FLAGGED,
    identifiers: Identifiers = Identifiers.PSEUDONYMIZE,
) -> list[str]:
    """What confirming will allow, in the words the person confirms. It describes the policy that will
    apply, including what was chosen in Advanced, never just the usual one."""
    by = {k: _who(d.provider, d.model) for k, d in (elsewhere or {}).items()}
    who = _who(provider, model)
    alone = {k for k, v in (single or {}).items() if v and on.get(k)}  # only what was allowed one by one
    out = []
    if on.get("answers"):
        nda = "except those for customers under NDA" if "nda" in excluded else "also those under NDA"
        statements = (
            f"approved statements that someone allowed one by one, {nda}."
            if "answers" in alone
            else f"every approved statement that answers may use, {nda}, whether it was written here or from "
            "past answers."
        )
        out.append(
            f"To draft answers, {by.get('answers', who)} may read: the question, which customer asks it, and "
            f"{statements} Saying that a statement may be shared with customers does not decide this. This "
            "setting does."
        )
    if on.get("library"):
        imports = "the imports that someone allowed one by one" if "library" in alone else "every import"
        out.append(
            f"To build the answer library, {by.get('library', who)} may read: past questions and answers "
            f"from {imports}."
        )
    if out:
        names = (
            "Names of customers are replaced before anything is sent."
            if identifiers is Identifiers.PSEUDONYMIZE
            else "Names of customers are sent as they are, as chosen in Advanced."
        )
        kinds = "Internal-only and restricted" if "internal" in excluded else "Restricted"
        flagged = sensitivity is Sensitivity.WITHHOLD_FLAGGED
        general = {k for k, v in on.items() if v} - alone
        later = (
            "This covers what you add later too."
            if not alone
            else "What is added later is not covered."
            if not general
            else "What you add later is covered for drafting answers only."
            if "answers" in general
            else "What you add later is covered for building the answer library only."
        )
        out.append(
            f"{later} {names} {kinds} statements, answers a person restricted, "
            f"{'answers flagged as sensitive, ' if flagged else ''}and anything you stop are never sent."
        )
        if not flagged:
            out.append("Answers that were only flagged as sensitive are sent, as chosen in Advanced.")
        out.append("Nothing is approved by AI. Every draft and every suggested statement waits for a person.")
        if provider != "deterministic" and limit_usd is not None:
            out.append(
                f"Use is limited to an estimated ${limit_usd:,.2f} a month."
                if limit_usd > 0
                else "A spending limit of $0 stops every paid request until it is removed."
            )
    return out


@dataclass(frozen=True)
class SetupInput:
    provider: str
    model: str
    credential_ref: str | None
    answers: bool
    library: bool
    # Whether approved statements for customers under NDA are included. None keeps the current choice.
    include_nda: bool | None = None
    # What the person was shown when asked to confirm, as `apply` gave it out. Confirming counts only for
    # that: if anything about it changed since, a connection included, the question is asked again.
    shown: str | None = None


def leaves_out(policy: ProcessingPolicy | None) -> list[str]:
    return list(policy.knowledge_excluded) if policy is not None else ["internal"]


def apply(
    db: Session,
    actor: uuid.UUID,
    body: SetupInput,
    *,
    confirm: bool,
    may_change_connection: bool,
    limit_usd: float | None,
) -> ProcessingPolicy | None:
    policy = current_policy(db)
    dest = primary_destination(db, policy)
    used = serving(db, policy)
    was = {name: name in used for name in PURPOSES}
    on = {"answers": body.answers, "library": body.library}
    ref = None if body.provider == "deterministic" else body.credential_ref
    changed = dest is None or (dest.provider, dest.model, dest.credential_ref, dest.status) != (
        body.provider,
        body.model,
        ref,
        "enabled",
    )
    if changed:
        if not may_change_connection:
            raise AdminError(
                403, "connection_admin_only", "Only an administrator can change the AI connection."
            )
        dest = admin.save_destination(
            db,
            actor,
            destination_id=dest.id if dest else None,
            name=dest.name if dest else _free_name(db, body.provider),
            provider=body.provider,
            model=body.model,
            region=dest.region if dest else None,
            retention_terms=dest.retention_terms if dest else None,
            credential_ref=ref,
            status="enabled",
        )
    assert dest is not None
    excluded = set(leaves_out(policy))
    if body.include_nda is not None:
        (excluded.discard if body.include_nda else excluded.add)("nda")
    same = excluded == set(leaves_out(policy))
    if not changed and same and on == was and not any(one_by_one(policy, on).values()):
        return policy
    if not any(on.values()) and not any(was.values()) and policy is None and same:
        return None  # a connection on its own authorizes nothing and needs no policy
    simple = {p.workload for p in PURPOSES.values()}
    # A purpose that stays on keeps the connection it has, unless the connection is what was changed.
    kept = {k: d for k, d in used.items() if on[k] and not changed and d.id != dest.id}
    wanted = {PURPOSES[k].workload for k, v in on.items() if v and k not in kept}
    grants: dict[str, set[str]] = {}
    for dest_id, g in ((policy.destinations or {}) if policy else {}).items():
        other = db.get(AIDestination, uuid.UUID(dest_id))
        if other is None or other.status != "enabled" or dest_id == str(dest.id):
            continue
        if str(g.get("config_digest")) == other.config_digest:
            # One connection per purpose, and none for a purpose that is off.
            stays = {PURPOSES[k].workload for k, d in kept.items() if str(d.id) == dest_id}
            grants[dest_id] = (set(g.get("workloads", [])) - simple) | stays
    current = (((policy.destinations or {}) if policy else {}).get(str(dest.id)) or {}).get("workloads", [])
    grants[str(dest.id)] = (set(current) - simple) | wanted
    # Only turning a purpose off, or leaving statements out, leaves alone how the rest is allowed, so that it
    # needs no confirmation and no second person, and works at once.
    less = policy is not None and not changed and (on != was or not same)
    less = less and excluded >= set(leaves_out(policy)) and all(was[k] for k in on if on[k])
    standing = {k: set(v) for k, v in ((policy.standing or {}) if policy else {}).items()}
    for name, purpose in PURPOSES.items():
        for kind in purpose.reads:
            cell = standing.setdefault(kind, set())
            if not on[name]:
                cell.discard(purpose.workload)
            elif not less:
                cell.add(purpose.workload)
    active = any(grants.values())
    mode = Mode(policy.mode) if policy is not None and less else Mode.AUTHORIZED_SOURCES
    sensitivity = Sensitivity(policy.sensitivity) if policy else Sensitivity.WITHHOLD_FLAGGED
    identifiers = Identifiers(policy.identifiers) if policy else Identifiers.PSEUDONYMIZE
    summary = describe(
        body.provider,
        body.model,
        on,
        limit_usd,
        elsewhere=kept,
        excluded=excluded,
        sensitivity=sensitivity,
        identifiers=identifiers,
    )
    reached = [
        [d.provider, d.model, d.credential_ref, d.region, *sorted(v)]
        for k, v in grants.items()
        if v and (d := db.get(AIDestination, uuid.UUID(k))) is not None
    ]
    covers = {k: sorted(v) for k, v in standing.items()}
    asked = [policy.version if policy else 0, summary, sorted(reached, key=str), covers, sorted(excluded)]
    shown = digest(json.dumps(asked, sort_keys=True))
    moved_on = confirm and body.shown is not None and body.shown != shown
    try:
        return admin.propose_policy(
            db,
            actor,
            PolicyInput(
                mode=mode if active else Mode.DISABLED,
                sensitivity=sensitivity,
                identifiers=identifiers,
                dual_approval=policy.dual_approval if policy else False,
                destinations={k: sorted(v) for k, v in grants.items() if v},
                standing=covers,
                knowledge_excluded=sorted(excluded),
                note="Changed in AI settings",
            ),
            confirm_expansion=confirm and not moved_on,
        )
    except AdminError as exc:
        if exc.code == "expansion_requires_confirmation":
            exc.details = {**exc.details, "summary": summary, "shown": shown, "changed": moved_on}
        raise


def describe_policy(db: Session, row: ProcessingPolicy, limit_usd: float | None) -> list[str]:
    """What a policy that waits for a second person would allow, in the words the first one confirmed."""
    used = serving(db, row)
    main = primary_destination(db, row)
    if main is None:
        return []
    on = {name: name in used for name in PURPOSES}
    now = current_policy(db)
    ends = now is not None and now.dual_approval and not row.dual_approval
    said = describe(
        main.provider,
        main.model,
        on,
        limit_usd,
        elsewhere=used,
        single=one_by_one(row, on),
        excluded=row.knowledge_excluded,
        sensitivity=Sensitivity(row.sensitivity),
        identifiers=Identifiers(row.identifiers),
    )
    return [*said, *(["After this, changes like this one no longer need a second person."] if ends else [])]


def _free_name(db: Session, provider: str) -> str:
    base = "Test provider" if provider == "deterministic" else provider.capitalize()
    names = set(db.scalars(select(AIDestination.name)))
    return next(n for n in (base, *(f"{base} {i}" for i in range(2, 1000))) if n not in names)


# --- What the AI may read, by name ---------------------------------------------------------------------


def _latest_by_subject(db: Session, model: Any, kind: str) -> dict[uuid.UUID, Any]:
    rows = db.scalars(select(model).where(model.subject_kind == kind).order_by(model.seq))
    return {r.subject_id: r for r in rows}  # ascending: the latest row wins


def _latest_one(db: Session, model: Any, kind: str, subject_id: uuid.UUID) -> Any:
    return db.scalar(
        select(model)
        .where(model.subject_kind == kind, model.subject_id == subject_id)
        .order_by(model.seq.desc())
        .limit(1)
    )


def _statement_rule(db: Session, policy: ProcessingPolicy | None, rev: KnowledgeRevision, rec: Any) -> str:
    """Why AI may, or may not, read a statement in force: the policy's answer for its kind, or a decision
    about this one. Stops and holds are looked at separately and always win."""
    if left_out(rev.disclosure, frozenset()) is not None:
        return "restricted" if rev.disclosure == "restricted" else "undecided"
    covers = (
        policy is not None
        and policy.mode == Mode.AUTHORIZED_SOURCES.value
        and "generation" in (policy.standing or {}).get("knowledge", [])
    )
    itself = rec is not None and rec.status == "authorized" and rec.content_digest == digest(rev.statement)
    if itself and is_exception(rev.disclosure, rec.created_at, excluded_since(db, policy)):
        return "allowed_itself"
    if left_out(rev.disclosure, frozenset(leaves_out(policy))) is not None:
        return rev.disclosure
    return "policy" if covers else "one_by_one"


def _reads(
    policy: ProcessingPolicy | None, kind: str, row: ProcessingSourceAuthorization | None
) -> dict[str, bool]:
    standing = set(((policy.standing or {}) if policy else {}).get(kind, []))
    explicit = row is not None and row.status == "authorized"
    if policy is not None and policy.mode == Mode.EXPLICIT_RECORDS.value:
        standing, explicit = set(), False  # only single records count: see `allow`
    out = {}
    for name, p in PURPOSES.items():
        if kind in p.reads:
            out[name] = p.workload in standing or (
                explicit and (row.workloads is None or p.workload in row.workloads)  # type: ignore[union-attr]
            )
    return out


def _entry(
    kind: str,
    subject_id: uuid.UUID,
    title: str,
    detail: str,
    *,
    hold: ProcessingHold | None,
    stopped: Any,
    reads: dict[str, bool],
    people: dict[uuid.UUID, str],
) -> dict[str, Any]:
    held = hold is not None and hold.active
    by = hold if held else stopped
    state = "stopped" if by is not None else "allowed" if any(reads.values()) else "not_included"
    return {
        "kind": kind,
        "id": str(subject_id),
        "title": title,
        "detail": detail,
        "state": state,
        "reads": reads if state == "allowed" else dict.fromkeys(reads, False),
        "reason": getattr(by, "reason", None),
        "changed_at": getattr(by, "created_at", None),
        "changed_by": people.get(by.created_by) if by is not None and by.created_by else None,
    }


def _revoked(row: Any) -> Any:
    return row if row is not None and row.status == "revoked" else None


def access(db: Session, *, restricted: bool, limit: int = 200) -> dict[str, Any]:
    """Everything the AI may read or has been kept from, named the way people name it."""
    policy = current_policy(db)
    people = {p.id: p.display_name for p in db.scalars(select(Person))}
    holds = {k: _latest_by_subject(db, ProcessingHold, k) for k in ACCESS_KINDS}
    sources = {
        k: _latest_by_subject(db, ProcessingSourceAuthorization, k) for k in ("import_batch", "questionnaire")
    }

    def source(kind: str, sid: uuid.UUID, title: str, detail: str) -> dict[str, Any]:
        row = sources[kind].get(sid)
        return _entry(
            kind,
            sid,
            title,
            detail,
            hold=holds[kind].get(sid),
            stopped=_revoked(row),
            reads=_reads(policy, kind, row),
            people=people,
        )

    counts = {
        b: (int(files), int(answers))
        for b, files, answers in db.execute(
            select(
                Questionnaire.batch_id, func.count(func.distinct(Questionnaire.id)), func.count(Question.id)
            )
            .outerjoin(Question, Question.questionnaire_id == Questionnaire.id)
            .where(Questionnaire.batch_id.is_not(None))
            .group_by(Questionnaire.batch_id)
        )
    }
    imports = []
    for b in db.scalars(select(ImportBatch).order_by(ImportBatch.created_at.desc()).limit(limit)):
        files, answers = counts.get(b.id, (0, 0))
        imports.append(source("import_batch", b.id, b.label, f"{files} files, {answers:,} questions"))
    live = select(Questionnaire).where(Questionnaire.origin == "live")
    questionnaires = [
        source("questionnaire", q.id, q.title, " · ".join(x for x in (q.display_id, q.customer_name) if x))
        for q in db.scalars(live.order_by(Questionnaire.created_at.desc()).limit(limit))
    ]
    return {
        "imports": imports,
        "questionnaires": questionnaires,
        "questionnaires_total": db.scalar(select(func.count()).select_from(live.subquery())) or 0,
        "statements": _statements(db, holds["knowledge_item"], people, restricted),
        "other_holds": _other_holds(db, people),
    }


def _statements(
    db: Session,
    holds: dict[uuid.UUID, ProcessingHold],
    people: dict[uuid.UUID, str],
    restricted: bool,
) -> dict[str, Any]:
    records = _latest_by_subject(db, ProcessingRecordAuthorization, "knowledge_revision")
    approved = db.execute(
        select(KnowledgeItem, KnowledgeRevision)
        .join(KnowledgeRevision, KnowledgeRevision.id == KnowledgeItem.approved_revision_id)
        .where(KnowledgeItem.status == "approved")
    ).all()
    stopped = []
    for item, rev in approved:
        hold = holds.get(item.id)
        revoked = _revoked(records.get(rev.id))
        if (hold is not None and hold.active) or revoked is not None:
            # The rule of the library: a statement is hidden when any current wording of it is restricted.
            latest = db.get(KnowledgeRevision, item.latest_revision_id) if item.latest_revision_id else None
            hidden = not all(can_view(r.disclosure, restricted) for r in (rev, latest) if r is not None)
            stopped.append(
                _entry(
                    "knowledge_item",
                    item.id,
                    "A restricted statement" if hidden else rev.statement,
                    "" if hidden else item.display_id,
                    hold=hold,
                    stopped=revoked,
                    reads={"answers": False},
                    people=people,
                )
            )
    return {"approved": len(approved), "stopped": stopped}


def _other_holds(db: Session, people: dict[uuid.UUID, str]) -> list[dict[str, Any]]:
    """Holds on single records, set from the record itself or through the API."""
    names: dict[str, tuple[type, str]] = {
        "question": (Question, "Question"),
        "answer_version": (AnswerVersion, "Answer"),
        "proposal": (Proposal, "Suggested statement"),
        "cluster": (Cluster, "Group of past answers"),
    }
    out = []
    for kind, (model, label) in names.items():
        for sid, hold in _latest_by_subject(db, ProcessingHold, kind).items():
            if not hold.active:
                continue
            row = db.get(model, sid)
            shown = getattr(row, "display_id", None) or "(deleted)"
            title = f"{label} {shown}"
            out.append(_entry(kind, sid, title, "", hold=hold, stopped=None, reads={}, people=people))
    return out


def stop(db: Session, actor: uuid.UUID, kind: str, subject_id: uuid.UUID, reason: str | None) -> None:
    """Keep the AI from reading something, now and for everything derived from it."""
    if kind in ("import_batch", "questionnaire"):
        admin.revoke_source(db, actor, kind, subject_id, reason)
    elif kind == "knowledge_item":
        admin.set_hold(db, actor, kind, subject_id, True, reason)
    else:
        raise AdminError(422, "subject_kind", "This kind of record can't be stopped here.")


def allow(db: Session, actor: uuid.UUID, kind: str, subject_id: uuid.UUID, *, confirm: bool) -> None:
    """Let the AI read something again (or for the first time, when no general permission covers it)."""
    if kind not in (*ACCESS_KINDS, "question", "answer_version", "proposal", "cluster"):
        raise AdminError(422, "subject_kind", "This kind of record can't be allowed here.")
    if not confirm:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            "This lets the AI read it, for everything AI is turned on for.",
            {"expansions": [f"allow:{kind}:{subject_id}"]},
        )
    hold = _latest_one(db, ProcessingHold, kind, subject_id)
    if hold is not None and hold.active:
        admin.set_hold(db, actor, kind, subject_id, False, None, confirm=True)
    if kind in ("import_batch", "questionnaire"):
        row = _latest_one(db, ProcessingSourceAuthorization, kind, subject_id)
        policy = current_policy(db)
        # Undoing a stop is always possible.
        stopped = (row is not None and row.status == "revoked") or (hold is not None and hold.active)
        if policy is not None and policy.mode == Mode.EXPLICIT_RECORDS.value and not stopped:
            raise AdminError(
                409,
                "single_records_only",
                "This workspace lets AI read single records only. Choose another permission in Settings, AI, "
                "Advanced to allow whole questionnaires and imports.",
            )
        reads = _reads(policy, kind, row)
        if row is None or row.status == "revoked" or not all(reads.values()):
            admin.authorize_source(db, actor, kind, subject_id, None, "allowed in AI settings", confirm=True)
    elif kind == "knowledge_item":
        item = db.get(KnowledgeItem, subject_id)
        rev = (
            db.get(KnowledgeRevision, item.approved_revision_id)
            if item and item.approved_revision_id
            else None
        )
        if rev is not None:
            rec = _latest_one(db, ProcessingRecordAuthorization, "knowledge_revision", rev.id)
            rule = _statement_rule(db, current_policy(db), rev, rec)
            if rule in ("restricted", "undecided"):
                raise AdminError(
                    409, "statement_never_sent", "A restricted or undecided statement is never sent to AI."
                )
            # An exception to the policy is made for this wording only; a new wording is asked about again.
            if _revoked(rec) is not None or rule not in ("policy", "allowed_itself"):
                admin.authorize_record(db, actor, "knowledge_revision", rev.id, confirm=True)


def access_one(db: Session, kind: str, subject_id: uuid.UUID) -> dict[str, Any]:
    """The state of one import, questionnaire or statement, for a control shown beside it."""
    policy = current_policy(db)
    people = {p.id: p.display_name for p in db.scalars(select(Person))}
    hold = _latest_one(db, ProcessingHold, kind, subject_id)
    rule = None
    if kind == "knowledge_item":
        item = db.get(KnowledgeItem, subject_id)
        revision_id = item.approved_revision_id if item else None
        rev = db.get(KnowledgeRevision, revision_id) if revision_id else None
        rec = (
            _latest_one(db, ProcessingRecordAuthorization, "knowledge_revision", revision_id)
            if revision_id
            else None
        )
        rule = _statement_rule(db, policy, rev, rec) if rev is not None else "not_approved"
        stopped, reads = _revoked(rec), {"answers": rule in ("policy", "allowed_itself")}
    elif kind in ("import_batch", "questionnaire"):
        row = _latest_one(db, ProcessingSourceAuthorization, kind, subject_id)
        stopped, reads = _revoked(row), _reads(policy, kind, row)
    else:
        raise AdminError(422, "subject_kind", "Unknown kind of record.")
    out = _entry(kind, subject_id, "", "", hold=hold, stopped=stopped, reads=reads, people=people)
    out["ai_on"] = policy is not None and policy.mode != Mode.DISABLED.value
    out["rule"] = rule
    return out
