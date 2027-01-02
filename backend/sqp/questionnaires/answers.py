"""Answering and review: versions, approvals (single and bulk), reopen, N/A and restricted, completion.

Concurrency: answer saves carry the version they were based on; status actions carry the question's
`revision`. A stale token returns 409 with the current state so the client can show the merge view.
Approval records a persistence decision. The default, `archive_only`, creates nothing and no
maintenance obligation; any other value creates a knowledge *draft*, never approved knowledge (M4).
Answers may cite approved knowledge; citations are re-checked for eligibility at approval.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import object_session

from sqp.knowledge import citations
from sqp.models import AnswerApproval, AnswerVersion, Question, Questionnaire
from sqp.models._types import utcnow
from sqp.models.questionnaires import RESOLVED_STATUSES
from sqp.questionnaires.common import Ctx, ServiceError, conflict, not_found

CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAX_TEXT = 100_000
DEFAULT_PERSISTENCE = "archive_only"


def version_out(v: AnswerVersion | None) -> dict[str, Any] | None:
    if v is None:
        return None
    return {
        "id": str(v.id),
        "version": v.version,
        "choice": v.choice,
        "text": v.text,
        "origin": v.origin,
        "author_id": str(v.author_id) if v.author_id else None,
        "parent_version_id": str(v.parent_version_id) if v.parent_version_id else None,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }


def question_out(q: Question, current: AnswerVersion | None) -> dict[str, Any]:
    return {
        "id": str(q.id),
        "display_id": q.display_id,
        "ordinal": q.ordinal,
        "section": q.section,
        "text": q.text,
        "guidance": q.guidance,
        "vendor_question_id": q.vendor_question_id,
        "constraints": q.constraints,
        "slots": sorted(q.targets.keys()),
        "status": q.status,
        "revision": q.revision,
        "is_follow_up": q.is_follow_up,
        "current": version_out(current),
        "approved_version_id": str(q.approved_answer_version_id) if q.approved_answer_version_id else None,
        **_citations(q, current),
    }


def _citations(q: Question, current: AnswerVersion | None) -> dict[str, Any]:
    db = object_session(q)
    out = citations.describe(db, current) if db is not None else {"citations": [], "disposition": None}
    if out["disposition"] is None:
        out["disposition"] = (
            "not_applicable"
            if q.status == "not_applicable"
            else "restricted"
            if q.status == "restricted"
            else "answered_manually"
            if current is not None and q.status in ("drafted", "in_review", "approved")
            else None
        )
    return out


def _allowed(q: Question) -> tuple[list[str] | None, str]:
    cfg = (q.constraints or {}).get("choice") or {}
    return cfg.get("allowed_values"), cfg.get("match") or "exact"


def normalize_choice(q: Question, choice: str | None) -> str | None:
    """Use the template's exact spelling when the mapping allows case-insensitive matching (11 §4.4)."""
    if choice is None or choice == "":
        return None
    allowed, match = _allowed(q)
    if allowed and match == "case_insensitive":
        for a in allowed:
            if a.strip().lower() == choice.strip().lower():
                return a
    return choice


def validate_values(q: Question, choice: str | None, text: str) -> list[dict[str, Any]]:
    """Immediate checks shared with export validation (V3, V12). Empty list means valid."""
    issues: list[dict[str, Any]] = []
    allowed, match = _allowed(q)
    if choice is not None and allowed:
        ok = (
            choice in allowed
            if match == "exact"
            else choice.strip().lower() in {a.strip().lower() for a in allowed}
        )
        if not ok:
            issues.append(
                {"check": "V3", "slot": "choice", "message": "Choice is not one of the allowed values"}
            )
    choice_cfg = (q.constraints or {}).get("choice") or {}
    if choice is not None and choice_cfg.get("max_length") and len(choice) > choice_cfg["max_length"]:
        issues.append(
            {"check": "V3", "slot": "choice", "message": f"Longer than {choice_cfg['max_length']} characters"}
        )
    text_cfg = (q.constraints or {}).get("text") or {}
    if text_cfg.get("max_length") and len(text) > text_cfg["max_length"]:
        issues.append(
            {
                "check": "V3",
                "slot": "text",
                "message": f"Longer than {text_cfg['max_length']} characters ({len(text)})",
            }
        )
    for slot, value in (("choice", choice or ""), ("text", text)):
        if CONTROL_RE.search(value):
            issues.append({"check": "V12", "slot": slot, "message": "Contains control characters"})
    return issues


