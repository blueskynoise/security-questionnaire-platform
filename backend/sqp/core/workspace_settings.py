"""Typed workspace settings. Values are configurable product defaults (10 §3), not requirements."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class RetentionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    historical_files_months: int | None = Field(24, ge=1)
    sme_communications_months: int | None = Field(24, ge=1)
    operational_events_months: int | None = Field(24, ge=1)
    debug_ai_logs_enabled: bool = False
    debug_ai_logs_days: int = Field(7, ge=1, le=90)
    # None = no automatic deletion; set by the organization (O6).
    audit_records_months: int | None = None
    live_questionnaire_records_months: int | None = None
    knowledge_history_months: int | None = None


class ApprovalSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # D7: the same authorized person may grant both approvals unless separation is required.
    require_separate_approvers: bool = False
    require_separate_approvers_for_disclosure: list[str] = Field(default_factory=list)


class AISettings(BaseModel):
    """Usage limits for real AI providers. Nobody has to set any: with no workspace limit, the
    deployment's ceiling (`SQP_AI_SPEND_CEILING_USD`) is the limit. A workspace limit can only be lower
    than the ceiling; a higher one is refused rather than quietly capped. What makes a paid request
    possible is turning AI on, which an administrator confirms (D30)."""

    model_config = ConfigDict(extra="forbid")

    monthly_limit_usd: float | None = Field(None, ge=0, le=10_000)
    daily_limit_usd: float | None = Field(None, ge=0, le=10_000)
    max_requests_per_day: int = Field(300, ge=0, le=100_000)
    max_output_tokens: int = Field(2000, ge=256, le=16_000)
    effort: Literal["low", "medium", "high"] = "low"
    max_questions_per_run: int = Field(200, ge=1, le=2000)


class WorkspaceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on_demand_freshness_days: int = Field(365, ge=1)
    maintained_freshness_days: int = Field(180, ge=1)
    recurrence_min_occurrences: int = Field(3, ge=1)
    recurrence_min_questionnaires: int = Field(2, ge=1)
    sme_interpretation_review_required: bool = True
    # Extra strings that must never leave in an export (V8), e.g. an internal project code name.
    export_internal_markers: list[str] = Field(default_factory=list, max_length=50)
    approvals: ApprovalSettings = Field(default_factory=ApprovalSettings)
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    ai: AISettings = Field(default_factory=AISettings)

    def stored(self) -> dict[str, Any]:
        """As the workspace's row keeps them. "No monthly limit" is left out rather than written as null: the
        release before this one can't read a null there, and would fail on every page after a rollback."""
        out = self.model_dump(mode="json")
        if out["ai"]["monthly_limit_usd"] is None:
            del out["ai"]["monthly_limit_usd"]
        return out
