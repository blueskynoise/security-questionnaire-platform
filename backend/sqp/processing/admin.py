"""Administration of processing authorization (D27, docs/12 §6).

- Policy versions are append-only. Each records actor, previous and new version, timestamps and the
  expanding and restricting changes.
- Expansions need explicit confirmation. With dual approval on, they wait for a different approver.
- Restrictions (suspension, removals, holds, revocations) take effect immediately.
- Destination configuration is separate from authorization: changing it lapses the policy's
  authorization of that destination (the policy pins the configuration digest).

Every change records an audit event. Services raise `AdminError`; routes translate it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.core.events import record_event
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
from sqp.models._types import utcnow
from sqp.models.processing import HOLD_KINDS, RECORD_KINDS, STANDING_KINDS
from sqp.processing import credentials
from sqp.processing.boundary import EXTERNALLY_DISCLOSABLE, current_policy, record_digest
from sqp.processing.eligibility import (
    EXCLUDABLE,
    Identifiers,
    Mode,
    Sensitivity,
    Workload,
    left_out,
)


class AdminError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None):
        self.status, self.code, self.message, self.details = status, code, message, details or {}
        super().__init__(message)


@dataclass(frozen=True)
class PolicyInput:
    mode: Mode
    sensitivity: Sensitivity = Sensitivity.WITHHOLD_FLAGGED
    identifiers: Identifiers = Identifiers.PSEUDONYMIZE
    dual_approval: bool = False
    # {destination_id: [workloads]}. The configuration digest is pinned by the server, never supplied.
    destinations: dict[str, list[str]] | None = None
    note: str | None = None
    # {kind: [workloads]}. None keeps what the policy in force says.
    standing: dict[str, list[str]] | None = None
    # Approved statements left out of it, by who may see them. None keeps what the policy in force says.
    knowledge_excluded: list[str] | None = None


def config_digest(
    provider: str,
    model: str,
    region: str | None,
    retention: str | None,
    cred: str | None,
    status: str,
    revision: str = "",
) -> str:
    """Digest of one configuration revision. The policy pins it, so any change lapses authorization.

    `revision` is a fresh nonce for every saved change: returning to earlier values (re-enabling a
    disabled destination, restoring a previous model) is a new revision and needs a new, confirmed
    authorization rather than silently matching an old one."""
    body = {
        "revision": revision,
        "status": status,
        "provider": provider,
        "model": model,
        "region": region,
        "retention_terms": retention,
        "credential_ref": cred,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _audit(
    db: Session,
    type_: str,
    subject_type: str,
    subject_id: Any,
    actor: uuid.UUID | None,
    payload: dict[str, Any],
) -> None:
    record_event(
        db,
        type=type_,
        category="audit",
        subject_type=subject_type,
        subject_id=subject_id,
        idempotency_key=f"{type_}:{subject_id}:{uuid.uuid4()}",
        actor_type="user" if actor else "system",
        actor_id=actor,
        payload=payload,
    )


# --- Policy -------------------------------------------------------------------------------------------


def _values(row: ProcessingPolicy | None) -> dict[str, Any]:
    if row is None:  # no policy: processing disabled, nothing authorized
        return {
            "mode": Mode.DISABLED,
            "sensitivity": Sensitivity.WITHHOLD_FLAGGED,
            "identifiers": Identifiers.PSEUDONYMIZE,
            "dual_approval": False,
            "destinations": {},
            "standing": {},
            "knowledge_excluded": ["internal"],
        }
    return {
        "mode": Mode(row.mode),
        "sensitivity": Sensitivity(row.sensitivity),
        "identifiers": Identifiers(row.identifiers),
        "dual_approval": row.dual_approval,
        "destinations": row.destinations or {},
        "standing": row.standing or {},
        "knowledge_excluded": row.knowledge_excluded,
    }


def classify(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(expansions, restrictions) between two policy value sets, as content-free codes."""
    exp: list[str] = []
    res: list[str] = []
    # Only switching to disabled restricts. Moving between the two active modes changes which records are
    # eligible (explicit_records revives individual authorizations), so it counts as an expansion.
    if new["mode"] != old["mode"]:
        code = f"mode:{old['mode'].value}->{new['mode'].value}"
        (res if new["mode"] is Mode.DISABLED else exp).append(code)
    if new["sensitivity"] != old["sensitivity"]:
        (exp if new["sensitivity"] is Sensitivity.NOT_APPLIED else res).append(
            f"sensitivity:{new['sensitivity'].value}"
        )
    if new["identifiers"] != old["identifiers"]:
        (exp if new["identifiers"] is Identifiers.ORIGINAL else res).append(
            f"identifiers:{new['identifiers'].value}"
        )
    if new["dual_approval"] != old["dual_approval"]:
        (res if new["dual_approval"] else exp).append(f"dual_approval:{str(new['dual_approval']).lower()}")
    od, nd = old["destinations"], new["destinations"]
    for dest in sorted(set(od) | set(nd)):
        ow = set(od.get(dest, {}).get("workloads", []))
        nw = set(nd.get(dest, {}).get("workloads", []))
        for w in sorted(nw - ow):
            exp.append(f"destination:{dest}:+{w}")
        for w in sorted(ow - nw):
            res.append(f"destination:{dest}:-{w}")
        if (
            dest in od
            and dest in nd
            and nw
            and od[dest].get("config_digest") != nd[dest].get("config_digest")
        ):
            exp.append(f"destination:{dest}:configuration_reauthorized")
    for kind in STANDING_KINDS:
        before, after = set(old["standing"].get(kind, [])), set(new["standing"].get(kind, []))
        exp.extend(f"standing:{kind}:+{w}" for w in sorted(after - before))
        res.extend(f"standing:{kind}:-{w}" for w in sorted(before - after))
    out_before, out_after = set(old["knowledge_excluded"]), set(new["knowledge_excluded"])
    exp.extend(f"knowledge:+{c}" for c in sorted(out_before - out_after))
    res.extend(f"knowledge:-{c}" for c in sorted(out_after - out_before))
    return exp, res


