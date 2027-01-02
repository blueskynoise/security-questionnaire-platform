"""Everything that stands between now and a successful AI request, found before anything is tried.

`readiness` lists what is wrong with one connection for one workload. `assess` adds the data and answers
"can I do this here?" as one list of problems, each with what to do about it. The interface shows that
list before anyone starts something.

This is a convenience for people, not an authorization: every request is still decided by
`boundary.authorize`, which re-evaluates everything (including each item's source, record and hold
state). A configured credential is reported separately and never counts as authorization.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sqp.ai.budget import UsageSummary, summary
from sqp.ai.pricing import price
from sqp.config import Settings
from sqp.models import (
    AIDestination,
    ImportBatch,
    KnowledgeItem,
    KnowledgeRevision,
    ProcessingPolicy,
    Question,
    Questionnaire,
)
from sqp.processing import credentials
from sqp.processing.boundary import (
    EXTERNALLY_DISCLOSABLE,
    Ref,
    _environment_ok,
    current_policy,
    filter_eligible,
)
from sqp.processing.eligibility import Mode, Reason, Workload
from sqp.processing.setup import access_one, primary_destination

PAID = frozenset({"anthropic"})
KNOWN_PROVIDERS = frozenset({"anthropic", "deterministic"})
_COUNT = 500  # statements counted exactly for the settings page
_SCAN = 400  # statements looked at before assuming that one of the rest is usable

# Who or what resolves a problem. The interface turns these into a button.
SETTINGS, SERVER, LIMITS, ALLOW, LIBRARY, IMPORT, WAIT = (
    "ai_settings",
    "server",
    "limits",
    "allow",
    "library",
    "import",
    "wait",
)


def _problem(code: str, message: str, fix: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, "fix": {"kind": fix, **extra}}


def limit_problems(s: UsageSummary) -> list[dict[str, Any]]:
    if s.ceiling_micros <= 0:
        return [
            _problem(
                "paid_ai_off",
                "Paid AI is turned off on this deployment (SQP_AI_SPEND_CEILING_USD is 0).",
                SERVER,
            )
        ]
    if s.monthly_limit_micros <= 0:
        return [_problem("no_spending_limit", "A workspace limit of $0 stops paid AI requests.", LIMITS)]
    limit = f"${s.monthly_limit_micros / 1_000_000:,.2f}"
    if s.month_micros >= s.monthly_limit_micros:
        where = (
            "set by this deployment" if s.monthly_limit_micros >= s.ceiling_micros else "set in AI settings"
        )
        return [_problem("monthly_limit", f"This month's limit of {limit} ({where}) is used up.", LIMITS)]
    if s.daily_limit_micros is not None and s.day_micros >= s.daily_limit_micros:
        return [_problem("daily_limit", "Today's spending limit is used up.", LIMITS)]
    return []


def readiness(
    db: Session, settings: Settings, dest: AIDestination, workload: Workload
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def block(code: str, message: str, fix: str = SETTINGS) -> None:
        out.append(_problem(code, message, fix))

    if not _environment_ok(db, settings):
        block("environment_mismatch", "The workspace environment does not match this deployment.", SERVER)
    if dest.provider not in KNOWN_PROVIDERS:
        block("provider_unknown", "This AI provider isn't supported.")
    if dest.provider == "deterministic" and not settings.ai_deterministic_provider:
        block("provider_disabled", "The built-in test provider is not enabled on this deployment.")
    if dest.status != "enabled":
        block("destination_disabled", "The AI connection is turned off.")
    if dest.provider in PAID and not credentials.configured(dest.credential_ref):
        name = (dest.credential_ref or "env:ANTHROPIC_API_KEY").split(":", 1)[-1]
        block(
            "credential_missing",
            f"The server has no API key. Set {name} on the web and worker services in your hosting platform.",
            SERVER,
        )
    policy = current_policy(db)
    purpose = PURPOSE_LABEL.get(workload.value, workload.value)
    if policy is None or policy.mode == Mode.DISABLED.value:
        block("processing_disabled", "AI is turned off for this workspace.")
    else:
        grant = (policy.destinations or {}).get(str(dest.id))
        if grant is None:
            block("destination_unauthorized", f"AI is not turned on for {purpose}.")
        elif str(grant.get("config_digest")) != dest.config_digest:
            block(
                "destination_config_changed",
                "The AI connection changed after it was turned on. Confirm it again.",
            )
        elif workload.value not in grant.get("workloads", []):
            block("workload_unauthorized", f"AI is not turned on for {purpose}.")
    if dest.provider in PAID:
        if price(dest.model) is None:
            block("price_unknown", "This model has no known price, so its use can't be limited.")
        out.extend(limit_problems(summary(db, settings)))
    s = summary(db, settings)
    if s.day_requests >= s.max_requests_per_day:
        block("daily_requests", "Today's limit on AI requests is used up.", LIMITS)
    return out


PURPOSE_LABEL = {
    Workload.GENERATION.value: "answering questionnaires",
    Workload.NORMALIZATION.value: "building the answer library",
}
_REQUEST_LEVEL = {
    Reason.ENVIRONMENT_MISMATCH,
    Reason.POLICY_MISSING,
    Reason.PROCESSING_DISABLED,
    Reason.DESTINATION_UNKNOWN,
    Reason.DESTINATION_DISABLED,
    Reason.DESTINATION_UNAUTHORIZED,
    Reason.DESTINATION_CONFIG_CHANGED,
    Reason.WORKLOAD_UNAUTHORIZED,
}


def destination_for(db: Session, workload: Workload, policy: ProcessingPolicy | None) -> AIDestination | None:
    """The connection that serves a workload: one the policy authorizes for it, else the primary one."""
    for dest_id, g in ((policy.destinations or {}) if policy else {}).items():
        if workload.value in g.get("workloads", []):
            dest = db.get(AIDestination, uuid.UUID(dest_id))
            if dest is not None and dest.status == "enabled":
                return dest
    return primary_destination(db, policy)


def assess(
    db: Session, settings: Settings, workload: Workload, questionnaire_id: uuid.UUID | None = None
) -> dict[str, Any]:
    dest = destination_for(db, workload, current_policy(db))
    if dest is None:
        problems = [_problem("no_connection", "No AI connection is set up.", SETTINGS)]
    else:
        problems = readiness(db, settings, dest, workload)
    if workload is Workload.GENERATION:
        problems += _generation_data(db, settings, dest, questionnaire_id)
    elif workload is Workload.NORMALIZATION:
        problems += _history_data(db, settings, dest)
    return {
        "ready": not problems,
        "destination_id": str(dest.id) if dest else None,
        "provider": dest.provider if dest else None,
        "model": dest.model if dest else None,
        "problems": problems,
    }


def _item_reasons(
    db: Session, settings: Settings, dest: AIDestination, workload: Workload, items: list[Ref]
) -> list[set[Reason]]:
    found = filter_eligible(db, settings, workload=workload, destination_id=dest.id, items=items)
    return [set(d.reasons) - _REQUEST_LEVEL for _, d in found]


def _generation_data(
    db: Session, settings: Settings, dest: AIDestination | None, questionnaire_id: uuid.UUID | None
) -> list[dict[str, Any]]:
    out = []
    if questionnaire_id is not None and dest is not None:
        # One question speaks for all, unless the workspace allows single records only.
        policy = current_policy(db)
        single = policy is not None and policy.mode == Mode.EXPLICIT_RECORDS.value
        ids = select(Question.id).where(Question.questionnaire_id == questionnaire_id).order_by(Question.id)
        refs = [Ref("question", q) for q in db.scalars(ids.limit(_SCAN if single else 1))]
        each = _item_reasons(db, settings, dest, Workload.GENERATION, refs) if refs else []
        reasons = set() if any(not r for r in each) else set().union(*each)
        allow = {"subject_kind": "questionnaire", "subject_id": str(questionnaire_id)}
        # Shown even while AI is off, so turning it on does not reveal one more obstacle.
        stopped = access_one(db, "questionnaire", questionnaire_id)["state"] == "stopped"
        if stopped or Reason.SOURCE_REVOKED in reasons or Reason.HELD in reasons:
            out.append(
                _problem(
                    "questionnaire_stopped", "AI was told not to read this questionnaire.", ALLOW, **allow
                )
            )
        elif single and reasons & {Reason.RECORD_UNAUTHORIZED, Reason.RECORD_CHANGED}:
            message = "This workspace lets AI read single questions only, and none of these is allowed."
            out.append(_problem("questionnaire_not_allowed", message, SETTINGS))
        elif reasons & {Reason.SOURCE_UNAUTHORIZED, Reason.SOURCE_WORKLOAD}:
            out.append(
                _problem(
                    "questionnaire_not_allowed", "AI may not read this questionnaire yet.", ALLOW, **allow
                )
            )
    revisions = list(
        db.scalars(
            select(KnowledgeRevision.id)
            .join(KnowledgeItem, KnowledgeItem.approved_revision_id == KnowledgeRevision.id)
            .where(
                KnowledgeItem.status == "approved", KnowledgeRevision.disclosure.in_(EXTERNALLY_DISCLOSABLE)
            )
            .order_by(KnowledgeRevision.id.desc())
            .limit(_SCAN)
        )
    )
    if not revisions:
        out.append(
            _problem(
                "no_statements",
                "There is no approved statement marked OK to share, so there is nothing to answer from.",
                LIBRARY,
            )
        )
        return out
    if dest is None:
        return out
    worst: set[Reason] = set()
    for i in range(0, len(revisions), 20):
        refs = [Ref("knowledge_revision", r) for r in revisions[i : i + 20]]
        found = _item_reasons(db, settings, dest, Workload.GENERATION, refs)
        if any(not r for r in found):
            return out
        worst |= set().union(*found)
    if len(revisions) < _SCAN:
        if Reason.RECORD_UNAUTHORIZED in worst:
            message = "AI may not read your approved statements yet."
        elif Reason.EXCLUDED_BY_POLICY in worst:
            message = "AI settings leave out statements for customers under NDA, and no other can be used."
        else:
            message = "AI may not read the past answers your approved statements were written from."
        out.append(_problem("statements_not_allowed", message, SETTINGS))
    return out


def usable_statements(db: Session, settings: Settings) -> int | None:
    """How many approved statements drafting may use, by the decision that will be made for each. None when
    AI is off, or when there are too many to check while someone waits."""
    policy = current_policy(db)
    dest = destination_for(db, Workload.GENERATION, policy)
    if dest is None or policy is None or policy.mode == Mode.DISABLED.value:
        return None
    ids = list(
        db.scalars(
            select(KnowledgeItem.approved_revision_id)
            .where(KnowledgeItem.status == "approved", KnowledgeItem.approved_revision_id.is_not(None))
            .limit(_COUNT + 1)
        )
    )
    if len(ids) > _COUNT:
        return None
    refs = [Ref("knowledge_revision", r) for r in ids if r is not None]
    return sum(not r for r in _item_reasons(db, settings, dest, Workload.GENERATION, refs))


def _history_data(db: Session, settings: Settings, dest: AIDestination | None) -> list[dict[str, Any]]:
    first_question = (
        select(Question.id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .where(Questionnaire.batch_id == ImportBatch.id)
        .limit(1)
        .correlate(ImportBatch)
        .scalar_subquery()
    )
    questions = [q for q in db.scalars(select(first_question).select_from(ImportBatch)) if q is not None]
    if not questions:
        return [_problem("no_history", "No past answers have been imported yet.", IMPORT)]
    if dest is None:
        return []
    found = _item_reasons(db, settings, dest, Workload.NORMALIZATION, [Ref("question", q) for q in questions])
    if any(not r for r in found):
        return []
    if all(r & {Reason.SOURCE_REVOKED, Reason.HELD} for r in found):
        return [_problem("history_stopped", "Every import was stopped for AI. Allow at least one.", SETTINGS)]
    return [_problem("history_not_allowed", "AI may not read any of your imports yet.", SETTINGS)]
