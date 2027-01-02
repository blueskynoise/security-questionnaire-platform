"""Spending and usage limits for provider calls (M5).

Every attempt reserves its worst-case cost before the provider is called:

- the reservation and the limit check run under one PostgreSQL advisory lock, so concurrent jobs and
  API requests cannot each see room under the limit and overshoot it together;
- the worst case is a conservative estimate of the prompt plus the full `max_tokens` output at the
  model's list price; a model without a known price is refused;
- after the call the reservation is settled with the provider-reported usage. When the provider does not
  report usage (a timeout, a connection drop, a server error), the attempt stays counted at its reserved
  maximum and is marked unknown - unknown usage is never reported as zero;
- a request the provider rejected before processing it (authentication, invalid request, rate limit)
  is recorded as not billed.

What this does not do: it cannot see spending made with the same key outside this application, and the
estimate is not an invoice. The provider console remains the authoritative record of charges.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from sqp.ai import pricing
from sqp.config import Settings
from sqp.core.workspace_settings import AISettings, WorkspaceSettings
from sqp.models import AIUsage, Workspace
from sqp.models._types import utcnow
from sqp.processing.boundary import Permit

_LOCK = 0x5351_4149_5553_4147  # "SQAIUSAG": the usage-ledger lock


class BudgetExceeded(Exception):
    """No room under a configured limit. Nothing was sent. Not retryable."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(code)


@dataclass(frozen=True)
class Reservation:
    id: uuid.UUID
    micros: int


def ai_settings(db: Session) -> AISettings:
    ws = db.scalar(select(Workspace).limit(1))
    return WorkspaceSettings.model_validate((ws.settings if ws else None) or {}).ai


def _period_starts(now: datetime) -> tuple[datetime, datetime]:
    day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return day, day.replace(day=1)


def _usd(micros: int) -> float:
    return round(micros / 1_000_000, 6)


@dataclass(frozen=True)
class UsageSummary:
    month_micros: int
    day_micros: int
    day_requests: int
    unknown_attempts: int
    reported_input_tokens: int
    reported_output_tokens: int
    monthly_limit_micros: int
    daily_limit_micros: int | None
    max_requests_per_day: int
    ceiling_micros: int
    workspace_limit_micros: int | None = None  # as set by an administrator, before the ceiling applies

    def as_dict(self) -> dict[str, object]:
        return {
            "month_estimated_usd": _usd(self.month_micros),
            "day_estimated_usd": _usd(self.day_micros),
            "day_requests": self.day_requests,
            "attempts_with_unknown_usage": self.unknown_attempts,
            "reported_input_tokens": self.reported_input_tokens,
            "reported_output_tokens": self.reported_output_tokens,
            "monthly_limit_usd": _usd(self.monthly_limit_micros),
            "daily_limit_usd": None if self.daily_limit_micros is None else _usd(self.daily_limit_micros),
            "max_requests_per_day": self.max_requests_per_day,
            "deployment_ceiling_usd": _usd(self.ceiling_micros),
            "workspace_limit_usd": None
            if self.workspace_limit_micros is None
            else _usd(self.workspace_limit_micros),
            "basis": (
                "Estimated from provider-reported token usage at list prices; attempts whose usage was "
                "not reported count at their reserved maximum. The provider's billing is authoritative."
            ),
        }