def _resolve_standing(requested: dict[str, list[str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for kind, workloads in requested.items():
        if kind not in STANDING_KINDS:
            raise AdminError(422, "standing_kind", "Unknown kind of data.")
        try:
            wl = sorted({Workload(w).value for w in workloads})
        except ValueError as exc:
            raise AdminError(422, "workload_unknown", "Unknown workload.") from exc
        if wl:
            out[kind] = wl
    return out


def _next_version(db: Session) -> int:
    latest = db.scalar(select(ProcessingPolicy.version).order_by(ProcessingPolicy.version.desc()).limit(1))
    return (latest or 0) + 1


def _resolve_destinations(db: Session, requested: dict[str, list[str]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for dest_id, workloads in requested.items():
        try:
            dest = db.get(AIDestination, uuid.UUID(dest_id))
        except ValueError:
            dest = None
        if dest is None:
            raise AdminError(422, "destination_not_found", "A listed destination does not exist.")
        if dest.status != "enabled":
            raise AdminError(422, "destination_disabled", "A disabled destination cannot be authorized.")
        try:
            wl = sorted({Workload(w).value for w in workloads})
        except ValueError as exc:
            raise AdminError(422, "workload_unknown", "Unknown workload.") from exc
        if wl:
            out[str(dest.id)] = {"workloads": wl, "config_digest": dest.config_digest}
    return out


def _activate(db: Session, row: ProcessingPolicy, actor: uuid.UUID | None) -> None:
    row.status = "active"
    row.effective_at = utcnow()
    _audit(
        db,
        "processing.policy_changed",
        "processing_policy",
        row.version,
        actor,
        {
            "previous_version": row.previous_version,
            "new_version": row.version,
            "change": row.change,
            "mode": row.mode,
            "expansions": row.changes.get("expansions", []),
            "restrictions": row.changes.get("restrictions", []),
            "effective_at": row.effective_at.isoformat(),
            "approved_by": str(row.approved_by) if row.approved_by else None,
        },
    )


def propose_policy(
    db: Session, actor: uuid.UUID, body: PolicyInput, *, confirm_expansion: bool
) -> ProcessingPolicy:
    current = current_policy(db)
    old = _values(current)
    new: dict[str, Any] = {
        "mode": body.mode,
        "sensitivity": body.sensitivity,
        "identifiers": body.identifiers,
        "dual_approval": body.dual_approval,
        "destinations": _resolve_destinations(db, body.destinations or {}),
        "standing": old["standing"] if body.standing is None else _resolve_standing(body.standing),
        "knowledge_excluded": old["knowledge_excluded"]
        if body.knowledge_excluded is None
        else sorted(set(body.knowledge_excluded)),
    }
    if not set(new["knowledge_excluded"]) <= set(EXCLUDABLE):
        raise AdminError(422, "knowledge_excluded", "Only NDA and internal statements can be left out.")
    exp, res = classify(old, new)
    if exp and not confirm_expansion:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            "This change expands what may be sent to external AI providers. Confirm it explicitly.",
            {"expansions": exp, "restrictions": res},
        )
    change = (
        "initial"
        if current is None
        else ("mixed" if exp and res else "expansion" if exp else "restriction" if res else "unchanged")
    )
    row = ProcessingPolicy(
        version=_next_version(db),
        previous_version=current.version if current else None,
        status="pending",
        mode=new["mode"].value,
        sensitivity=new["sensitivity"].value,
        identifiers=new["identifiers"].value,
        dual_approval=new["dual_approval"],
        destinations=new["destinations"],
        standing=new["standing"],
        knowledge_excluded=new["knowledge_excluded"],
        change=change,
        changes={"expansions": exp, "restrictions": res},
        note=body.note,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    # Dual approval is governed by the policy in force: a pending expansion waits for a second person.
    if exp and old["dual_approval"]:
        _audit(
            db,
            "processing.policy_pending",
            "processing_policy",
            row.version,
            actor,
            {
                "previous_version": row.previous_version,
                "new_version": row.version,
                "expansions": exp,
                "restrictions": res,
            },
        )
    else:
        _activate(db, row, actor)
    return row


def approve_policy(db: Session, actor: uuid.UUID, version: int) -> ProcessingPolicy:
    row = db.get(ProcessingPolicy, version)
    if row is None or row.status != "pending":
        raise AdminError(
            404, "pending_policy_not_found", "That change to the AI settings is no longer waiting."
        )
    current = current_policy(db)
    if (current.version if current else None) != row.previous_version:
        row.status = "stale"
        _audit(
            db,
            "processing.policy_stale",
            "processing_policy",
            row.version,
            actor,
            {"new_version": row.version},
        )
        db.flush()
        raise AdminError(
            409, "policy_stale", "The AI settings changed in the meantime. Make this change again."
        )
    if row.created_by == actor:
        raise AdminError(403, "second_approver_required", "A different person must approve this change.")
    approver = db.get(Person, actor)
    granted = approver.processing_granted_at if approver else None
    if granted is None or granted >= row.created_at:
        raise AdminError(
            403,
            "approver_grant_too_recent",
            "The approver's processing grant must predate the proposed change.",
        )
    row.approved_by = actor
    _activate(db, row, actor)
    return row


def reject_policy(db: Session, actor: uuid.UUID, version: int) -> ProcessingPolicy:
    row = db.get(ProcessingPolicy, version)
    if row is None or row.status != "pending":
        raise AdminError(
            404, "pending_policy_not_found", "That change to the AI settings is no longer waiting."
        )
    row.status = "rejected"
    _audit(
        db,
        "processing.policy_rejected",
        "processing_policy",
        row.version,
        actor,
        {"new_version": row.version},
    )
    return row


def suspend(db: Session, actor: uuid.UUID, note: str | None) -> ProcessingPolicy:
    """Disable all external processing at once. Keeps the rest of the policy for later reinstatement."""
    current = current_policy(db)
    old = _values(current)
    new = {**old, "mode": Mode.DISABLED}
    exp, res = classify(old, new)
    row = ProcessingPolicy(
        version=_next_version(db),
        previous_version=current.version if current else None,
        status="pending",
        mode=Mode.DISABLED.value,
        sensitivity=old["sensitivity"].value,
        identifiers=old["identifiers"].value,
        dual_approval=old["dual_approval"],
        destinations=old["destinations"],
        standing=old["standing"],
        knowledge_excluded=old["knowledge_excluded"],
        change="restriction" if res else ("initial" if current is None else "unchanged"),
        changes={"expansions": exp, "restrictions": res, "suspension": True},
        note=note,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _activate(db, row, actor)
    _audit(db, "processing.suspended", "processing_policy", row.version, actor, {"new_version": row.version})
    return row


# --- Destinations -------------------------------------------------------------------------------------


def save_destination(
    db: Session,
    actor: uuid.UUID,
    *,
    destination_id: uuid.UUID | None,
    name: str,
    provider: str,
    model: str,
    region: str | None,
    retention_terms: str | None,
    credential_ref: str | None,
    status: str,
) -> AIDestination:
    if credential_ref is not None and not credentials.valid_ref(credential_ref):
        raise AdminError(
            422,
            "credential_ref",
            "Use env:ANTHROPIC_API_KEY or env:SQP_AI_KEY_<NAME>: the name of an environment variable "
            "set in the hosting platform. Never paste a key here.",
        )
    values = (provider, model, region, retention_terms, credential_ref, status)
    digest = config_digest(*values, revision=uuid.uuid4().hex)
    if destination_id is None:
        dest = AIDestination(
            name=name,
            provider=provider,
            model=model,
            region=region,
            retention_terms=retention_terms,
            credential_ref=credential_ref,
            status=status,
            config_digest=digest,
            created_by=actor,
        )
        db.add(dest)
    else:
        found = db.get(AIDestination, destination_id)
        if found is None:
            raise AdminError(404, "destination_not_found", "Destination not found.")
        dest = found
        old = (dest.provider, dest.model, dest.region, dest.retention_terms, dest.credential_ref, dest.status)
        if old == values:
            digest = dest.config_digest  # a rename, or a save without change, keeps the authorization
        dest.name, dest.provider, dest.model, dest.region = name, provider, model, region
        dest.retention_terms, dest.credential_ref, dest.status = retention_terms, credential_ref, status
        dest.config_digest, dest.updated_at = digest, utcnow()
    db.flush()
    _audit(
        db,
        "processing.destination_saved",
        "ai_destination",
        dest.id,
        actor,
        {
            "provider": provider,
            "model": model,
            "status": status,
            "config_digest": digest,
            "authorizes_nothing": True,
        },
    )
    return dest


# --- Sources, records, holds --------------------------------------------------------------------------

_SUBJECT_MODELS: dict[str, type] = {
    "import_batch": ImportBatch,
    "questionnaire": Questionnaire,
    "question": Question,
    "proposal": Proposal,
    "cluster": Cluster,
    "knowledge_item": KnowledgeItem,
    "knowledge_revision": KnowledgeRevision,
}


def _require_subject(db: Session, kind: str, subject_id: uuid.UUID) -> None:
    if kind == "answer_version":
        exists = db.get(AnswerVersion, subject_id) is not None
    else:
        model = _SUBJECT_MODELS.get(kind)
        exists = model is not None and db.get(model, subject_id) is not None
    if not exists:
        raise AdminError(404, "subject_not_found", "The record does not exist.")


def authorize_source(
    db: Session,
    actor: uuid.UUID,
    kind: str,
    subject_id: uuid.UUID,
    workloads: list[str] | None,
    reason: str | None,
    *,
    confirm: bool,
) -> ProcessingSourceAuthorization:
    if kind not in ("import_batch", "questionnaire"):
        raise AdminError(422, "subject_kind", "Choose an import or a questionnaire.")
    _require_subject(db, kind, subject_id)
    try:
        wl = sorted({Workload(w).value for w in workloads}) if workloads is not None else None
    except ValueError as exc:
        raise AdminError(422, "workload_unknown", "Unknown workload.") from exc
    if wl is not None and not wl:
        raise AdminError(422, "workloads_empty", "List at least one workload, or omit the list for all.")
    if not confirm:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            "Authorizing a source expands what may be sent to external AI providers. Confirm it.",
            {"expansions": [f"source:{kind}:{subject_id}"]},
        )
    row = ProcessingSourceAuthorization(
        subject_kind=kind,
        subject_id=subject_id,
        status="authorized",
        workloads=wl,
        reason=reason,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _audit(db, "processing.source_authorized", kind, subject_id, actor, {"workloads": wl})
    return row


def revoke_source(
    db: Session, actor: uuid.UUID, kind: str, subject_id: uuid.UUID, reason: str | None
) -> ProcessingSourceAuthorization:
    if kind not in ("import_batch", "questionnaire"):
        raise AdminError(422, "subject_kind", "Choose an import or a questionnaire.")
    _require_subject(db, kind, subject_id)
    row = ProcessingSourceAuthorization(
        subject_kind=kind,
        subject_id=subject_id,
        status="revoked",
        workloads=None,
        reason=reason,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _audit(db, "processing.source_revoked", kind, subject_id, actor, {})
    return row


def authorize_record(
    db: Session, actor: uuid.UUID, kind: str, subject_id: uuid.UUID, *, confirm: bool
) -> ProcessingRecordAuthorization:
    if kind not in RECORD_KINDS:
        raise AdminError(
            422,
            "subject_kind",
            "Records are questions, answer versions, questionnaires or knowledge revisions.",
        )
    current = record_digest(db, kind, subject_id)
    if current is None:
        raise AdminError(404, "subject_not_found", "The record does not exist.")
    if kind == "knowledge_revision":
        rev = db.get(KnowledgeRevision, subject_id)
        if rev is not None and left_out(rev.disclosure, frozenset()) is not None:
            raise AdminError(
                409, "statement_never_sent", "A restricted or undecided statement is never sent to AI."
            )
    if not confirm:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            "Authorizing a record expands what may be sent to external AI providers. Confirm it.",
            {"expansions": [f"record:{kind}:{subject_id}"]},
        )
    row = ProcessingRecordAuthorization(
        subject_kind=kind,
        subject_id=subject_id,
        content_digest=current,
        status="authorized",
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _audit(db, "processing.record_authorized", kind, subject_id, actor, {"content_digest": current})
    return row


def revoke_record(
    db: Session, actor: uuid.UUID, kind: str, subject_id: uuid.UUID
) -> ProcessingRecordAuthorization:
    if kind not in RECORD_KINDS:
        raise AdminError(
            422,
            "subject_kind",
            "Records are questions, answer versions, questionnaires or knowledge revisions.",
        )
    current = record_digest(db, kind, subject_id)
    if current is None:
        raise AdminError(404, "subject_not_found", "The record does not exist.")
    row = ProcessingRecordAuthorization(
        subject_kind=kind,
        subject_id=subject_id,
        content_digest=current,
        status="revoked",
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _audit(db, "processing.record_revoked", kind, subject_id, actor, {})
    return row


def set_hold(
    db: Session,
    actor: uuid.UUID,
    kind: str,
    subject_id: uuid.UUID,
    active: bool,
    reason: str | None,
    *,
    confirm: bool = False,
) -> ProcessingHold:
    if kind not in HOLD_KINDS:
        raise AdminError(422, "subject_kind", "Unsupported hold subject.")
    _require_subject(db, kind, subject_id)
    if not active and not confirm:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            "Releasing a hold expands what may be sent to external AI providers. Confirm it.",
            {"expansions": [f"hold_release:{kind}:{subject_id}"]},
        )
    row = ProcessingHold(
        subject_kind=kind,
        subject_id=subject_id,
        active=active,
        reason=reason,
        created_by=actor,
        created_at=utcnow(),
    )
    db.add(row)
    db.flush()
    _audit(db, "processing.hold_set" if active else "processing.hold_released", kind, subject_id, actor, {})
    return row


# --- Bulk authorization (M5) ----------------------------------------------------------------------------


def _latest_status(db: Session, model: type, kind: str, subject_id: uuid.UUID) -> Any:
    return db.scalar(
        select(model)
        .where(model.subject_kind == kind, model.subject_id == subject_id)  # type: ignore[attr-defined]
        .order_by(model.created_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    )


def knowledge_lineage_revisions(db: Session, item: KnowledgeItem, seen: set[uuid.UUID]) -> list[uuid.UUID]:
    """The revisions the boundary will require authorized when `item`'s approved revision is sent: its
    own, plus the latest revision of every item folded into it (recursively)."""
    from sqp.models import KnowledgeSource

    if item.id in seen:
        return []
    seen.add(item.id)
    out = [item.approved_revision_id or item.latest_revision_id]
    for src in db.scalars(
        select(KnowledgeSource).where(
            KnowledgeSource.item_id == item.id, KnowledgeSource.source_type == "knowledge_item"
        )
    ):
        folded = db.get(KnowledgeItem, src.source_id) if src.source_id else None
        if folded is not None and folded.latest_revision_id is not None:
            out.append(folded.latest_revision_id)
            out.extend(r for r in knowledge_lineage_revisions(db, folded, seen)[1:])
    return [r for r in out if r is not None]


def authorize_approved_knowledge(db: Session, actor: uuid.UUID, *, confirm: bool) -> dict[str, int]:
    """Authorize, for external processing, the approved revision of every currently approved knowledge
    item that answers may use and the policy does not leave out, and the statements folded into it.
    Each authorization is pinned to the statement's digest, so a later revision needs authorizing
    again. Holds and the policy still apply."""
    items = list(db.scalars(select(KnowledgeItem).where(KnowledgeItem.status == "approved")))
    classes = set(EXTERNALLY_DISCLOSABLE) - set(_values(current_policy(db))["knowledge_excluded"])
    wanted: list[uuid.UUID] = []
    skipped = 0
    for it in items:
        approved = db.get(KnowledgeRevision, it.approved_revision_id) if it.approved_revision_id else None
        if approved is None or approved.disclosure not in classes:
            skipped += 1  # internal, restricted or undecided statements are authorized one by one, if ever
            continue
        for rid in knowledge_lineage_revisions(db, it, set()):
            rev = db.get(KnowledgeRevision, rid)
            if rev is not None and rev.disclosure in classes:
                wanted.append(rid)
    wanted = list(dict.fromkeys(wanted))
    todo = []
    for rid in wanted:
        current = record_digest(db, "knowledge_revision", rid)
        latest = _latest_status(db, ProcessingRecordAuthorization, "knowledge_revision", rid)
        if latest is not None and latest.status == "authorized" and latest.content_digest == current:
            continue
        if latest is not None and latest.status == "revoked":
            continue  # a deliberate revocation is never undone by a bulk action
        todo.append(rid)
    if todo and not confirm:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            f"This authorizes {len(todo)} approved statements to be sent to the AI provider. Confirm it.",
            {"count": len(todo)},
        )
    for rid in todo:
        authorize_record(db, actor, "knowledge_revision", rid, confirm=True)
    return {
        "authorized": len(todo),
        "already": len(wanted) - len(todo),
        "items": len(items),
        "not_externally_disclosable": skipped,
    }


def authorize_all_sources(
    db: Session, actor: uuid.UUID, kind: str, workloads: list[str] | None, *, confirm: bool
) -> dict[str, int]:
    """Authorize every import batch (historical corpus) or every live questionnaire that is not already
    authorized. Revoked sources stay revoked."""
    if kind == "import_batch":
        ids = list(db.scalars(select(ImportBatch.id)))
    elif kind == "questionnaire":
        ids = list(db.scalars(select(Questionnaire.id).where(Questionnaire.origin == "live")))
    else:
        raise AdminError(422, "subject_kind", "Choose an import or a questionnaire.")
    todo = []
    for sid in ids:
        latest = _latest_status(db, ProcessingSourceAuthorization, kind, sid)
        if latest is None:
            todo.append(sid)
    if todo and not confirm:
        raise AdminError(
            409,
            "expansion_requires_confirmation",
            f"This authorizes {len(todo)} sources for external AI processing. Confirm it.",
            {"count": len(todo)},
        )
    for sid in todo:
        authorize_source(db, actor, kind, sid, workloads, "bulk authorization", confirm=True)
    return {"authorized": len(todo), "already": len(ids) - len(todo)}