def missing_choice(q: Question, choice: str | None) -> bool:
    """A written response column with a fixed set of values needs one of them (review M2, 11 §5.4 V2)."""
    allowed, _ = _allowed(q)
    return "choice" in (q.targets or {}) and bool(allowed) and not (choice or "").strip()


def _question(ctx: Ctx, question_id: uuid.UUID, *, lock: bool = True) -> tuple[Question, Questionnaire]:
    """Locks the questionnaire (shared) before the question: the same order as bulk approval and
    completion, so completing can't race a reopen or save (review L4) and no lock cycle is possible."""
    qn_id = ctx.db.scalar(select(Question.questionnaire_id).where(Question.id == question_id))
    if qn_id is None:
        raise not_found("Question")
    qn = (
        ctx.db.scalars(
            select(Questionnaire).where(Questionnaire.id == qn_id).with_for_update(read=True)
        ).one()
        if lock
        else ctx.db.get(Questionnaire, qn_id)
    )
    assert qn is not None
    if qn.origin != "live":  # historical answers are read-only history, never live work
        raise not_found("Question")
    q = ctx.db.get(Question, question_id, with_for_update=lock, populate_existing=lock)
    assert q is not None
    return q, qn


def _require_open(qn: Questionnaire) -> None:
    if qn.status != "open":
        raise conflict(
            "questionnaire_not_open", "This questionnaire is completed. Reopen it to make changes."
        )


def _current(ctx: Ctx, q: Question) -> AnswerVersion | None:
    return ctx.db.get(AnswerVersion, q.current_answer_version_id) if q.current_answer_version_id else None


def _stale(ctx: Ctx, q: Question, message: str) -> ServiceError:
    return conflict("stale", message, {"question": question_out(q, _current(ctx, q))})


def _touch(q: Question) -> None:
    q.revision += 1
    q.updated_at = utcnow()


def _new_version(
    ctx: Ctx,
    q: Question,
    parent: AnswerVersion | None,
    choice: str | None,
    text: str,
    origin: str = "manual",
    carry: bool = True,
) -> AnswerVersion:
    number = (
        ctx.db.scalar(select(func.max(AnswerVersion.version)).where(AnswerVersion.question_id == q.id)) or 0
    ) + 1
    v = AnswerVersion(
        question_id=q.id,
        version=number,
        parent_version_id=parent.id if parent else None,
        choice=choice,
        text=text,
        origin=origin,
        author_id=ctx.principal.person_id,
    )
    ctx.db.add(v)
    ctx.db.flush()
    if carry:
        citations.carry(ctx.db, parent, v)
    return v


def save_answer(
    ctx: Ctx, question_id: uuid.UUID, base_version_id: uuid.UUID | None, choice: str | None, text: str
) -> dict[str, Any]:
    q, qn = _question(ctx, question_id)
    _require_open(qn)
    if q.current_answer_version_id != base_version_id:
        raise _stale(ctx, q, "Someone else changed this answer. Review their version before saving yours.")
    if q.status in RESOLVED_STATUSES:
        raise conflict(
            "question_resolved",
            "This question is approved or closed. Reopen it to edit.",
            {"status": q.status},
        )
    if len(text) > MAX_TEXT:
        raise ServiceError(422, "text_too_long", f"Answers are limited to {MAX_TEXT} characters.")
    choice = normalize_choice(q, choice)
    current = _current(ctx, q)
    if (
        current is not None
        and current.choice == choice
        and current.text == text
        and current.origin != "prefilled"
    ):
        return {
            "question": question_out(q, current),
            "validation": validate_values(q, choice, text),
            "saved": False,
        }
    # Editing a generated draft keeps that lineage visible (and measurable: unedited vs edited drafts).
    edited_ai = current is not None and current.origin in ("ai_draft", "ai_draft_edited")
    v = _new_version(ctx, q, current, choice, text, origin="ai_draft_edited" if edited_ai else "manual")
    q.current_answer_version_id = v.id
    q.status = "drafted"
    _touch(q)
    ctx.event(
        "answer.version_created",
        "question",
        q.id,
        key=f"answer.version_created:{v.id}",
        correlation_id=qn.id,
        payload={
            "answer_version_id": str(v.id),
            "version": v.version,
            "origin": v.origin,
            "parent_version_id": str(current.id) if current else None,
            "parent_origin": current.origin if current else None,
            "choice_changed": (current.choice if current else None) != choice,
            "text_changed": (current.text if current else "") != text,
            "text_length": len(text),
        },
    )
    return {"question": question_out(q, v), "validation": validate_values(q, choice, text), "saved": True}


