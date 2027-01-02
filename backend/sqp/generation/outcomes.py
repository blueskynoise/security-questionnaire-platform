"""What a generation result means to the person reading it: one category per distinct next step.

`outcome` and `reason` record what happened. The category answers "what do I do now?", and keeps apart
situations that used to look alike: nothing matched, a match that may not be used, statements the AI may
not read, statements that do not answer, statements that disagree, a question that needs scope, a draft
that failed the checks, and a provider error.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

CATEGORIES = (
    "drafted",
    "suggested",
    "no_match",  # nothing approved matches
    "locked",  # a match exists but may not be used for this questionnaire
    "ai_not_permitted",  # the processing policy does not let the AI read the question or a statement
    "insufficient_evidence",  # statements were read and do not answer
    "conflicting",  # approved statements disagree
    "needs_scope",  # the question could mean materially different things
    "false_premise",  # the question assumes something the statements do not support
    "changed",  # the knowledge stopped being usable while the draft was written
    "validation_failed",  # the draft broke a rule and was discarded
    "provider_error",
    "refused",
    "stopped",  # budget, cancellation, or a run that ended first
    "skipped",
)
_CONFLICT = "Unresolved contradiction"


def category(outcome: str, reason: str | None, retrieval: Mapping[str, Any] | None) -> str:
    r = retrieval or {}
    if outcome in ("drafted", "suggested", "refused", "skipped"):
        return outcome
    if outcome in ("budget", "cancelled"):
        return "stopped"
    if outcome == "not_authorized":
        return "ai_not_permitted"
    if outcome == "failed":
        return "validation_failed" if reason in ("validation_failed", "invalid_output") else "provider_error"
    if reason == "conflicting":
        return "conflicting"
    if reason == "needs_clarification":
        return "needs_scope"
    if reason == "false_premise":
        return "false_premise"
    if reason == "knowledge_no_longer_eligible":
        return "changed"
    locked = int(r.get("closer_ineligible") or 0)
    labels = list(r.get("closer_ineligible_reasons") or [])
    if reason == "no_eligible_knowledge":
        locked, labels = int(r.get("ineligible") or 0), list(r.get("ineligible_reasons") or [])
    if locked:
        return "conflicting" if labels[:1] == [_CONFLICT] else "locked"
    if int(r.get("withheld") or 0):
        return "ai_not_permitted"
    return "no_match" if reason == "no_eligible_knowledge" else "insufficient_evidence"
