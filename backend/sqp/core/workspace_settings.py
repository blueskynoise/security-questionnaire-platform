"""Typed workspace settings. Values are configurable product defaults (10 §3), not requirements."""

from __future__ import annotations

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
