"""Questionnaire-operations and format metrics as pure functions over events (07 §2, 06 §8).

Inputs are plain event records (as stored); nothing here reads a database. The same events give the
same result in any order. Rules from 07 §1:
- questionnaire-operations metrics count `origin = live` only;
- format metrics are reported split by origin and never mixed into operations metrics;
- rates count entities, not events, and events are deduplicated by idempotency key;
- an empty denominator gives `None` with an `unavailable_reason`, never 0;
- durations are elapsed or system time, reported as median and p90, never as labor.

Not computed here because their inputs do not exist before later milestones: Q2 and Q3 (AI drafts,
M5), Q7 (follow-ups are recorded from M2 but reported with M7 analytics), R1 and R2.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

METRIC_VERSION = 1
COMPLETION_TYPES = frozenset({"answer.approved", "question.marked_na", "question.marked_restricted"})
AUTOSAVE_COALESCE = timedelta(seconds=60)
FORMAT_ORIGINS = ("live", "historical_import")


@dataclass(frozen=True)
class Ev:
    id: str
    type: str
    origin: str
    recorded_at: datetime
    subject_id: str
    idempotency_key: str
    actor_id: str | None = None
    correlation_id: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> Ev:
        return cls(
            id=str(row["id"]),
            type=row["type"],
            origin=row["origin"],
            recorded_at=row["recorded_at"],
            subject_id=str(row["subject_id"]),
            idempotency_key=row["idempotency_key"],
            actor_id=str(row["actor_id"]) if row.get("actor_id") else None,
            correlation_id=str(row["correlation_id"]) if row.get("correlation_id") else None,
            payload=row.get("payload") or {},
        )


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime  # exclusive

    def __contains__(self, when: datetime) -> bool:
        return self.start <= when < self.end


@dataclass
class Metric:
    id: str
    value: Any
    n: int | None = None
    unavailable_reason: str | None = None
    evidence: str = "observed"
    detail: dict[str, Any] = field(default_factory=dict)
    drill: list[str] = field(default_factory=list)  # subject IDs behind the value
    version: int = METRIC_VERSION


def prepare(events: Iterable[Ev]) -> list[Ev]:
    """Deduplicate by idempotency key and order by (recorded_at, id): input order never matters."""
    seen: dict[str, Ev] = {}
    for e in events:
        if e.idempotency_key not in seen or e.id < seen[e.idempotency_key].id:
            seen[e.idempotency_key] = e
    return sorted(seen.values(), key=lambda e: (e.recorded_at, e.id))


def _durations(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"median": None, "p90": None}
    ordered = sorted(values)
    rank = max(1, math.ceil(0.9 * len(ordered)))  # nearest-rank p90
    return {"median": float(median(ordered)), "p90": float(ordered[rank - 1])}


# ---------------------------------------------------------------------------- operations (live only)


def _live(events: Sequence[Ev]) -> list[Ev]:
    return [e for e in events if e.origin == "live"]


def _q1_state(events: Sequence[Ev], window: Window) -> dict[str, Ev]:
    """Question id -> its latest completion in the window, unless reopened afterwards (by window end)."""
    latest_completion: dict[str, Ev] = {}
    reopened_after: set[str] = set()
    for e in events:
        if e.recorded_at >= window.end:
            break
        if e.type in COMPLETION_TYPES:
            latest_completion[e.subject_id] = e
            reopened_after.discard(e.subject_id)
        elif e.type == "answer.reopened" and e.subject_id in latest_completion:
            reopened_after.add(e.subject_id)
    return {q: e for q, e in latest_completion.items() if e.recorded_at in window and q not in reopened_after}


def q1_questions_completed(events: Sequence[Ev], window: Window) -> Metric:
    ev = _live(prepare(events))
    if not any(e.type == "questionnaire.created" and e.recorded_at < window.end for e in ev):
        return Metric("Q1", None, unavailable_reason="no_live_questionnaires")
    done = _q1_state(ev, window)
    return Metric("Q1", len(done), n=len(done), drill=sorted(done))


def _disposition(e: Ev) -> str:
    if e.type == "question.marked_na":
        return "not_applicable"
    if e.type == "question.marked_restricted":
        return "restricted"
    if e.payload.get("disposition"):  # M4: derived at approval from the citations and the text
        return str(e.payload["disposition"])
    cites = int(e.payload.get("citations") or 0)
    if cites == 0:
        return "answered_manually"
    return "answered_from_knowledge" if cites == 1 else "answered_by_composition"


def q4_resolution_mix(events: Sequence[Ev], window: Window) -> Metric:
    ev = _live(prepare(events))
    done = _q1_state(ev, window)
    if not done:
        return Metric("Q4", None, n=0, unavailable_reason="no_completed_questions")
    mix = Counter(_disposition(e) for e in done.values())
    return Metric(
        "Q4",
        dict(sorted(mix.items())),
        n=len(done),
        detail={"manual_resolution_rate": mix["answered_manually"] / len(done)},
        drill=sorted(done),
    )


def q5_revisions_and_reopens(events: Sequence[Ev], window: Window) -> Metric:
    ev = _live(prepare(events))
    done = _q1_state(ev, window)
    if not done:
        return Metric("Q5", None, n=0, unavailable_reason="no_completed_questions")
    versions: dict[str, list[Ev]] = defaultdict(list)
    first_approval: dict[str, datetime] = {}
    reopened: set[str] = set()
    for e in ev:
        if e.recorded_at >= window.end or e.subject_id not in done:
            continue
        if e.type == "answer.version_created" and e.payload.get("origin") != "prefilled":
            versions[e.subject_id].append(e)
        elif e.type == "answer.approved":
            first_approval.setdefault(e.subject_id, e.recorded_at)
        elif e.type == "answer.reopened" and e.subject_id in first_approval:
            reopened.add(e.subject_id)
    counts = []
    for q in done:
        n = 0
        last_by_author: dict[str | None, datetime] = {}
        for v in versions.get(q, []):
            prev = last_by_author.get(v.actor_id)
            if prev is None or v.recorded_at - prev > AUTOSAVE_COALESCE:
                n += 1
            last_by_author[v.actor_id] = v.recorded_at
        counts.append(n)
    return Metric(
        "Q5",
        {"median_versions": float(median(counts)), "reopen_rate": len(reopened) / len(done)},
        n=len(done),
        detail={"reopened": sorted(reopened)},
        drill=sorted(done),
    )


def q6_turnaround(events: Sequence[Ev], window: Window) -> Metric:
    ev = _live(prepare(events))
    created: dict[str, Ev] = {}
    hours: list[float] = []
    basis: Counter[str] = Counter()
    drill = []
    for e in ev:
        if e.type == "questionnaire.created":
            created.setdefault(e.subject_id, e)
        elif (
            e.type == "questionnaire.completed"
            and e.payload.get("first_completion", True)
            and e.recorded_at in window
            and e.subject_id in created
        ):
            start_ev = created[e.subject_id]
            received = start_ev.payload.get("received_at")
            if received:
                start, kind = datetime.fromisoformat(received), "received_at"
                if start.tzinfo is None:  # stored by an older client without an offset: read as UTC
                    start = start.replace(tzinfo=UTC)
            else:
                start, kind = start_ev.recorded_at, "created_at"
            hours.append((e.recorded_at - start).total_seconds() / 3600)
            basis[kind] += 1
            drill.append(e.subject_id)
    if not hours:
        return Metric("Q6", None, n=0, unavailable_reason="no_completions")
    return Metric(
        "Q6",
        {**_durations(hours), "unit": "hours (elapsed, not labor)"},
        n=len(hours),
        detail={"basis": dict(basis)},
        drill=sorted(drill),
    )


# ---------------------------------------------------------------------------- formats (split by origin)


def _by_doc(events: Sequence[Ev]) -> dict[str, dict[str, Ev]]:
    docs: dict[str, dict[str, Ev]] = defaultdict(dict)
    for e in events:
        if e.type.startswith(("document.", "format.", "template.", "mapping.applied")):
            docs[e.subject_id].setdefault(e.type, e)
    return docs


def _split(events: Sequence[Ev], compute: Any) -> dict[str, Any]:
    return {origin: compute([e for e in events if e.origin == origin]) for origin in FORMAT_ORIGINS}


def _uploaded_in(docs: dict[str, dict[str, Ev]], window: Window) -> dict[str, dict[str, Ev]]:
    return {
        d: evs
        for d, evs in docs.items()
        if "document.uploaded" in evs and evs["document.uploaded"].recorded_at in window
    }


def f1_import_outcomes(events: Sequence[Ev], window: Window) -> Metric:
    def compute(ev: list[Ev]) -> dict[str, Any]:
        out: Counter[tuple[str, str]] = Counter()
        for evs in _uploaded_in(_by_doc(ev), window).values():
            src = evs.get("format.detected") or evs.get("document.failed") or evs.get("document.parsed")
            adapter = (src.payload.get("adapter") if src else None) or "none"
            if "document.unsupported_format" in evs:
                outcome = "unsupported_format"
            elif "document.failed" in evs:
                outcome = "failed"
            elif evs["document.uploaded"].payload.get("duplicate_of"):
                outcome = "duplicate"
            elif "document.parsed" in evs:
                outcome = "parsed"
            else:
                outcome = "awaiting_mapping"
            out[(adapter, outcome)] += 1
        return {f"{a}:{o}": n for (a, o), n in sorted(out.items())}

    return Metric("F1", _split(prepare(events), compute))


def _parsed_in(docs: dict[str, dict[str, Ev]], window: Window) -> dict[str, dict[str, Ev]]:
    return {
        d: evs
        for d, evs in docs.items()
        if "document.parsed" in evs and evs["document.parsed"].recorded_at in window
    }


def f2_recognition_rate(events: Sequence[Ev], window: Window) -> Metric:
    def compute(ev: list[Ev]) -> dict[str, Any]:
        parsed = _parsed_in(_by_doc(ev), window)
        if not parsed:
            return {"value": None, "n": 0, "unavailable_reason": "no_parsed_documents"}
        recognized = [d for d, evs in parsed.items() if "template.recognized" in evs]
        return {"value": len(recognized) / len(parsed), "n": len(parsed), "recognized": len(recognized)}

    return Metric("F2", _split(prepare(events), compute))


def f3_template_reuse(events: Sequence[Ev], window: Window) -> Metric:
    def compute(ev: list[Ev]) -> dict[str, Any]:
        per: dict[str, dict[str, int]] = defaultdict(lambda: {"reused_imports": 0, "versions_created": 0})
        for e in ev:
            if e.recorded_at not in window:
                continue
            if e.type == "mapping.applied" and e.payload.get("reused"):
                per[e.payload["template_id"]]["reused_imports"] += 1
            elif e.type == "mapping.confirmed":
                per[e.payload["template_id"]]["versions_created"] += 1
        return dict(sorted(per.items()))

    return Metric("F3", _split(prepare(events), compute))


def f4_manual_mapping(events: Sequence[Ev], window: Window) -> Metric:
    def compute(ev: list[Ev]) -> dict[str, Any]:
        parsed = _parsed_in(_by_doc(ev), window)
        if not parsed:
            return {"value": None, "n": 0, "unavailable_reason": "no_parsed_documents"}
        reasons = Counter(
            evs["document.parsed"].payload.get("confirmation")
            for evs in parsed.values()
            if evs["document.parsed"].payload.get("confirmation")
        )
        confirmed = [e for e in ev if e.type == "mapping.confirmed" and e.recorded_at in window]
        roles = sum(int(e.payload.get("roles_total") or 0) for e in confirmed)
        corrected = sum(int(e.payload.get("roles_corrected") or 0) for e in confirmed)
        return {
            "value": sum(reasons.values()) / len(parsed),
            "n": len(parsed),
            "by_reason": dict(sorted(reasons.items())),
            "corrected_role_share": corrected / roles if roles else None,
        }

    return Metric("F4", _split(prepare(events), compute))


def f5_extraction_failures(events: Sequence[Ev], window: Window) -> Metric:
    def compute(ev: list[Ev]) -> dict[str, Any]:
        failed_docs: Counter[str] = Counter()
        failed_records = 0
        unknown: dict[str, int] = {}
        for e in ev:
            if e.recorded_at not in window:
                continue
            if e.type == "document.failed":
                failed_docs[str(e.payload.get("reason_code") or "unknown")] += 1
            elif e.type == "document.parsed":
                failed_records += int((e.payload.get("records_by_status") or {}).get("failed", 0))
                unknown[e.subject_id] = int((e.payload.get("records_by_kind") or {}).get("unknown", 0))
        return {
            "documents_failed_by_reason": dict(sorted(failed_docs.items())),
            "records_failed": failed_records,
            "unknown_records_per_document": unknown,
        }

    return Metric("F5", _split(prepare(events), compute))


def f6_export_validation(events: Sequence[Ev], window: Window) -> Metric:
    ev = [e for e in prepare(events) if e.type == "export.validated" and e.recorded_at in window]
    if not ev:
        return Metric("F6", None, n=0, unavailable_reason="no_export_attempts")
    blocked = [e for e in ev if e.payload.get("blocked")]
    by_kind: dict[str, dict[str, int]] = defaultdict(lambda: {"attempts": 0, "blocked": 0})
    checks: Counter[str] = Counter()
    for e in ev:
        k = by_kind[str(e.payload.get("kind"))]
        k["attempts"] += 1
        k["blocked"] += 1 if e.payload.get("blocked") else 0
        for check, n in (e.payload.get("failures_by_check") or {}).items():
            checks[check] += 1 if n else 0
    defects = {c: checks[c] for c in ("V5", "V9", "V10", "V11") if checks[c]}
    return Metric(
        "F6",
        len(blocked) / len(ev),
        n=len(ev),
        detail={
            "by_kind": dict(sorted(by_kind.items())),
            "by_check": dict(sorted(checks.items())),
            "defects": defects,
        },
        drill=sorted(e.id for e in blocked),
    )


def f7_processing_duration(events: Sequence[Ev], window: Window) -> Metric:
    ev = [e for e in prepare(events) if e.recorded_at in window]
    imports = [
        float(e.payload["duration_ms"])
        for e in ev
        if e.type in ("document.parsed", "document.failed") and "duration_ms" in e.payload
    ]
    exports = [
        float(e.payload["duration_ms"])
        for e in ev
        if e.type == "export.generated" and "duration_ms" in e.payload
    ]
    return Metric(
        "F7",
        {"import_ms": _durations(imports), "export_ms": _durations(exports), "unit": "ms (system time)"},
        n=len(imports) + len(exports),
        detail={"imports": len(imports), "exports": len(exports)},
    )


def f8_reimport_outcomes(events: Sequence[Ev], window: Window) -> Metric:
    ev = [e for e in prepare(events) if e.recorded_at in window]
    completed = [e for e in ev if e.type == "export.generated" and e.payload.get("kind") == "completed"]
    latest: dict[str, Ev] = {}
    for e in ev:
        if e.type == "export.reimport_outcome_recorded":
            latest[e.subject_id] = e  # one outcome per export: the latest recorded
    # Only completed exports count (review L6): a working copy tried in a portal is a different signal,
    # and counting it would push coverage (outcomes ÷ completed exports) past 1.
    counted = [e for e in latest.values() if e.payload.get("export_kind") == "completed"]
    per: dict[str, Counter[str]] = defaultdict(Counter)
    for e in counted:
        per[str(e.payload.get("template_id"))][str(e.payload.get("outcome"))] += 1
    return Metric(
        "F8",
        {t: dict(sorted(c.items())) for t, c in sorted(per.items())},
        n=len(counted),
        evidence="validated",
        detail={
            "coverage": len(counted) / len(completed) if completed else None,
            "working_copy_outcomes": len(latest) - len(counted),
        },
    )


def f9_format_demand(events: Sequence[Ev], window: Window) -> Metric:
    def compute(ev: list[Ev]) -> dict[str, int]:
        out: Counter[str] = Counter()
        for evs in _uploaded_in(_by_doc(ev), window).values():
            if "document.unsupported_format" in evs:
                out[str(evs["document.unsupported_format"].payload.get("detected_type") or "unknown")] += 1
            elif "format.detected" in evs:
                out[str(evs["format.detected"].payload.get("adapter"))] += 1
            elif "document.failed" in evs:
                out[str(evs["document.failed"].payload.get("adapter") or "unknown")] += 1
        return dict(sorted(out.items()))

    return Metric("F9", _split(prepare(events), compute))


# ---------------------------------------------------------------------------- knowledge (M4, live only)


def _approved_items(events: Sequence[Ev], until: datetime) -> set[str]:
    """Items whose status is `approved` just before `until`, from status-change events alone."""
    state: dict[str, str] = {}
    for e in events:
        if e.recorded_at >= until:
            break
        if e.type == "knowledge.status_changed":
            state[e.subject_id] = str(e.payload.get("to"))
    return {i for i, s in state.items() if s == "approved"}


def k3_knowledge_reuse(events: Sequence[Ev], window: Window) -> Metric:
    """Uses (a cited item in an approved answer) per item, and the share of approved items used."""
    ev = _live(prepare(events))
    uses = Counter(
        str(e.payload.get("item_id")) for e in ev if e.type == "knowledge.used" and e.recorded_at in window
    )
    approved = _approved_items(ev, window.end)
    if not approved and not uses:
        return Metric("K3", None, n=0, unavailable_reason="no_approved_knowledge")
    used_approved = approved & set(uses)
    return Metric(
        "K3",
        {"uses": sum(uses.values()), "items_used": len(uses)},
        n=len(approved),
        detail={
            "uses_per_item": dict(sorted(uses.items())),
            "share_of_approved_used": len(used_approved) / len(approved) if approved else None,
        },
        drill=sorted(uses),
    )


def k6_corpus_growth(events: Sequence[Ev], window: Window) -> Metric:
    ev = _live(prepare(events))
    before, after = _approved_items(ev, window.start), _approved_items(ev, window.end)
    inside = [e for e in ev if e.recorded_at in window]
    created = Counter(str(e.payload.get("from")) for e in inside if e.type == "knowledge.item_created")
    archived = {
        e.subject_id
        for e in inside
        if e.type == "knowledge.status_changed" and e.payload.get("to") == "archived"
    }
    consolidated = sum(int(e.payload.get("count") or 0) for e in inside if e.type == "knowledge.consolidated")
    return Metric(
        "K6",
        {
            "approved_net_change": len(after) - len(before),
            "approved_at_end": len(after),
            "created": dict(sorted(created.items())),
            "consolidated": consolidated,
            "archived": len(archived),
        },
        n=sum(created.values()),
    )


def k7_review_latency(events: Sequence[Ev], window: Window) -> Metric:
    """Elapsed time from a revision's creation to its approval (both approvals present), for revisions
    approved in the window. Elapsed, not effort: nobody tracks time manually."""
    ev = _live(prepare(events))
    created = {
        str(e.payload.get("revision_id")): e.recorded_at for e in ev if e.type == "knowledge.revision_created"
    }
    hours = [
        (e.recorded_at - created[rid]).total_seconds() / 3600
        for e in ev
        if e.type == "knowledge.revision_approved"
        and e.recorded_at in window
        and (rid := str(e.payload.get("revision_id"))) in created
    ]
    if not hours:
        return Metric("K7", None, n=0, unavailable_reason="no_approvals_in_window")
    return Metric("K7", _durations(hours), n=len(hours), detail={"unit": "hours"})


def k8_persistence_mix(events: Sequence[Ev], window: Window) -> Metric:
    """How completed answers were kept: archive-only (the default) or proposed to the corpus."""
    ev = _live(prepare(events))
    latest: dict[str, Ev] = {}
    for e in ev:
        if e.type == "answer.persistence_decided" and e.recorded_at in window:
            latest[str(e.payload.get("answer_version_id") or e.subject_id)] = e
    if not latest:
        return Metric("K8", None, n=0, unavailable_reason="no_completed_answers")
    mix = Counter(str(e.payload.get("decision")) for e in latest.values())
    return Metric("K8", dict(sorted(mix.items())), n=len(latest))


def h6_review_outcomes(events: Sequence[Ev], window: Window) -> Metric:
    ev = _live(prepare(events))
    opened = {str(e.payload.get("flag_id")): e.recorded_at for e in ev if e.type == "reverification.opened"}
    resolved = [e for e in ev if e.type == "reverification.resolved" and e.recorded_at in window]
    if not resolved:
        return Metric("H6", None, n=0, unavailable_reason="no_resolved_reviews")
    mix = Counter(str(e.payload.get("resolution")) for e in resolved)
    hours = [
        (e.recorded_at - opened[f]).total_seconds() / 3600
        for e in resolved
        if (f := str(e.payload.get("flag_id"))) in opened
    ]
    return Metric(
        "H6", dict(sorted(mix.items())), n=len(resolved), detail={"latency_hours": _durations(hours)}
    )


ALL = (
    q1_questions_completed,
    q4_resolution_mix,
    q5_revisions_and_reopens,
    q6_turnaround,
    f1_import_outcomes,
    f2_recognition_rate,
    f3_template_reuse,
    f4_manual_mapping,
    f5_extraction_failures,
    f6_export_validation,
    f7_processing_duration,
    f8_reimport_outcomes,
    f9_format_demand,
    k3_knowledge_reuse,
    k6_corpus_growth,
    k7_review_latency,
    k8_persistence_mix,
    h6_review_outcomes,
)


def compute_all(events: Iterable[Ev], window: Window) -> dict[str, Metric]:
    ev = prepare(events)
    return {m.id: m for m in (fn(ev, window) for fn in ALL)}