def _cited_eligible(ctx: Ctx, qn: Questionnaire, version: AnswerVersion) -> list[tuple[str, str, str]]:
    """Every knowledge revision the answer cites must still be eligible for *this* questionnaire now
    (it may have been suspended, superseded, gone stale or lost a grant since it was inserted)."""
    from sqp.knowledge import retrieval
    from sqp.knowledge.eligibility import Eligibility

    rows = citations.for_version(ctx.db, version.id)
    if not rows:
        return []
    checked = retrieval.recheck(ctx.db, ctx.principal, qn.id, [rev.id for _, rev, _ in rows])
    problems = [
        {"display_id": item.display_id, "reasons": [x.value for x in res.reasons], "labels": res.labels}
        for _, rev, item in rows
        if isinstance(res := checked[rev.id], Eligibility)
    ]
    if problems:
        raise conflict(
            "citation_ineligible",
            "Cited knowledge is no longer eligible for this questionnaire. Remove or replace it.",
            {"citations": problems},
        )
    return [(str(item.id), str(rev.id), item.display_id) for _, rev, item in rows]


def _approve_one(
    ctx: Ctx,
    q: Question,
    qn: Questionnaire,
    version_id: uuid.UUID,
    *,
    bulk: bool,
    persistence: str = DEFAULT_PERSISTENCE,
    target_item_id: uuid.UUID | None = None,
    target_base_revision_id: uuid.UUID | None = None,
) -> AnswerVersion:
    if q.status in RESOLVED_STATUSES:
        raise conflict(
            "question_resolved", "This question is already approved or closed.", {"status": q.status}
        )
    if q.current_answer_version_id != version_id:
        raise _stale(ctx, q, "The answer changed since you looked at it. Review the current version.")
    current = _current(ctx, q)
    if current is None or (current.choice is None and not current.text.strip()):
        raise ServiceError(422, "nothing_to_approve", "Write an answer first.")
    problems = validate_values(q, current.choice, current.text)
    if problems:
        raise ServiceError(422, "answer_invalid", problems[0]["message"], {"issues": problems})
    if missing_choice(q, current.choice):
        raise ServiceError(422, "choice_required", "Pick one of the allowed responses before approving.")
    approved_existing = current.origin == "prefilled"
    if approved_existing:
        # Keeping a template-provided response is an explicit approval of an identical copy (11 §4.6).
        current = _new_version(ctx, q, current, current.choice, current.text)
        q.current_answer_version_id = current.id
    cited = _cited_eligible(ctx, qn, current)
    current.persistence_decision = persistence
    approval = AnswerApproval(
        answer_version_id=current.id, approver_id=ctx.principal.person_id, decision="approved", bulk=bulk
    )
    ctx.db.add(approval)
    ctx.db.flush()
    q.status = "approved"
    q.approved_answer_version_id = current.id
    _touch(q)
    ctx.event(
        "answer.approved",
        "question",
        q.id,
        key=f"answer.approved:{current.id}:{approval.id}",
        correlation_id=qn.id,
        payload={
            "answer_version_id": str(current.id),
            "approval_id": str(approval.id),
            "bulk": bulk,
            "first_pass": None,  # no AI draft exists in M2; observed only once drafts exist
            "approved_existing": approved_existing,
            "origin": current.origin,
            "has_choice": current.choice is not None,
            "citations": len({c[0] for c in cited}),
            "disposition": citations.describe(ctx.db, current)["disposition"],
        },
    )
    # knowledge.used: emitted when a citing live answer is approved, never on retrieval (06 §2).
    for item_id, revision_id, _ in cited:
        ctx.event(
            "knowledge.used",
            "knowledge_item",
            item_id,
            key=f"knowledge.used:{item_id}:{current.id}",
            correlation_id=qn.id,
            payload={
                "item_id": item_id,
                "revision_id": revision_id,
                "answer_version_id": str(current.id),
                "question_id": str(q.id),
            },
        )
    ctx.event(
        "answer.persistence_decided",
        "question",
        q.id,
        key=f"answer.persistence_decided:{current.id}:{approval.id}",
        correlation_id=qn.id,
        payload={
            "answer_version_id": str(current.id),
            "decision": persistence,
            "default": persistence == DEFAULT_PERSISTENCE,
        },
    )
    if persistence != DEFAULT_PERSISTENCE:
        from sqp.knowledge import service as knowledge

        knowledge.persist_answer(ctx, current, persistence, target_item_id, target_base_revision_id)
    return current