def summary(db: Session, settings: Settings, now: datetime | None = None) -> UsageSummary:
    now = now or utcnow()
    day, month = _period_starts(now)
    cfg = ai_settings(db)
    ceiling = int(settings.ai_spend_ceiling_usd * 1_000_000)

    def total(since: datetime) -> int:
        return int(
            db.scalar(
                select(func.coalesce(func.sum(AIUsage.cost_micros), 0)).where(AIUsage.created_at >= since)
            )
            or 0
        )

    row = db.execute(
        select(
            func.count().filter(AIUsage.created_at >= day),
            func.count().filter(AIUsage.status.in_(("unknown", "reserved")), AIUsage.created_at >= month),
            func.coalesce(func.sum(AIUsage.input_tokens).filter(AIUsage.created_at >= month), 0),
            func.coalesce(func.sum(AIUsage.output_tokens).filter(AIUsage.created_at >= month), 0),
        )
    ).one()
    return UsageSummary(
        month_micros=total(month),
        day_micros=total(day),
        day_requests=int(row[0]),
        unknown_attempts=int(row[1]),
        reported_input_tokens=int(row[2]),
        reported_output_tokens=int(row[3]),
        monthly_limit_micros=ceiling
        if cfg.monthly_limit_usd is None
        else min(int(cfg.monthly_limit_usd * 1_000_000), ceiling),
        workspace_limit_micros=None
        if cfg.monthly_limit_usd is None
        else int(cfg.monthly_limit_usd * 1_000_000),
        daily_limit_micros=None
        if cfg.daily_limit_usd is None
        else min(int(cfg.daily_limit_usd * 1_000_000), ceiling),
        max_requests_per_day=cfg.max_requests_per_day,
        ceiling_micros=ceiling,
    )


class UsageLedger:
    def __init__(self, sessions: sessionmaker[Session], settings: Settings) -> None:
        self._sessions = sessions
        self._settings = settings

    def max_output_tokens(self) -> int:
        with self._sessions() as db:
            return ai_settings(db).max_output_tokens

    def reserve(
        self, permit: Permit, prompt_chars: int, max_output_tokens: int, run_id: uuid.UUID | None
    ) -> Reservation:
        p = pricing.price(permit.model)
        if p is None:
            raise BudgetExceeded(
                "price_unknown",
                "This model has no known price, so its cost cannot be limited. Choose a listed model.",
            )
        worst = pricing.worst_case_micros(p, prompt_chars, max_output_tokens)
        with self._sessions() as db:
            db.execute(select(func.pg_advisory_xact_lock(_LOCK)))
            s = summary(db, self._settings)
            if s.day_requests >= s.max_requests_per_day:
                raise BudgetExceeded("daily_requests", "The daily request limit has been reached.")
            if worst > 0 and s.month_micros + worst > s.monthly_limit_micros:
                raise BudgetExceeded(
                    "monthly_limit",
                    "The monthly spending limit would be exceeded. An administrator can raise it.",
                )
            if worst > 0 and s.daily_limit_micros is not None and s.day_micros + worst > s.daily_limit_micros:
                raise BudgetExceeded("daily_limit", "The daily spending limit would be exceeded.")
            row = AIUsage(
                decision_id=permit.decision_id,
                workload=permit.workload.value,
                provider=permit.provider,
                model=permit.model,
                status="reserved",
                reserved_micros=worst,
                cost_micros=worst,
                cost_basis="reserved",
                run_id=run_id,
            )
            db.add(row)
            db.commit()
            return Reservation(row.id, worst)

    def settle(
        self,
        reservation: Reservation,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        duration_ms: int,
        billed: bool | None = True,
        error_code: str | None = None,
    ) -> None:
        with self._sessions() as db:
            row = db.get(AIUsage, reservation.id, with_for_update=True)
            if row is None:  # pragma: no cover
                return
            p = pricing.price(row.model)
            if billed is False:
                row.status, row.cost_micros, row.cost_basis = "not_billed", 0, "none"
            elif input_tokens is not None and output_tokens is not None and p is not None:
                row.status, row.cost_basis = "settled", "reported_usage"
                row.cost_micros = pricing.micros(p, input_tokens, output_tokens)
                row.usage_reported = True
            else:
                row.status, row.cost_basis = "unknown", "reserved"  # counted at the reserved maximum
            row.input_tokens, row.output_tokens = input_tokens, output_tokens
            row.duration_ms, row.error_code = duration_ms, error_code
            row.settled_at = utcnow()
            db.commit()


def stale_reservations(db: Session, older_than: timedelta = timedelta(hours=1)) -> int:
    """Reservations never settled (a crashed worker) keep counting at their maximum; report them."""
    return int(
        db.scalar(
            select(func.count())
            .select_from(AIUsage)
            .where(AIUsage.status == "reserved", AIUsage.created_at < utcnow() - older_than)
        )
        or 0
    )
