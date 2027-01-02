"""Generating one question's draft: interpret → retrieve → sufficiency → model → validate → store.

1. Interpret (deterministic): the retrieval query is the question text with common questionnaire
   boilerplate removed. No model call.
2. Retrieve: `retrieval.for_questionnaire`. Lexical by default; by meaning, with a local embedding
   model, when semantic retrieval is enabled (D5). Only approved knowledge eligible for this
   questionnaire is returned; history is never used.
3. Sufficiency, first pass (deterministic): nothing eligible → unresolved, without any model call.
   (With semantic retrieval every eligible statement is a candidate, so this applies only when the
   questionnaire has no eligible knowledge at all; the model judges sufficiency otherwise.)
4. Model: the question, who is asking (the questionnaire's customer, when it may be sent) and the
   eligible statements, through the D27 gateway (authorization, usage limits). Statements the
   processing policy does not allow to be sent are left out and counted (`withheld`); they never
   block the others. The model may still say the statements are insufficient, partial, conflicting or
   ambiguous, or that the question rests on a false premise.
5. Validate (deterministic, `validate.check`) and recheck every cited statement's eligibility right
   before storing. A draft that breaks a rule is a failed draft, not missing knowledge.
6. Store: a new `ai_draft` answer version only when the question has no answer yet; otherwise a
   suggestion beside the existing answer that a person may choose to apply. Never approved here.
"""

from __future__ import annotations

import re
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sqp.ai.budget import BudgetExceeded, ai_settings
from sqp.ai.gateway import AIGateway, Cancelled, ProviderUnavailable
from sqp.ai.providers.base import ProviderError
from sqp.auth.sessions import principal_of
from sqp.config import Settings
from sqp.core.authz import Action, Principal, can
from sqp.generation import validate
from sqp.generation.prompts import ANSWER_PROMPT
from sqp.knowledge import retrieval, semantic
from sqp.models import GenerationResult, GenerationRun, Question, Questionnaire
from sqp.models._types import utcnow
from sqp.models.questionnaires import RESOLVED_STATUSES
from sqp.processing.boundary import Item, Metadata, ProcessingDenied, Ref, filter_eligible
from sqp.processing.eligibility import Workload
from sqp.processing.identifiers import pseudonym
from sqp.questionnaires import answers
from sqp.questionnaires.common import Ctx, ServiceError

MAX_STATEMENTS = 8
# With semantic retrieval: eight by meaning and two by word overlap (retrieval.LEXICAL_SHARE).
MAX_STATEMENTS_SEMANTIC = 10
# An ineligible statement is worth mentioning only when it matches at least this well, per method. On the
# C1 set no similarity separates answerable from unanswerable questions, so this bounds noise; it does
# not establish that the statement would have answered.
RELATED_SCORE = {"semantic": 0.6, "lexical": 0.1}
_BOILERPLATE = re.compile(
    r"^\s*(please\s+(describe|explain|confirm|provide|state|indicate)|describe|explain|confirm|"
    r"can you|could you|do you|does your (company|organization|organisation))\b[\s:,]*",
    re.I,
)