def approve(
    ctx: Ctx,
    question_id: uuid.UUID,
    version_id: uuid.UUID,
    persistence: str = DEFAULT_PERSISTENCE,
    target_item_id: uuid.UUID | None = None,
    target_base_revision_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    q, qn = _question(ctx, question_id)
    _require_open(qn)
    v = _approve_one(
        ctx,
        q,
        qn,
        version_id,
        bulk=False,
        persistence=persistence,
        target_item_id=target_item_id,
        target_base_revision_id=target_base_revision_id,
    )
    return {"question": question_out(q, v)}


def insert_knowledge(
    ctx: Ctx,
    question_id: uuid.UUID,
    base_version_id: uuid.UUID | None,
    revision_ids: list[uuid.UUID],
    mode: str = "append",
) -> dict[str, Any]:
    """Manual composition: add approved, eligible statements to an answer, with citations. Only
    statements `retrieval.recheck` issues as eligible for this questionnaire can be inserted."""
    from sqp.core.authz import Action, can
    from sqp.knowledge import retrieval
    from sqp.knowledge.eligibility import Eligibility
    from sqp.models import AnswerCitation

    if not can(ctx.principal, Action.ANSWER_EDIT):  # the worker path has no route guard
        raise ServiceError(403, "forbidden", "You can no longer edit answers.")
    q, qn = _question(ctx, question_id)
    _require_open(qn)
    if q.current_answer_version_id != base_version_id:
        raise _stale(ctx, q, "Someone else changed this answer. Review their version before inserting.")
    if q.status in RESOLVED_STATUSES:
        raise conflict("question_resolved", "Reopen the question to edit it.", {"status": q.status})
    if not revision_ids or len(revision_ids) > 20:
        raise ServiceError(422, "invalid_selection", "Pick between 1 and 20 statements.")
    checked = retrieval.recheck(ctx.db, ctx.principal, qn.id, revision_ids)
    refused = [str(rid) for rid, res in checked.items() if isinstance(res, Eligibility)]
    if refused:
        raise conflict(
            "knowledge_ineligible",
            "Some statements are not eligible for this questionnaire.",
            {
                "revisions": [
                    {"revision_id": rid, "labels": res.labels}
                    for rid, res in ((str(k), v) for k, v in checked.items())
                    if isinstance(res, Eligibility)
                ]
            },
        )
    statements = [res for res in checked.values() if not isinstance(res, Eligibility)]
    current = _current(ctx, q)
    added = "\n\n".join(s.statement for s in statements)
    text = (
        added
        if mode == "replace" or current is None or not current.text.strip()
        else f"{current.text.rstrip()}\n\n{added}"
    )
    if len(text) > MAX_TEXT:
        raise ServiceError(422, "text_too_long", f"Answers are limited to {MAX_TEXT} characters.")
    choice = current.choice if current is not None else None
    v = _new_version(ctx, q, current, choice, text, origin="knowledge_insert")
    have = {c.knowledge_revision_id for c, _, _ in citations.for_version(ctx.db, v.id)}
    for st in statements:
        if st.revision_id not in have:
            ctx.db.add(
                AnswerCitation(
                    answer_version_id=v.id, knowledge_item_id=st.item_id, knowledge_revision_id=st.revision_id
                )
            )
    ctx.db.flush()
    q.current_answer_version_id = v.id
    q.status = "drafted"
    _touch(q)
    ctx.event(
        "answer.version_created",
        "question",
        q.id,
        key=f"answer.version_created:{v.id}",
        correlation_id=qn.id,
        payload={
            "answer_version_id": str(v.id),
            "version": v.version,
            "origin": v.origin,
            "parent_version_id": str(current.id) if current else None,
            "parent_origin": current.origin if current else None,
            "citation_ids": [str(s.revision_id) for s in statements],
            "text_length": len(text),
        },
    )
    return {"question": question_out(q, v), "validation": validate_values(q, choice, text), "saved": True}


def bulk_approve(ctx: Ctx, questionnaire_id: uuid.UUID, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Approve many in one transaction. Items that cannot be approved are reported, not forced."""
    qn = ctx.db.get(Questionnaire, questionnaire_id, with_for_update=True)
    if qn is None:
        raise not_found("Questionnaire")
    _require_open(qn)
    ids = [uuid.UUID(str(i["question_id"])) for i in items]
    questions = {
        q.id: q
        for q in ctx.db.scalars(
            select(Question)
            .where(Question.id.in_(ids), Question.questionnaire_id == qn.id)
            .order_by(Question.id)
            .with_for_update()
        )
    }
    approved, skipped = [], []
    for item in items:
        qid = uuid.UUID(str(item["question_id"]))
        q = questions.get(qid)
        if q is None:
            skipped.append({"question_id": str(qid), "code": "not_found"})
            continue
        try:
            with ctx.db.begin_nested():
                v = _approve_one(ctx, q, qn, uuid.UUID(str(item["version_id"])), bulk=True)
        except ServiceError as exc:
            ctx.db.refresh(q)
            skipped.append(
                {
                    "question_id": str(qid),
                    "display_id": q.display_id,
                    "code": exc.code,
                    "message": exc.message,
                }
            )
            continue
        approved.append(question_out(q, v))
    return {"approved": approved, "skipped": skipped}


def reopen(ctx: Ctx, question_id: uuid.UUID, revision: int) -> dict[str, Any]:
    q, qn = _question(ctx, question_id)
    _require_open(qn)
    if q.revision != revision:
        raise _stale(ctx, q, "This question changed since you looked at it.")
    if q.status not in RESOLVED_STATUSES:
        raise conflict("not_resolved", "Only approved, N/A or restricted questions can be reopened.")
    from_status = q.status
    if from_status == "approved" and q.approved_answer_version_id:
        ctx.db.add(
            AnswerApproval(
                answer_version_id=q.approved_answer_version_id,
                approver_id=ctx.principal.person_id,
                decision="reopened",
            )
        )
    q.approved_answer_version_id = None
    current = _current(ctx, q)
    q.status = "drafted" if current is not None and current.origin != "prefilled" else "open"
    _touch(q)
    ctx.event(
        "answer.reopened",
        "question",
        q.id,
        correlation_id=qn.id,
        payload={"from_status": from_status, "revision": q.revision},
    )
    return {"question": question_out(q, current)}


def mark(ctx: Ctx, question_id: uuid.UUID, status: str, revision: int) -> dict[str, Any]:
    if status not in ("not_applicable", "restricted"):
        raise ServiceError(422, "invalid_status", "Status must be not_applicable or restricted.")
    q, qn = _question(ctx, question_id)
    _require_open(qn)
    if q.revision != revision:
        raise _stale(ctx, q, "This question changed since you looked at it.")
    if q.status in RESOLVED_STATUSES:
        raise conflict("question_resolved", "Reopen the question first.", {"status": q.status})
    q.status = status
    _touch(q)
    ctx.event(
        "question.marked_na" if status == "not_applicable" else "question.marked_restricted",
        "question",
        q.id,
        correlation_id=qn.id,
        payload={"revision": q.revision},
    )
    return {"question": question_out(q, _current(ctx, q))}


def complete(ctx: Ctx, questionnaire_id: uuid.UUID) -> dict[str, Any]:
    qn = ctx.db.get(Questionnaire, questionnaire_id, with_for_update=True)
    if qn is None:
        raise not_found("Questionnaire")
    _require_open(qn)
    unresolved = ctx.db.scalar(
        select(func.count())
        .select_from(Question)
        .where(Question.questionnaire_id == qn.id, Question.status.not_in(RESOLVED_STATUSES))
    )
    if unresolved:
        raise conflict(
            "unresolved_questions",
            f"{unresolved} questions are not resolved yet.",
            {"unresolved": unresolved},
        )
    first = qn.completed_at is None
    qn.status, qn.completed_at, qn.updated_at = "completed", qn.completed_at or utcnow(), utcnow()
    total = ctx.db.scalar(
        select(func.count()).select_from(Question).where(Question.questionnaire_id == qn.id)
    )
    ctx.event(
        "questionnaire.completed",
        "questionnaire",
        qn.id,
        correlation_id=qn.id,
        payload={"question_count": total, "first_completion": first},
    )
    return {"status": qn.status, "completed_at": qn.completed_at.isoformat()}


def reopen_questionnaire(ctx: Ctx, questionnaire_id: uuid.UUID) -> dict[str, Any]:
    qn = ctx.db.get(Questionnaire, questionnaire_id, with_for_update=True)
    if qn is None:
        raise not_found("Questionnaire")
    if qn.status != "completed":
        raise conflict("not_completed", "Only a completed questionnaire can be reopened.")
    qn.status, qn.updated_at = "open", utcnow()
    ctx.event("questionnaire.reopened", "questionnaire", qn.id, correlation_id=qn.id, payload={})
    return {"status": qn.status}


def create_manual(ctx: Ctx, body: dict[str, Any]) -> Questionnaire:
    from sqp.questionnaires.common import next_display_ids
    from sqp.questionnaires.imports import _parse_dt

    qn = Questionnaire(
        display_id=next_display_ids(ctx.db, "questionnaire_display_seq", "QN", 1)[0],
        origin="live",
        title=body["title"].strip()[:300],
        customer_name=body.get("customer_name") or None,
        due_at=_parse_dt(body.get("due_at")),
        received_at=_parse_dt(body.get("received_at")),
        created_by=ctx.principal.person_id,
    )
    ctx.db.add(qn)
    ctx.db.flush()
    ctx.event(
        "questionnaire.created",
        "questionnaire",
        qn.id,
        key=f"questionnaire.created:{qn.id}",
        correlation_id=qn.id,
        payload={
            "origin": "live",
            "source": "manual",
            "question_count": 0,
            "prefilled_count": 0,
            "received_at": qn.received_at.isoformat() if qn.received_at else None,
        },
    )
    return qn


MAX_BULK_QUESTIONS = 2000


def add_questions(
    ctx: Ctx, questionnaire_id: uuid.UUID, items: list[dict[str, Any]], *, is_follow_up: bool
) -> list[Question]:
    """Add questions by hand, in the order given (one, or a pasted list). All or none."""
    from sqp.questionnaires.common import next_display_ids

    qn = ctx.db.get(Questionnaire, questionnaire_id, with_for_update=True)
    if qn is None:
        raise not_found("Questionnaire")
    _require_open(qn)
    if qn.source_document_id is not None and not is_follow_up:
        raise conflict(
            "imported_questionnaire",
            "Questions of an imported questionnaire come from its template. Add follow-ups instead.",
        )
    if any(not i["text"].strip() for i in items):
        raise ServiceError(422, "empty_question", "A question needs text.")
    last = ctx.db.scalar(select(func.max(Question.ordinal)).where(Question.questionnaire_id == qn.id))
    # Follow-ups on an imported questionnaire sort after every source record.
    start = max((last if last is not None else -1) + 1, 0 if qn.source_document_id is None else 1_000_000)
    ids = next_display_ids(ctx.db, "question_display_seq", "Q", len(items))
    added = [
        Question(
            display_id=display_id,
            questionnaire_id=qn.id,
            ordinal=start + n,
            section=(item.get("section") or "").strip() or None,
            vendor_question_id=(item.get("vendor_question_id") or "").strip() or None,
            text=item["text"].strip(),
            is_follow_up=is_follow_up,
            constraints={},
            targets={},
        )
        for n, (display_id, item) in enumerate(zip(ids, items, strict=True))
    ]
    ctx.db.add_all(added)
    ctx.db.flush()
    for q in added:
        ctx.event(
            "question.added",
            "question",
            q.id,
            key=f"question.added:{q.id}",
            correlation_id=qn.id,
            payload={"is_follow_up": is_follow_up},
        )
    return added


def mark_many(
    ctx: Ctx, questionnaire_id: uuid.UUID, status: str, items: list[dict[str, Any]]
) -> dict[str, Any]:
    """Mark many questions not applicable or restricted. Each follows the single-question rules; one that
    changed or is already resolved is reported, never forced."""
    qn = ctx.db.get(Questionnaire, questionnaire_id, with_for_update=True)
    if qn is None:
        raise not_found("Questionnaire")
    _require_open(qn)
    ids = {uuid.UUID(str(i["question_id"])) for i in items}
    known = {
        i: d
        for i, d in ctx.db.execute(
            select(Question.id, Question.display_id).where(
                Question.id.in_(ids), Question.questionnaire_id == qn.id
            )
        )
    }
    changed, skipped = [], []
    for item in items:
        qid = uuid.UUID(str(item["question_id"]))
        if qid not in known:
            skipped.append({"question_id": str(qid), "code": "not_found"})
            continue
        try:
            with ctx.db.begin_nested():
                changed.append(mark(ctx, qid, status, int(item["revision"]))["question"])
        except ServiceError as exc:
            skipped.append(
                {
                    "question_id": str(qid),
                    "display_id": known[qid],
                    "code": exc.code,
                    "message": exc.message,
                }
            )
    return {"changed": changed, "skipped": skipped}


def save_generated(
    ctx: Ctx,
    question_id: uuid.UUID,
    base_version_id: uuid.UUID | None,
    choice: str | None,
    text: str,
    revision_ids: list[uuid.UUID],
    *,
    run_id: uuid.UUID,
) -> dict[str, Any]:
    """Store a generated draft as a new answer version (origin `ai_draft`), citing the statements it was
    generated from. Same concurrency rule as a manual save: it applies only on top of `base_version_id`,
    so it can never silently replace an answer someone wrote or changed meanwhile. It is never approved
    here. Earlier citations are not carried: the draft cites exactly what it was generated from, after
    rechecking those statements are still eligible for this questionnaire."""
    from sqp.knowledge import retrieval
    from sqp.knowledge.eligibility import Eligibility
    from sqp.models import AnswerCitation

    q, qn = _question(ctx, question_id)
    _require_open(qn)
    if q.current_answer_version_id != base_version_id:
        raise _stale(ctx, q, "The answer changed after this draft was generated. Review it before replacing.")
    if q.status in RESOLVED_STATUSES:
        raise conflict("question_resolved", "Reopen the question to edit it.", {"status": q.status})
    if not text.strip() or len(text) > MAX_TEXT:
        raise ServiceError(422, "invalid_text", "The generated answer is empty or too long.")
    checked = retrieval.recheck(ctx.db, ctx.principal, qn.id, revision_ids) if revision_ids else {}
    refused = [str(k) for k, v in checked.items() if isinstance(v, Eligibility)]
    if refused:
        raise conflict(
            "knowledge_ineligible",
            "Some statements this draft relies on are no longer eligible for this questionnaire.",
            {"revisions": refused},
        )
    if not checked:
        raise conflict("uncited", "A generated draft must cite the knowledge it relies on.")
    choice = normalize_choice(q, choice)
    current = _current(ctx, q)
    v = _new_version(ctx, q, current, choice, text, origin="ai_draft", carry=False)
    for st in checked.values():
        assert not isinstance(st, Eligibility)
        ctx.db.add(
            AnswerCitation(
                answer_version_id=v.id, knowledge_item_id=st.item_id, knowledge_revision_id=st.revision_id
            )
        )
    ctx.db.flush()
    q.current_answer_version_id = v.id
    q.status = "drafted"
    _touch(q)
    ctx.event(
        "answer.version_created",
        "question",
        q.id,
        key=f"answer.version_created:{v.id}",
        correlation_id=qn.id,
        payload={
            "answer_version_id": str(v.id),
            "version": v.version,
            "origin": v.origin,
            "parent_version_id": str(current.id) if current else None,
            "parent_origin": current.origin if current else None,
            "citation_ids": [str(r) for r in checked],
            "generation_run_id": str(run_id),
            "text_length": len(text),
        },
    )
    return {"question": question_out(q, v), "validation": validate_values(q, choice, text), "saved": True}
