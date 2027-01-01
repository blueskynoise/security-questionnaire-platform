"""Why a destination cannot be used for a workload right now: plain reasons for the interface.

This is a convenience pre-check for people, not an authorization: every request is still decided by
`boundary.authorize`, which re-evaluates everything (including each item's source, record and hold
state). A configured credential is reported separately and never counts as authorization.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from sqp.ai.budget import summary
from sqp.ai.pricing import price
from sqp.config import Settings
from sqp.models import AIDestination
from sqp.processing import credentials
from sqp.processing.boundary import _environment_ok, current_policy
from sqp.processing.eligibility import Mode, Workload

PAID = frozenset({"anthropic"})
KNOWN_PROVIDERS = frozenset({"anthropic", "deterministic"})


def readiness(
    db: Session, settings: Settings, dest: AIDestination, workload: Workload
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def block(code: str, message: str) -> None:
        out.append({"code": code, "message": message})

    if not _environment_ok(db, settings):
        block("environment_mismatch", "The workspace environment does not match this deployment.")
    if dest.provider not in KNOWN_PROVIDERS:
        block("provider_unknown", "No adapter exists for this provider.")
    if dest.provider == "deterministic" and not settings.ai_deterministic_provider:
        block("provider_disabled", "The deterministic test provider is not enabled on this deployment.")
    if dest.status != "enabled":
        block("destination_disabled", "The destination is disabled.")
    if dest.provider in PAID and not credentials.configured(dest.credential_ref):
        block(
            "credential_missing",
            "The provider credential is not configured on the server (set the environment variable the "
            "destination names).",
        )
    policy = current_policy(db)
    if policy is None or policy.mode == Mode.DISABLED.value:
        block("processing_disabled", "External AI processing is disabled by the processing policy.")
    else:
        grant = (policy.destinations or {}).get(str(dest.id))
        if grant is None:
            block("destination_unauthorized", "The processing policy does not authorize this destination.")
        elif str(grant.get("config_digest")) != dest.config_digest:
            block(
                "destination_config_changed",
                "The destination changed after it was authorized. Authorize it again in a new policy.",
            )
        elif workload.value not in grant.get("workloads", []):
            block("workload_unauthorized", f"The policy does not authorize the '{workload.value}' workload.")
    if dest.provider in PAID:
        if price(dest.model) is None:
            block("price_unknown", "This model has no known price, so its cost cannot be limited.")
        s = summary(db, settings)
        if s.monthly_limit_micros <= 0:
            block(
                "no_spending_limit",
                "Set a monthly AI spending limit above zero before using a paid provider.",
            )
        elif s.month_micros >= s.monthly_limit_micros:
            block("monthly_limit", "The monthly AI spending limit has been reached.")
    return out