class StopRun(Exception):
    """Every remaining question would fail the same way (budget, credentials, provider unavailable)."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass
class Outcome:
    outcome: str
    reason: str | None = None
    explanation: str | None = None
    flags: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


def interpret(q: Question) -> str:
    """The retrieval query: the question text without leading boilerplate (deterministic)."""
    text = _BOILERPLATE.sub("", q.text).strip() or q.text
    return text[:1000]


def current_requester(db: Session, person_id: uuid.UUID) -> Principal:
    """Re-read before every question and before every save: deactivation stops the run, and so does losing
    the right to generate or to edit answers (a demotion mid-run)."""
    principal = principal_of(db, person_id)
    if principal is None:
        raise StopRun("requester_inactive")
    if not (can(principal, Action.AI_GENERATE) and can(principal, Action.ANSWER_EDIT)):
        raise StopRun("requester_not_authorized")
    return principal


@dataclass(frozen=True)
class Locked:
    """Matching knowledge that may not be used for this questionnaire: how much, why, and whether some
    of it matches the question better than anything usable does."""

    count: int
    labels: list[str]
    closer: int
    closer_labels: list[str]


def _locked(r: retrieval.Retrieval) -> Locked:
    """Results are readable by anyone who can read the questionnaire, so restricted statements are left
    out entirely: their existence is not disclosed to readers without restricted access."""
    method = r.discovery.method if r.discovery else "lexical"
    floor = RELATED_SCORE.get(method, 0.0)
    shown = [c for c in r.ineligible if c.disclosure != "restricted" and c.score >= floor]
    best = max((s.score for s in r.eligible), default=0.0)
    closer = [c for c in shown if c.score > best]

    def labels(cs: list[retrieval.Candidate]) -> list[str]:
        n: Counter[str] = Counter(label for c in cs for label in c.eligibility.labels[:2])
        return [lbl for lbl, _ in n.most_common(3)]

    return Locked(len(shown), labels(shown), len(closer), labels(closer))


def _locked_sentence(n: int, labels: list[str], closest: bool = False) -> str:
    why = "; ".join(labels) if labels else "not eligible here"
    noun = (
        ("closer match exists" if closest else "related statement exists")
        if n == 1
        else ("closer matches exist" if closest else "related statements exist")
    )
    return f"{n} {noun} but cannot be used for this questionnaire ({why})."


def _sendable(
    db: Session, settings: Settings, destination_id: str, qn: Questionnaire, question: Ref, found: list[Item]
) -> tuple[list[Item], int]:
    """(items to request, statements left out because the processing policy does not allow them).

    One statement that may not be sent must not block a draft from the others. This only narrows: the
    gateway decides the request again, logs it, and refuses it whole if anything changed. When the
    question itself, or every statement, may not be sent, the full request goes to the gateway so that
    the refusal is decided and logged there with its reasons."""
    who: list[Item] = [Metadata(qn.id, "customer_name")] if (qn.customer_name or "").strip() else []
    everything: list[Item] = [question, *who, *found]
    decided = filter_eligible(
        db, settings, workload=Workload.GENERATION, destination_id=destination_id, items=everything
    )
    ok = [item for item, d in decided if d.eligible]
    statements = [i for i in ok if i in found]
    if question not in ok or not statements:
        return [question, *found], 0
    return ok, len(found) - len(statements)


def _not_permitted(reasons: list[str]) -> str:
    if "excluded_by_policy" in reasons:
        why = "The statements that match are for customers under NDA, and AI settings leave those out."
    elif "held" in reasons or "source_revoked" in reasons or "record_revoked" in reasons:
        why = "Someone stopped AI from reading this question, or the statements that match it."
    else:
        why = "AI may not read this question, or the statements that match it."
    return f"{why} Answer it yourself, or ask someone who manages AI settings."


def generate_question(
    sessions: sessionmaker[Session],
    settings: Settings,
    gateway: AIGateway,
    run_id: uuid.UUID,
    result_id: uuid.UUID,
) -> Outcome:
    started = time.monotonic()
    with sessions() as db:
        run = db.get(GenerationRun, run_id)
        res = db.get(GenerationResult, result_id)
        assert run is not None and res is not None
        q = db.get(Question, res.question_id)
        qn = db.get(Questionnaire, run.questionnaire_id)
        assert q is not None and qn is not None
        requester, destination_id = run.requested_by, str(run.destination_id)
        principal = current_requester(db, requester)
        if qn.status != "open":
            return Outcome("skipped", "questionnaire_closed", "The questionnaire is not open.")
        if q.status in RESOLVED_STATUSES:
            return Outcome("skipped", "question_resolved", "The question is already resolved.")
        cfg = ai_settings(db)
        try:
            ranker = semantic.ranker(settings)
            found = retrieval.for_questionnaire(
                db,
                principal,
                qn.id,
                query=interpret(q),
                asked=q.text,
                limit=MAX_STATEMENTS_SEMANTIC if ranker else MAX_STATEMENTS,
                include_ineligible=True,
                ranker=ranker,
            )
        except retrieval.RetrievalDenied as exc:
            raise StopRun("requester_not_authorized") from exc
        locked = _locked(found)
        disc = found.discovery
        retrieval_info = {
            "method": disc.method if disc else "lexical",
            "eligible": len(found.eligible),
            "ineligible": locked.count,
            "ineligible_reasons": locked.labels,
            "closer_ineligible": locked.closer,
            "closer_ineligible_reasons": locked.closer_labels,
            "candidates": disc.candidates if disc else None,
            "eligible_total": disc.eligible_total if disc else None,
            "ranking_limit_applied": disc.ranking_limit_applied if disc else None,
            "discovery_complete": disc.complete if disc else None,
        }
        considered = [s.revision_id for s in found.eligible]
        offered = {str(s.revision_id): s.statement for s in found.eligible}
        names = {
            pseudonym(v, settings.encryption_key.get_secret_value().encode()): v
            for v in (qn.customer_name, qn.customer_ref)
            if v and len(v.strip()) >= 3
        }
        base_version_id = q.current_answer_version_id
        question_id, questionnaire_id = q.id, qn.id
        allowed = ((q.constraints or {}).get("choice") or {}).get("allowed_values")
        has_choice = "choice" in (q.targets or {}) or bool(allowed)
        items: list[Item] = []
        withheld = 0
        if found.eligible:
            statements: list[Item] = [s.content_item() for s in found.eligible]
            items, withheld = _sendable(db, settings, destination_id, qn, Ref("question", q.id), statements)
        retrieval_info["withheld"] = withheld
        limited = {str(s.revision_id) for s in found.eligible if (s.limitations or "").strip()}
        db.rollback()  # no transaction is held across the provider call
    common = {"retrieval": retrieval_info, "considered": considered}
    if not found.eligible:
        why = "No approved statement that may be used for this questionnaire matches this question."
        if locked.count:
            why = f"{why} {_locked_sentence(locked.count, locked.labels)}"
        return Outcome("insufficient", "no_eligible_knowledge", why, extra=common)

    def cancelled() -> bool:
        with sessions() as s2:
            status = s2.scalar(select(GenerationRun.status).where(GenerationRun.id == run_id))
            return status not in ("queued", "running")

    try:
        result = gateway.invoke(
            workload=Workload.GENERATION,
            destination_id=destination_id,
            items=items,
            prompt_id=ANSWER_PROMPT.id,
            caller_ref=f"generation:{run_id}:{question_id}",
            max_attempts=settings.ai_max_attempts,
            max_output_tokens=cfg.max_output_tokens,
            effort=cfg.effort,
            run_id=run_id,
            cancelled=cancelled,
        )
    except ProcessingDenied as exc:
        reasons = sorted(set(exc.reasons) | {r for i in exc.items for r in i.reasons})
        return Outcome(
            "not_authorized",
            "processing_denied",
            _not_permitted(reasons),
            extra={**common, "denial_reasons": reasons, "decision_id": str(exc.decision_id)},
        )
    except BudgetExceeded as exc:
        raise StopRun(exc.code) from exc
    except Cancelled:
        return Outcome("cancelled", "cancelled", "Cancelled before the request was sent.", extra=common)
    except ProviderUnavailable as exc:
        raise StopRun("provider_unavailable") from exc
    except ProviderError as exc:
        if exc.code in ("auth_failed", "credential_missing", "permission_denied", "model_not_found"):
            raise StopRun(exc.code) from exc
        if exc.code == "refused":
            return Outcome(
                "refused",
                "provider_refused",
                "The provider declined to answer this question. Answer it manually.",
                extra={**common, "input_tokens": exc.input_tokens, "output_tokens": exc.output_tokens},
            )
        return Outcome(
            "failed",
            exc.code[:60],
            "The provider request failed. You can retry or answer manually.",
            extra={**common, "input_tokens": exc.input_tokens, "output_tokens": exc.output_tokens},
        )
    usage = {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens}
    parsed = validate.parse(result.output)
    if parsed is None:
        return Outcome(
            "failed",
            "invalid_output",
            "The model returned an answer in an unexpected shape. Retry or answer manually.",
            extra={**common, **usage},
        )
    sent = {str(i.id) for i in items if isinstance(i, Ref) and i.kind == "knowledge_revision"}
    checked = validate.check(
        parsed, {k: v for k, v in offered.items() if k in sent}, customer_pseudonyms=names
    )
    explanation = checked.explanation
    if checked.missing:
        explanation = f"{explanation} Not supported: {'; '.join(checked.missing[:3])}.".strip()
    if checked.status == "invalid":
        return Outcome(
            "failed",
            "validation_failed",
            "The AI wrote a draft that did not pass the checks (it cited no approved statement, or was "
            "empty), so it was discarded. Retry, or answer manually.",
            checked.flags,
            extra={**common, **usage, "model_status": parsed.status},
        )
    if not checked.answer:  # insufficient, needs_clarification, conflicting, uncorrectable premise
        if checked.status != "conflicting" and locked.closer:
            explanation = f"{explanation} {_locked_sentence(locked.closer, locked.closer_labels, True)}"
        if withheld:
            explanation = (
                f"{explanation} {withheld} matching statement{' was' if withheld == 1 else 's were'} not "
                "sent because AI use is not authorized for them."
            )
        return Outcome(
            "insufficient",
            checked.status,
            explanation.strip() or "The approved statements do not answer this question.",
            checked.flags,
            extra={
                **common,
                **usage,
                "model_status": checked.status,
                # The statements in disagreement, so the reviewer can compare and settle them.
                "cited": [uuid.UUID(c) for c in checked.citations] if checked.status == "conflicting" else [],
            },
        )
    choice, choice_review = validate.choice_for(checked.stance, allowed, has_choice)
    flags = checked.flags + (["choice_needs_review"] if choice_review else [])
    if withheld:
        flags.append("knowledge_withheld")
    if limited & set(checked.citations):
        flags.append("cited_limitations")
    cited = [uuid.UUID(c) for c in checked.citations]
    with sessions() as db:
        principal = current_requester(db, requester)
        ctx = Ctx.build(db, principal, settings)
        ctx = Ctx(ctx.db, ctx.principal, ctx.blobs, ctx.limits, "live", "system")
        rechecked = retrieval.recheck(db, principal, questionnaire_id, cited)
        still = [rid for rid in cited if isinstance(rechecked.get(rid), retrieval.EligibleStatement)]
        if len(still) != len(cited):
            flags.append("citation_withdrawn")
        db.rollback()
    if not still:
        return Outcome(
            "insufficient",
            "knowledge_no_longer_eligible",
            "A statement this draft relied on could no longer be used by the time it was saved.",
            flags,
            extra={**common, **usage, "model_status": checked.status},
        )
    payload = {
        **common,
        **usage,
        "model_status": checked.status,
        "cited": still,
        "choice": choice,
        "text": checked.answer,
        "base_version_id": base_version_id,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }
    if base_version_id is not None:
        return Outcome(
            "suggested",
            "answer_exists",
            f"{explanation} The question already has an answer, so this draft is offered as a suggestion.",
            flags,
            extra=payload,
        )
    with sessions() as db:
        principal = current_requester(db, requester)
        ctx = Ctx.build(db, principal, settings)
        ctx = Ctx(ctx.db, ctx.principal, ctx.blobs, ctx.limits, "live", "system")
        try:
            saved = answers.save_generated(
                ctx, question_id, None, choice, checked.answer, still, run_id=run_id
            )
        except ServiceError as exc:
            db.rollback()
            if exc.code == "stale":  # someone answered meanwhile: keep it as a suggestion
                return Outcome(
                    "suggested",
                    "answer_exists",
                    f"{explanation} Someone answered meanwhile, so this draft is offered as a suggestion.",
                    flags,
                    extra=payload,
                )
            return Outcome("insufficient", exc.code[:60], exc.message, flags, extra={**common, **usage})
        payload["answer_version_id"] = saved["question"]["current"]["id"]
        out = Outcome("drafted", None, explanation, flags, extra=payload)
        # Together with the draft: should the worker die here, the question isn't asked and paid for again.
        res = db.get(GenerationResult, result_id)
        assert res is not None
        record(db, res, out)
        db.commit()
    return out


def record(db: Session, res: GenerationResult, out: Outcome) -> None:
    x = out.extra
    res.outcome, res.reason = out.outcome, out.reason
    res.explanation = (out.explanation or "")[:800] or None
    res.flags = list(dict.fromkeys(out.flags))
    res.retrieval = {
        **(x.get("retrieval") or {}),
        **({"denial_reasons": x["denial_reasons"]} if "denial_reasons" in x else {}),
    }
    res.considered_revision_ids = list(x.get("considered") or [])
    res.cited_revision_ids = list(x.get("cited") or [])
    res.model_status = x.get("model_status")
    res.input_tokens, res.output_tokens = x.get("input_tokens"), x.get("output_tokens")
    res.duration_ms = x.get("duration_ms")
    res.base_version_id = x.get("base_version_id")
    if out.outcome == "suggested":
        res.suggested_choice, res.suggested_text = x.get("choice"), x.get("text")
    if out.outcome == "drafted":
        res.answer_version_id = uuid.UUID(str(x["answer_version_id"]))
        res.applied_at = utcnow()
    res.updated_at = utcnow()
