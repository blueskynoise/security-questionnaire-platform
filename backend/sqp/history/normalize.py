"""Normalization runs and the candidate review workflow (M3 §5, §7, §9).

The engine (`sqp.normalization`) is pure; this module loads historical answers, runs it in a job,
stores clusters, conflicts and proposals in one transaction, and records review decisions.

Guarantees:
- A run writes everything or nothing; re-running the same job does nothing (status check under lock).
- Proposal keys are stable (hash of member wordings), so a decided candidate is not proposed again by
  a later run over the same evidence, and open candidates of an older run are superseded, not copied.
- Every proposal links every source claim it rests on (`proposal_sources`), not a sample.
- Accepting is "accepted as a candidate": not verified, not authorized for disclosure, not usable for
  generation. No knowledge item is created in M3 (INV-5).
- Bulk decisions exist only for decisions that create nothing (keep as history, reject, defer), take
  explicit IDs, and skip items flagged for attention.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, insert, or_, select, text, update
from sqlalchemy.orm import Session

from sqp.history.ingest import history_ctx, refresh_families
from sqp.ids import uuid7
from sqp.models import (
    AnswerRestriction,
    AnswerVersion,
    Cluster,
    ClusterConflict,
    ClusterMember,
    NormalizationRun,
    Proposal,
    ProposalSource,
    Question,
    Questionnaire,
)
from sqp.models._types import utcnow
from sqp.normalization import engine
from sqp.normalization.engine import Config, Record
from sqp.normalization.text import as_sentence, digest, split_claims
from sqp.questionnaires.common import Ctx, ServiceError, Stopwatch, conflict, next_display_ids, not_found

ENGINE_VERSION = "deterministic-1"
ACTIVE_RUNS = ("queued", "running", "cancelling")
STALLED_AFTER = timedelta(minutes=30)
from sqp.history import keys, restriction, topics  # noqa: E402
from sqp.history.restriction import RESTRICTED_FLAGS, classifier_version, text_flags  # noqa: E402,F401

DECISIONS = {
    "accept": "accepted",
    "edit_accept": "edited_accepted",
    "reject": "rejected",
    "history_only": "history_only",
    "defer": "deferred",
    "reopen": "open",
}
BULK_DECISIONS = frozenset({"reject", "history_only", "defer"})
EXPLICIT_CATEGORIES = ("foundational", "high_risk", "contractual", "commercial", "operator_selected")
DEFAULT_GROUPING = "exact"
INACTIVE_STATUSES = ("superseded", "merged")  # replaced; never shown as current candidates
CONFIG_KEYS = (
    "mode",
    "similarity",
    "conflict_similarity",
    "min_occurrences",
    "min_questionnaires",
    "family_overlap",
)


def _restricted_viewer(ctx: Ctx) -> bool:
    """Restricted content needs the explicit restricted-access grant, for administrators too
    (02 §8). An administrator can grant it to themselves; that change is audited."""
    return restriction.can_see_restricted(ctx)


# --- Runs ------------------------------------------------------------------------------------------


def run_out(r: NormalizationRun) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "display_id": r.display_id,
        "status": r.status,
        "mode": r.mode,
        "engine_version": r.engine_version,
        "config": r.config,
        "input_count": r.input_count,
        "stats": r.stats,
        "progress": r.progress if r.status in ACTIVE_RUNS else None,
        "error": r.error,
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        "created_at": r.created_at.isoformat(),
    }


def active_run(db: Session) -> NormalizationRun | None:
    return db.scalars(
        select(NormalizationRun)
        .where(NormalizationRun.status.in_(ACTIVE_RUNS))
        .order_by(NormalizationRun.created_at.desc())
    ).first()


def end_cancelled(ctx: Ctx, run: NormalizationRun) -> None:
    run.status, run.finished_at = "cancelled", utcnow()
    ctx.event("normalization.run_cancelled", "normalization_run", run.id)


def stalled(run: NormalizationRun) -> bool:
    """An active analysis without any progress for this long lost its worker (crash or redeploy)."""
    marks = [run.created_at, run.started_at]
    if run.progress and run.progress.get("at"):
        marks.append(datetime.fromisoformat(run.progress["at"]))
    return utcnow() - max(m for m in marks if m is not None) > STALLED_AFTER


def start_run(
    ctx: Ctx,
    config: dict[str, Any] | None = None,
    *,
    mode: str = "deterministic",
    engine: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Queue an analysis. `extra` is configuration for the AI-assisted one (`sqp.library`)."""
    ctx = history_ctx(ctx)
    db = ctx.db
    db.execute(text("select pg_advisory_xact_lock(hashtext('sqp.normalization_run'))"))
    busy = active_run(db)
    if busy is not None and stalled(busy):
        mark_run_failed(ctx, busy.id, "worker_interrupted")
        db.flush()
        busy = None
    if busy is not None:
        raise conflict(
            "run_in_progress", "Past answers are already being analysed.", {"run_id": str(busy.id)}
        )
    cfg = {k: v for k, v in (config or {}).items() if k in CONFIG_KEYS and v is not None}
    # Grouping default: exact wording after normalization. On the synthetic evaluation the scope-aware
    # grouping was comparable (1-3% fewer proposals, 0-3 material false merges), so the simpler one is the
    # default (docs/evidence/M3.md, baselines). Features still drive conflicts, restrictions and routing.
    cfg.setdefault("mode", DEFAULT_GROUPING)
    cfg |= extra or {}
    run = NormalizationRun(
        display_id=next_display_ids(db, "run_display_seq", "NR", 1)[0],
        status="queued",
        mode=mode,
        engine_version=engine or ENGINE_VERSION,
        config=cfg,
        requested_by=ctx.principal.person_id,
    )
    db.add(run)
    db.flush()
    from sqp.jobs.enqueue import defer
    from sqp.jobs.tasks import build_library, run_normalization

    job = build_library if mode == "ai_assisted" else run_normalization
    defer(db, job, queueing_lock=f"normalization:{run.id}", run_id=str(run.id))
    ctx.event(
        "normalization.run_requested",
        "normalization_run",
        run.id,
        key=f"normalization.run_requested:{run.id}",
        payload={"config": cfg, "mode": mode},
    )
    return run_out(run)


def list_runs(db: Session, limit: int = 20) -> list[dict[str, Any]]:
    return [
        run_out(r)
        for r in db.scalars(
            select(NormalizationRun).order_by(NormalizationRun.created_at.desc()).limit(limit)
        )
    ]


def mark_run_failed(ctx: Ctx, run_id: uuid.UUID, error_type: str) -> None:
    run = ctx.db.get(NormalizationRun, run_id, with_for_update=True)
    if run is None or run.status not in ACTIVE_RUNS:
        return
    run.status, run.finished_at = "failed", utcnow()
    run.error = {
        "code": "run_error",
        "message": "The analysis was interrupted. Nothing from it was stored. Start it again."
        if error_type == "worker_interrupted"
        else f"The analysis failed ({error_type}). Nothing from it was stored.",
    }
    ctx.event(
        "normalization.run_failed",
        "normalization_run",
        run.id,
        key=f"normalization.run_failed:{run.id}",
        payload={"error_type": error_type},
    )


def engine_config(config: dict[str, Any]) -> Config:
    return Config(**{k: config[k] for k in CONFIG_KEYS if k in config})


def load_records(db: Session) -> list[Record]:
    rows = db.execute(
        select(
            AnswerVersion.id,
            AnswerVersion.display_id,
            AnswerVersion.choice,
            AnswerVersion.text,
            Question.text,
            Question.questionnaire_id,
            Questionnaire.customer_name,
            Questionnaire.received_at,
            Question.ordinal,
        )
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .where(AnswerVersion.origin == "historical", Questionnaire.origin == "historical")
        .order_by(AnswerVersion.display_id)
    ).all()
    return [
        Record(
            id=str(av_id),
            questionnaire=str(qn_id),
            question=qtext,
            answer=atext or "",
            choice=choice,
            answered_on=received.date() if received else None,
            customer=customer,
            location=f"{hist} (record {ordinal})",
        )
        for av_id, hist, choice, atext, qtext, qn_id, customer, received, ordinal in rows
    ]


def execute_run(ctx: Ctx, run_id: uuid.UUID, plan: topics.Plan | None = None) -> str:
    """Analyse the imported history and store the result, all in the caller's transaction.

    `plan` supplies topics arranged with AI (`sqp.library`); without it, the engine's own candidates are
    grouped by subject. Restricted wordings always come from the engine, and always stand alone."""
    db = ctx.db
    run = db.get(NormalizationRun, run_id, with_for_update=True)
    if run is None or run.status not in ("queued", "running"):
        if run is not None and run.status == "cancelling" and run.mode == "deterministic":
            end_cancelled(ctx, run)  # stopped before it began
        return run.status if run else "missing"
    watch = Stopwatch()
    run.status, run.started_at = "running", utcnow()
    # Restrictions are carried over from what this replaces, so none may be made or lifted meanwhile.
    restriction.lock(db)
    families = refresh_families(ctx)
    # Classify only new, changed or older-classifier answers (stored per answer; review M5).
    classified = restriction.classify_answers(db)
    records = load_records(db)
    fp = hashlib.sha256(
        (
            "\n".join(
                f"{r.id}:{digest(r.question)}:{digest((r.choice or '') + '|' + r.answer)}" for r in records
            )
            + repr(sorted(run.config.items()))
        ).encode()
    ).hexdigest()
    cfg = engine_config(run.config)
    t0 = Stopwatch()
    result = engine.run(records, cfg)
    engine_ms = t0.ms()

    # Clusters and members.
    cluster_ids = [uuid7() for _ in result.clusters]
    proposed = {p.cluster for p in result.proposals}
    attn = {a.cluster: a.reasons for a in result.attention}
    cluster_rows, member_rows = [], []
    for c in result.clusters:
        members = [result.claims[i] for i in c.claims]
        cluster_rows.append(
            {
                "id": cluster_ids[c.id],
                "run_id": run.id,
                "ordinal": c.id,
                "key": c.key,
                "feature_vector": c.features.as_dict(),
                "cues": c.features.cues,
                "member_count": len(members),
                "distinct_wordings": len(c.digests),
                "occurrences": c.occurrences,
                "questionnaire_family_count": c.questionnaires,
                "newest_source_date": c.newest,
                "oldest_source_date": c.oldest,
                "flags": sorted(c.features.flags),
                "proposed": c.id in proposed,
                "attention": c.id in attn,
                "attention_reasons": list(attn.get(c.id, ())),
                "leader_text": members[0].text if members else "",
            }
        )
        for m in members:
            member_rows.append(
                {
                    "id": uuid7(),
                    "cluster_id": cluster_ids[c.id],
                    "answer_version_id": uuid.UUID(m.record),
                    "sentence_index": int(m.id.rsplit("#", 1)[1]),
                    "claim_text": m.text,
                    "derived": m.derived,
                }
            )
    _bulk(db, Cluster, cluster_rows)
    _bulk(db, ClusterMember, member_rows)
    _bulk(
        db,
        ClusterConflict,
        [
            {
                "id": uuid7(),
                "run_id": run.id,
                "cluster_a_id": cluster_ids[x.a],
                "cluster_b_id": cluster_ids[x.b],
                "kind": x.kind,
                # The detail names both sides' values ("Different retention: 90 days vs 1 year").
                "detail": x.detail,
                "surfaced": x.surfaced,
                "stronger_cluster_id": cluster_ids[x.stronger] if x.stronger is not None else None,
            }
            for x in result.conflicts
        ],
    )

    # Earlier decisions carry over by key; earlier open candidates are superseded. A candidate a reviewer
    # split stays as they left it (its key counts as decided), so a rerun cannot re-propose the sources
    # already moved into the split-off candidate.
    split_from = {
        d
        for derived in db.scalars(
            select(Proposal.derived_from).where(
                Proposal.run_id.is_(None),
                Proposal.cluster_id.is_not(None),
                Proposal.status.notin_(INACTIVE_STATUSES),
            )
        )
        for d in (derived or [])
    }
    restructured = set(
        db.scalars(
            select(Proposal.key).where(Proposal.display_id.in_(split_from), Proposal.run_id.is_not(None))
        )
    )
    topics.lock(db)
    lost = topics.reconcile(db)
    superseded_rows = db.execute(
        update(Proposal)
        .where(
            Proposal.status == "open",
            Proposal.run_id.is_not(None),
            Proposal.route != "explicit",
            Proposal.key.notin_(restructured),
        )
        .values(status="superseded")
        .returning(
            Proposal.id,
            Proposal.key,
            Proposal.flags,
            Proposal.cleared_flags,
            Proposal.topic_id,
            Proposal.digests,
        )
    ).all()
    superseded = len(superseded_rows)
    replaced: dict[uuid.UUID, set[str]] = defaultdict(set, lost)
    were_open: dict[uuid.UUID, list[set[str]]] = defaultdict(list, {i: [x] for i, x in lost.items()})
    bare = keys.sources(db, [r.id for r in superseded_rows if not r.digests])
    for row in superseded_rows:
        if row.topic_id is not None:
            # Stored before its sentences were: they are what its past answers say there now.
            said = set(row.digests or []) or {k for s in bare[row.id] for k in s.now}
            replaced[row.topic_id] |= said
            were_open[row.topic_id].append(said)
    # A replaced open candidate hands its reviewer-set restriction state to its successor: a manual
    # mark stays, and flags cleared as incorrect stay cleared.
    carry = {r.key: ({"manual"} & set(r.flags or []), set(r.cleared_flags or [])) for r in superseded_rows}

    def marks(d: topics.Draft) -> tuple[set[str], set[str]]:
        kept, cleared = carry.get(d.key, (set(), set()))
        if (
            set(d.digests) & marked
            or "manual" not in cleared
            and any(uuid.UUID(m.record) in manual_answers for m in d.claims)
        ):
            kept = kept | {"manual"}
        return kept, cleared - kept

    # Read after the update: a decision committed while this run computed is either visible here or
    # blocks the update above, so it can never be shadowed by a duplicate open candidate.
    decided = restructured | set(
        db.scalars(
            select(Proposal.key).where(
                Proposal.status.notin_(("open", "superseded")), Proposal.run_id.is_not(None)
            )
        )
    )
    by_record = _flags_by_record(result)
    # Answers holding a restricted claim become restricted themselves (stored, sticky).
    restriction.add_flags(db, {uuid.UUID(r): f for r, f in by_record.items()})
    restriction.mark_alike(db)
    marked = restriction.marked_wordings(db)
    manual_answers = set(
        db.scalars(
            select(AnswerRestriction.answer_version_id).where(AnswerRestriction.manual == "restricted")
        )
    )
    reflagged = _reflag_decided(db, by_record, manual_answers, marked)
    questions = {r.id: r.question for r in records}
    drafts = _engine_drafts(result, only_restricted=plan is not None)
    carried = sum(1 for d in drafts if d.key in decided)
    drafts = [d for d in drafts if d.key not in decided]
    for d in drafts:  # what was cleared as incorrect is arranged like any other wording
        d.flags = d.flags - marks(d)[1]
    extra: dict[str, Any] = {}
    groups = topics.by_subject(drafts, result, questions)
    earlier = topics.load_decided(db)
    if plan is not None:
        found = plan(db, result, questions, earlier)
        groups += found.groups
        absorbed = topics.absorb(db, found.absorbed)
        carried += found.settled
        extra = {
            "topics_rare": found.rare,
            "topics_settled_before": found.settled,
            "wordings_recognized": sum(x["wordings"] for x in absorbed),
            "recognized": absorbed[:200],
        }
    groups += topics.still_open(db, result, groups, were_open, {k for d in earlier for k in d.digests})
    for d in (d for g in groups for d in g.drafts):
        kept, cleared = marks(d)
        d.flags = (d.flags | kept) - cleared
    groups = topics.set_apart(groups, questions)
    topic_ids, topic_stats = topics.store(
        db, run.id, groups, max((r.answered_on for r in records if r.answered_on), default=None), replaced
    )
    displays = iter(next_display_ids(db, "proposal_display_seq", "C", sum(len(g.drafts) for g in groups)))
    prop_rows, source_rows = [], []
    for g, topic_id in zip(groups, topic_ids, strict=True):
        for d in g.drafts:
            pid = uuid7()
            prop_rows.append(
                {
                    "id": pid,
                    "display_id": next(displays),
                    "run_id": run.id,
                    "cluster_id": cluster_ids[d.cluster],
                    "topic_id": topic_id,
                    "key": d.key,
                    "kind": d.kind,
                    "route": d.route,
                    "explicit_reason": None,
                    "proposed_statement": d.statement,
                    "edited_statement": None,
                    "wording_source_id": uuid.UUID(d.wording.record),
                    "notes": d.notes,
                    "priority": d.priority,
                    "details": d.details,
                    "digests": d.digests,
                    "flags": sorted(d.flags),
                    "cleared_flags": sorted(marks(d)[1]),
                    "classifier_version": classifier_version(),
                    "status": "open",
                    "decision_reason": None,
                    "derived_from": [],
                    "revision": 0,
                }
            )
            reps = set(d.representatives)
            for m in d.claims:
                source_rows.append(
                    {
                        "id": uuid7(),
                        "proposal_id": pid,
                        "answer_version_id": uuid.UUID(m.record),
                        "sentence_index": int(m.id.rsplit("#", 1)[1]),
                        "claim_text": m.text,
                        "representative": m.id in reps,
                    }
                )
    _bulk(db, Proposal, prop_rows)
    _bulk(db, ProposalSource, source_rows)
    for topic_id in sorted({p.topic_id for p in reflagged if p.topic_id is not None}):
        topics.part(db, topic_id)  # made by hand and now restricted: it can't stay beside the others

    stats = dict(result.stats)
    stats.pop("skipped_tokens", None)
    stats.update(
        {
            "skipped_tokens": len(result.bounds.skipped_tokens),
            "families_refresh": families,
            "carried_over_decisions": carried,
            "decided_candidates_newly_restricted": len(reflagged),
            "answers_classified": classified,
            "superseded_open_candidates": superseded,
            "proposals_created": sum(1 for r in prop_rows if r["route"] != "attention"),
            "attention_created": sum(1 for r in prop_rows if r["route"] == "attention"),
            "engine_ms": engine_ms,
            "total_ms": watch.ms(),
            "model_calls": 0,
            **topic_stats,
            **extra,
        }
    )
    run.stats, run.input_count, run.input_fingerprint = stats, len(records), fp
    run.status, run.finished_at = "completed", utcnow()
    ctx.event(
        "normalization.run_completed",
        "normalization_run",
        run.id,
        key=f"normalization.run_completed:{run.id}",
        payload={
            k: stats[k]
            for k in (
                "records",
                "claims",
                "clusters",
                "proposals_created",
                "attention_created",
                "conflicts_recorded",
                "engine_ms",
                "total_ms",
            )
        },
    )
    return "completed"


def _engine_drafts(result: engine.Result, *, only_restricted: bool) -> list[topics.Draft]:
    """The engine's candidates and attention items as statements to propose."""
    out = []
    if not only_restricted:
        for p in result.proposals:
            c = result.clusters[p.cluster]
            members = [result.claims[i] for i in c.claims]
            out.append(
                topics.Draft(
                    key=p.key,
                    route=p.route,
                    statement=as_sentence(p.wording),
                    wording=next(m for m in members if m.id == p.wording_claim),
                    claims=members,
                    cluster=c.id,
                    representatives=p.representatives,
                    flags=set(p.flags),
                    priority=p.priority,
                    digests=list(c.digests),
                    notes=p.notes,
                    details=topics.rules_details(members),
                )
            )
    for a in result.attention:
        c = result.clusters[a.cluster]
        if only_restricted and not topics.KEPT_OUT & set(a.reasons):
            continue
        members = [result.claims[i] for i in c.claims]
        rel = [x for x in result.conflicts if a.cluster in (x.a, x.b) and x.surfaced]
        out.append(
            topics.Draft(
                key="A" + c.key,
                route="attention",
                statement=as_sentence(members[0].text),
                wording=members[0],
                claims=members,
                cluster=c.id,
                representatives=engine._representatives(members),
                flags=set(c.features.flags) | set(a.reasons),
                priority={
                    "occurrences": c.occurrences,
                    "questionnaires": c.questionnaires,
                    "sources": len(c.claims),
                    "distinct_wordings": len(c.digests),
                    "newest": c.newest.isoformat() if c.newest else None,
                    "contradictions": len(rel),
                    "flags": sorted(c.features.flags),
                    "reasons": list(a.reasons),
                },
                digests=list(c.digests),
                details=topics.rules_details(members),
                notes=[_ATTENTION_NOTE.get(r, r.replace("_", " ")) for r in a.reasons],
                kind="conflict"
                if {"contradiction", "value_conflict", "overstatement"} & set(a.reasons)
                else "new_item",
            )
        )
    return out


_ATTENTION_NOTE = {
    "sensitive": (
        "May contain sensitive detail (internal names, versions, known gaps). Kept out of "
        "reusable candidates."
    ),
    "customer_commitment": (
        "Reads like a commitment to a specific customer or a contractual term. Never "
        "generalized automatically."
    ),
    "embedded_instructions": "Contains text addressed to an automated system. Kept as inert history.",
    "contradiction": "Contradicted by other historical answers.",
    "value_conflict": "Other historical answers give a different value.",
    "overstatement": "Other historical answers limit or contradict a universal statement.",
}


def _bulk(db: Session, model: Any, rows: list[dict[str, Any]], n: int = 2000) -> None:
    for i in range(0, len(rows), n):
        db.execute(insert(model), rows[i : i + n])


# --- Review queue ----------------------------------------------------------------------------------


def _hist_context(db: Session, av_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    if not av_ids:
        return {}
    rows = db.execute(
        select(
            AnswerVersion.id,
            AnswerVersion.display_id,
            AnswerVersion.choice,
            AnswerVersion.text,
            Question.text,
            Question.display_id,
            Questionnaire.display_id,
            Questionnaire.title,
            Questionnaire.customer_name,
            Questionnaire.received_at,
            Questionnaire.family_id,
            Questionnaire.id,
        )
        .join(Question, Question.id == AnswerVersion.question_id)
        .join(Questionnaire, Questionnaire.id == Question.questionnaire_id)
        .where(AnswerVersion.id.in_(av_ids))
    ).all()
    return {
        r[0]: {
            "hist_id": r[1],
            "choice": r[2],
            "answer": r[3],
            "question": r[4],
            "question_id": r[5],
            "questionnaire": r[6],
            "questionnaire_title": r[7],
            "customer": r[8],
            "date": r[9].date().isoformat() if r[9] else None,
            "family": str(r[10]) if r[10] else None,
            "questionnaire_id": str(r[11]),
        }
        for r in rows
    }


def _flags_by_record(result: engine.Result) -> dict[str, set[str]]:
    by_record: dict[str, set[str]] = defaultdict(set)
    for cl in result.clusters:
        fl = RESTRICTED_FLAGS & set(cl.features.flags)
        if fl:
            for i in cl.claims:
                by_record[result.claims[i].record] |= fl
    return by_record


def _reflag_decided(
    db: Session, by_record: dict[str, set[str]], manual_answers: set[uuid.UUID], marked: set[str]
) -> list[Proposal]:
    """Every active candidate not replaced by this run (decided ones, and open promoted, split or merged
    ones) is carried over, so its flags must follow what this run knows about its sources; a decision
    never freezes a classification (review M3.1-R2). Flags are only ever added, never ones a reviewer
    cleared as incorrect. Claim wording is re-read only for candidates stamped with an older classifier
    version, so unchanged candidates cost no lexicon work on later runs (review M5)."""
    version = classifier_version()
    rows = db.execute(
        select(
            Proposal.id,
            Proposal.classifier_version,
            ProposalSource.answer_version_id,
            ProposalSource.claim_text,
        )
        .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
        .where(Proposal.status.notin_(INACTIVE_STATUSES))
    ).all()
    add: dict[uuid.UUID, set[str]] = defaultdict(set)
    stale: set[uuid.UUID] = set()
    for pid, pver, av_id, claim in rows:
        add[pid] |= by_record.get(str(av_id), set())
        if av_id in manual_answers:
            add[pid].add("manual")
        if pver != version:
            stale.add(pid)
            add[pid] |= text_flags(claim, None)
    says = {
        pid: set(digests)
        for pid, digests in db.execute(
            select(Proposal.id, Proposal.digests).where(Proposal.status.notin_(INACTIVE_STATUSES))
        )
    }
    changed = []
    for pid, new_flags in add.items():
        if not new_flags and not says[pid] & marked:
            continue
        p = db.get(Proposal, pid)
        if p is None:
            continue
        new_flags = new_flags - set(p.cleared_flags) | ({"manual"} if says[pid] & marked else set())
        if not new_flags <= set(p.flags):
            p.flags = sorted(set(p.flags) | new_flags)
            changed.append(p)
    if stale:
        db.execute(update(Proposal).where(Proposal.id.in_(stale)).values(classifier_version=version))
    return changed


def _text_restricted(text: str | None, customer: str | None) -> list[str]:
    """Restricted flags read from wording alone (reviewer-written text): the engine's lexicon."""
    return sorted(text_flags(text, customer))


def _redact(ctx: Ctx, flags: list[str]) -> bool:
    return bool(RESTRICTED_FLAGS & set(flags)) and not _restricted_viewer(ctx)


def _restricted_answers(db: Session, rows: list[tuple[uuid.UUID, str | None, str | None]]) -> set[uuid.UUID]:
    """Answers (id, text, customer) a viewer without restricted access must not see, from the stored
    restriction state: classified restricted, manually marked, or not classified yet. Unknown is not
    permission. No classifier runs here, so viewing costs one query."""
    return restriction.restricted_answer_ids(db, [r[0] for r in rows])


def proposal_summary(ctx: Ctx, p: Proposal, sources: list[ProposalSource] | None = None) -> dict[str, Any]:
    redacted = _redact(ctx, p.flags)
    reps = [s for s in (sources or []) if s.representative]
    ctxmap = _hist_context(ctx.db, [s.answer_version_id for s in reps])
    return {
        "id": str(p.id),
        "display_id": p.display_id,
        "route": p.route,
        "kind": p.kind,
        "status": p.status,
        "statement": None if redacted else (p.edited_statement or p.proposed_statement),
        "proposed_statement": None if redacted else p.proposed_statement,
        "edited_statement": None if redacted else p.edited_statement,
        "redacted": redacted,
        "notes": p.notes,
        "priority": p.priority,
        "flags": p.flags,
        # Free text written by a restricted reviewer about restricted wording: hidden with it.
        "explicit_reason": None if redacted else p.explicit_reason,
        "decision_reason": None if redacted else p.decision_reason,
        "derived_from": p.derived_from,
        "revision": p.revision,
        "decided_at": p.decided_at.isoformat() if p.decided_at else None,
        "representatives": [
            {
                "claim": None if redacted else s.claim_text,
                **{
                    k: v
                    for k, v in ctxmap.get(s.answer_version_id, {}).items()
                    if k in ("hist_id", "questionnaire", "customer", "date")
                },
            }
            for s in reps
        ],
        # Labelled for the UI: what this is and what it is not.
        "standing": (
            "Candidate from historical answers. Not verified, not authorized for disclosure, not "
            "usable for drafting."
        ),
    }


_LANE_ROUTES = {"proposals": ("recurrence", "explicit", "live_demand"), "attention": ("attention",)}
_SORTS = {
    "demand": lambda p: (
        -int(p.priority.get("questionnaires", 0)),
        -int(p.priority.get("occurrences", 0)),
        p.display_id,
    ),
    "conflicts": lambda p: (
        -int(p.priority.get("contradictions", 0)),
        -int(p.priority.get("questionnaires", 0)),
        p.display_id,
    ),
    "newest": lambda p: (str(p.priority.get("newest") or ""), p.display_id),
    "id": lambda p: p.display_id,
}


def queue(
    ctx: Ctx,
    lane: str = "proposals",
    status: str = "open",
    sort: str = "demand",
    limit: int = 50,
    offset: int = 0,
    flag: str | None = None,
) -> dict[str, Any]:
    db = ctx.db
    routes = _LANE_ROUTES.get(lane)
    if routes is None:
        raise ServiceError(422, "bad_lane", "Unknown lane.")
    stmt = select(Proposal).where(Proposal.route.in_(routes))
    if status != "all":
        stmt = stmt.where(Proposal.status == status)
    else:
        stmt = stmt.where(Proposal.status.notin_(INACTIVE_STATUSES))
    if flag:
        stmt = stmt.where(Proposal.flags.contains([flag]))
    props = list(db.scalars(stmt))
    key = _SORTS.get(sort, _SORTS["demand"])
    props.sort(key=key, reverse=(sort == "newest"))
    page = props[offset : offset + limit]
    srcs: dict[uuid.UUID, list[ProposalSource]] = defaultdict(list)
    if page:
        for s in db.scalars(
            select(ProposalSource).where(
                ProposalSource.proposal_id.in_([p.id for p in page]), ProposalSource.representative.is_(True)
            )
        ):
            srcs[s.proposal_id].append(s)
    counts = dict(
        db.execute(
            select(Proposal.route, func.count()).where(Proposal.status == "open").group_by(Proposal.route)
        ).all()
    )
    return {
        "total": len(props),
        "items": [proposal_summary(ctx, p, srcs[p.id]) for p in page],
        "open_counts": {
            "proposals": sum(int(counts.get(r, 0)) for r in _LANE_ROUTES["proposals"]),
            "attention": int(counts.get("attention", 0)),
        },
    }


def _proposal(db: Session, pid: uuid.UUID, *, lock: bool = False) -> Proposal:
    if lock:
        db.flush()  # reading it again must not undo what this request has changed
    p = db.get(Proposal, pid, with_for_update=lock, populate_existing=lock)
    if p is None:
        raise not_found("Suggestion")
    return p


def get_proposal(ctx: Ctx, pid: uuid.UUID) -> dict[str, Any]:
    db = ctx.db
    p = _proposal(db, pid)
    sources = list(
        db.scalars(
            select(ProposalSource)
            .where(ProposalSource.proposal_id == p.id)
            .order_by(ProposalSource.answer_version_id, ProposalSource.sentence_index)
        )
    )
    out = proposal_summary(ctx, p, sources)
    redacted = out["redacted"]
    hist = _hist_context(db, list({s.answer_version_id for s in sources}))
    # A source's whole answer can hold other sentences that are restricted even when this candidate
    # is not (review M3.1-R1): each answer is judged on its own, as search does.
    hidden_answers = (
        set()
        if _restricted_viewer(ctx)
        else _restricted_answers(db, [(av, h.get("answer"), h.get("customer")) for av, h in hist.items()])
    )
    out["sources"] = [
        {
            "claim": None if redacted else s.claim_text,
            "sentence_index": s.sentence_index,
            "representative": s.representative,
            "answer_redacted": redacted or s.answer_version_id in hidden_answers,
            **(
                {
                    k: v
                    for k, v in hist.get(s.answer_version_id, {}).items()
                    if not (redacted or s.answer_version_id in hidden_answers)
                    or k not in ("answer", "choice")
                }
            ),
        }
        for s in sorted(
            sources,
            key=lambda s: (
                hist.get(s.answer_version_id, {}).get("date") or "",
                hist.get(s.answer_version_id, {}).get("hist_id") or "",
            ),
            reverse=True,
        )
    ]
    out["source_count"] = len(sources)
    out["questionnaire_count"] = len({h.get("questionnaire") for h in hist.values()})
    cluster = db.get(Cluster, p.cluster_id) if p.cluster_id else None
    # Features and cues quote the wording (matched terms, values, scope phrases): hidden with it.
    out["features"] = (
        {
            "inferred_from_wording": cluster.feature_vector,
            "cues": cluster.cues,
            "basis": "Lexicon rules over the source wording; not a judgement of truth.",
        }
        if cluster and not redacted
        else None
    )
    out["related"] = _related(ctx, cluster, this_redacted=redacted) if cluster else []
    return out


def _related(ctx: Ctx, cluster: Cluster, *, this_redacted: bool = False) -> list[dict[str, Any]]:
    db = ctx.db
    rows = db.scalars(
        select(ClusterConflict).where(
            ClusterConflict.run_id == cluster.run_id,
            or_(ClusterConflict.cluster_a_id == cluster.id, ClusterConflict.cluster_b_id == cluster.id),
            ClusterConflict.kind != "scope_variant",
        )
    ).all()
    out = []
    for x in rows:
        other_id = x.cluster_b_id if x.cluster_a_id == cluster.id else x.cluster_a_id
        other = db.get(Cluster, other_id)
        if other is None:
            continue
        other_prop = db.scalars(
            select(Proposal).where(Proposal.cluster_id == other_id, Proposal.status.notin_(INACTIVE_STATUSES))
        ).first()
        # The other side is restricted if its run-time flags say so, if its candidate is restricted
        # (manual marks included), or if any of its source answers is restricted in the stored state.
        redacted = not _restricted_viewer(ctx) and (
            bool(RESTRICTED_FLAGS & set(other.flags))
            or bool(other_prop is not None and RESTRICTED_FLAGS & set(other_prop.flags))
            or bool(
                restriction.restricted_answer_ids(
                    db,
                    db.scalars(
                        select(ClusterMember.answer_version_id).where(ClusterMember.cluster_id == other_id)
                    ),
                )
            )
        )
        samples = db.execute(
            select(ClusterMember.claim_text, AnswerVersion.display_id)
            .join(AnswerVersion, AnswerVersion.id == ClusterMember.answer_version_id)
            .where(ClusterMember.cluster_id == other_id)
            .limit(3)
        ).all()
        out.append(
            {
                "kind": x.kind,
                # The detail names both sides' values ("Different retention: 90 days vs 1 year").
                "detail": "Details hidden: restricted content." if (redacted or this_redacted) else x.detail,
                "surfaced": x.surfaced,
                "this_is_stronger": x.stronger_cluster_id == cluster.id if x.stronger_cluster_id else None,
                "other": {
                    "statement": None if redacted else other.leader_text,
                    "features": None if (redacted or this_redacted) else other.feature_vector,
                    "sources": other.member_count,
                    "questionnaires": other.questionnaire_family_count,
                    "candidate": {
                        "id": str(other_prop.id),
                        "display_id": other_prop.display_id,
                        "status": other_prop.status,
                    }
                    if other_prop
                    else None,
                    "examples": [] if redacted else [{"claim": c, "hist_id": h} for c, h in samples],
                },
            }
        )
    order = {"contradiction": 0, "value_conflict": 1, "overstatement": 2, "stronger_weaker": 3, "outdated": 4}
    out.sort(key=lambda r: order.get(str(r["kind"]), 9))
    return out


# --- Decisions -------------------------------------------------------------------------------------


def _check_revision(p: Proposal, revision: int | None) -> None:
    if revision is not None and revision != p.revision:
        raise conflict(
            "stale_candidate", "Someone changed this suggestion. Reload it.", {"revision": p.revision}
        )


def decide(
    ctx: Ctx,
    pid: uuid.UUID,
    action: str,
    *,
    revision: int | None,
    statement: str | None = None,
    reason: str | None = None,
    bulk: bool = False,
) -> dict[str, Any]:
    ctx = history_ctx(ctx)
    db = ctx.db
    if action not in DECISIONS:
        raise ServiceError(422, "bad_action", "Unknown decision.")
    beside = db.scalar(select(Proposal.topic_id).where(Proposal.id == pid))
    if beside is not None:  # a decision before its suggestions, everywhere: otherwise two people can deadlock
        topics.hold(db, [beside])
    p = _proposal(db, pid, lock=True)
    _check_revision(p, revision)
    if p.status in INACTIVE_STATUSES:
        raise conflict("superseded", "A newer analysis or a merge replaced this suggestion.")
    if _redact(ctx, list(p.flags)):
        # Nobody decides on wording they cannot read (and edit_accept would let them probe it).
        raise ServiceError(
            403, "restricted_content", "Deciding on restricted content needs restricted access."
        )
    if action == "reopen":
        if p.status == "open":
            raise conflict("already_open", "This suggestion is already open.")
    elif p.status != "open":
        raise conflict("already_decided", "This suggestion was already decided. Reopen it first.")
    if action == "edit_accept":
        s = (statement or "").strip()
        if not s:
            raise ServiceError(422, "statement_required", "Enter the corrected statement.")
        if s == p.proposed_statement.strip():
            raise ServiceError(
                422, "statement_unchanged", "The statement is unchanged; accept it as proposed instead."
            )
        if len(s) > 4000:
            raise ServiceError(422, "statement_too_long", "Keep the statement under 4,000 characters.")
        p.edited_statement = s
        # Reviewer-written text is classified like any other wording (review M3.1-R6).
        p.flags = sorted(set(p.flags) | set(_text_restricted(s, None)))
    if action in ("accept", "edit_accept") and p.route == "attention" and not (reason or "").strip():
        raise ServiceError(422, "reason_required", "Say why this flagged answer should be suggested.")
    previous = p.status
    p.status = DECISIONS[action]
    p.decision_reason = (reason or "").strip()[:2000] or None
    p.decided_by = None if action == "reopen" else ctx.principal.person_id
    p.decided_at = None if action == "reopen" else utcnow()
    if action == "reopen":
        p.edited_statement = None
    p.revision += 1
    topics.sync(db, p.topic_id, ctx.principal.person_id)
    ctx.event(
        "candidate.decided",
        "proposal",
        p.id,
        key=f"candidate.decided:{p.id}:{p.revision}",
        category="audit",
        payload={
            "decision": p.status,
            "previous": previous,
            "route": p.route,
            "bulk": bulk,
            "edited": action == "edit_accept",
            "sources": int(p.priority.get("sources", 0)),
            "flags": p.flags,
        },
    )
    return proposal_summary(ctx, p)


def bulk_decide(ctx: Ctx, ids: list[uuid.UUID], action: str, reason: str | None = None) -> dict[str, Any]:
    if action not in BULK_DECISIONS:
        raise ServiceError(
            422,
            "bulk_not_allowed",
            "Only keep-as-history, reject and defer can be applied in bulk; accepting needs a review of "
            "each candidate.",
        )
    if len(ids) > 200:
        raise ServiceError(422, "too_many", "Decide at most 200 suggestions at a time.")
    done, skipped = [], []
    for pid in ids:
        p = ctx.db.get(Proposal, pid)
        if p is None:
            skipped.append({"id": str(pid), "reason": "not_found"})
        elif p.route == "attention" or p.kind == "conflict":
            skipped.append(
                {"id": str(pid), "display_id": p.display_id, "reason": "needs_individual_decision"}
            )
        elif p.status != "open":
            skipped.append({"id": str(pid), "display_id": p.display_id, "reason": "not_open"})
        elif _redact(ctx, list(p.flags)):
            skipped.append({"id": str(pid), "display_id": p.display_id, "reason": "restricted_content"})
        else:
            decide(ctx, pid, action, revision=None, reason=reason, bulk=True)
            done.append(p.display_id)
    return {"decided": done, "skipped": skipped}


def _new_from_sources(
    ctx: Ctx,
    sources: list[ProposalSource],
    *,
    statement: str,
    route: str,
    reason: str,
    derived_from: list[str],
    flags: list[str],
    notes: list[str],
    run_id: uuid.UUID | None,
    cluster_id: uuid.UUID | None,
) -> Proposal:
    db = ctx.db
    hist = _hist_context(db, list({s.answer_version_id for s in sources}))
    fams = {h.get("family") for h in hist.values()}
    dates = sorted(d for h in hist.values() if (d := h.get("date")))
    said = _keys(db, sources)
    key = topics.stable_key(said)
    p = Proposal(
        display_id=next_display_ids(db, "proposal_display_seq", "C", 1)[0],
        run_id=run_id,
        cluster_id=cluster_id,
        key=("X" + key)[:40] if run_id is None else key,
        kind="new_item",
        route=route,
        explicit_reason=reason,
        proposed_statement=statement,
        wording_source_id=sources[0].answer_version_id if sources else None,
        notes=notes,
        priority={
            "occurrences": len(
                {
                    (h.get("family"), s.claim_text)
                    for s in sources
                    for h in [hist.get(s.answer_version_id, {})]
                }
            ),
            "questionnaires": len(fams),
            "sources": len(sources),
            "distinct_wordings": len({digest(s.claim_text) for s in sources}),
            "newest": dates[-1] if dates else None,
            "contradictions": 0,
            "flags": flags,
        },
        flags=flags,
        status="open",
        derived_from=derived_from,
        digests=sorted(said),
        revision=0,
    )
    db.add(p)
    db.flush()
    return p


def _keys(db: Session, sources: list[ProposalSource]) -> set[str]:
    """What these past answers say, as an analysis recognizes it: a bare "No" is not its "Yes"."""
    rows = {
        r[0]: r[1:]
        for r in db.execute(
            select(AnswerVersion.id, Question.text, AnswerVersion.choice, AnswerVersion.text)
            .join(Question, Question.id == AnswerVersion.question_id)
            .where(AnswerVersion.id.in_({s.answer_version_id for s in sources}))
        )
    }
    return {engine.claim_keys(*rows[s.answer_version_id], s.claim_text)[0] for s in sources}


def _copy_sources(db: Session, pid: uuid.UUID, sources: list[ProposalSource]) -> None:
    seen = set()
    rows = []
    for s in sources:
        k = (s.answer_version_id, s.sentence_index)
        if k in seen:
            continue
        seen.add(k)
        rows.append(
            {
                "id": uuid7(),
                "proposal_id": pid,
                "answer_version_id": s.answer_version_id,
                "sentence_index": s.sentence_index,
                "claim_text": s.claim_text,
                "representative": s.representative,
            }
        )
    _bulk(db, ProposalSource, rows)


def split(
    ctx: Ctx, pid: uuid.UUID, source_hist_ids: list[str], revision: int | None, statement: str | None = None
) -> dict[str, Any]:
    """Move some sources into a new candidate: for groups that mixed statements that should differ."""
    ctx = history_ctx(ctx)
    db = ctx.db
    topics.hold(db, [db.scalar(select(Proposal.topic_id).where(Proposal.id == pid))])
    p = _proposal(db, pid, lock=True)
    _check_revision(p, revision)
    if p.status != "open":
        raise conflict("already_decided", "Only an open suggestion can be split.")
    if _redact(ctx, list(p.flags)):
        raise ServiceError(
            403, "restricted_content", "Restructuring restricted content needs restricted access."
        )
    sources = list(db.scalars(select(ProposalSource).where(ProposalSource.proposal_id == p.id)))
    hist = _hist_context(db, list({s.answer_version_id for s in sources}))
    wanted = set(source_hist_ids)
    moving = [
        s
        for s in sources
        if f"{hist.get(s.answer_version_id, {}).get('hist_id')}#{s.sentence_index}" in wanted
        or hist.get(s.answer_version_id, {}).get("hist_id") in wanted
    ]
    if not moving or len(moving) == len(sources):
        raise ServiceError(422, "bad_split", "Choose some, but not all, of the sources to split off.")
    new = _new_from_sources(
        ctx,
        moving,
        statement=(statement or "").strip() or as_sentence(moving[0].claim_text),
        route=p.route,
        reason=f"Split from {p.display_id}",
        derived_from=[p.display_id],
        flags=sorted(set(p.flags) | set(_text_restricted(statement, None))),
        notes=["Split off by a reviewer; check the wording against these sources."],
        run_id=None,
        cluster_id=p.cluster_id,
    )
    _copy_sources(db, new.id, moving)
    topics.attach(db, new, new.proposed_statement, beside=p.topic_id)
    moved = {s.id for s in moving}
    for s in sources:
        if s.id in moved:
            db.delete(s)
    p.priority = {**p.priority, "sources": len(sources) - len(moving)}
    p.revision += 1
    ctx.event(
        "candidate.split",
        "proposal",
        p.id,
        category="audit",
        payload={"into": new.display_id, "moved": len(moving), "remaining": len(sources) - len(moving)},
    )
    return {"original": proposal_summary(ctx, p), "new": proposal_summary(ctx, new)}


_HARD = ("polarity", "modality", "quantifier", "scope", "entities", "values", "party", "timing")


def merge(
    ctx: Ctx, ids: list[uuid.UUID], statement: str, acknowledge_differences: bool = False
) -> dict[str, Any]:
    """Merge candidates. Refused while their inferred features differ, unless the reviewer has seen the
    differences and confirms; merging never picks the strongest wording for you."""
    ctx = history_ctx(ctx)
    db = ctx.db
    if len(set(ids)) < 2:
        raise ServiceError(422, "bad_merge", "Choose at least two suggestions.")
    if not statement.strip():
        raise ServiceError(422, "statement_required", "Write what the merged statement says.")
    topics.hold(db, list(db.scalars(select(Proposal.topic_id).where(Proposal.id.in_(ids)))))
    props = [_proposal(db, i, lock=True) for i in sorted(set(ids))]
    if any(p.status != "open" for p in props):
        raise conflict("already_decided", "Only open suggestions can be merged.")
    if any(p.route == "attention" for p in props):
        raise conflict("attention_item", "Decide flagged answers one by one. They can't be merged.")
    if any(_redact(ctx, list(p.flags)) for p in props):
        raise ServiceError(
            403, "restricted_content", "Restructuring restricted content needs restricted access."
        )
    vectors = {}
    for p in props:
        c = db.get(Cluster, p.cluster_id) if p.cluster_id else None
        vectors[p.display_id] = c.feature_vector if c else {}
    differences = {
        k: {d: v.get(k) for d, v in vectors.items()}
        for k in _HARD
        if len({repr(v.get(k)) for v in vectors.values()}) > 1
    }
    if differences and not acknowledge_differences:
        raise conflict(
            "merge_differences",
            "These statements say different things. Look at the differences, then confirm the merge "
            "or keep them apart.",
            {"differences": differences},
        )
    sources = list(
        db.scalars(select(ProposalSource).where(ProposalSource.proposal_id.in_([p.id for p in props])))
    )
    flags = sorted({f for p in props for f in p.flags} | set(_text_restricted(statement, None)))
    new = _new_from_sources(
        ctx,
        sources,
        statement=statement.strip(),
        route="explicit",
        reason="Merged by a reviewer from " + ", ".join(p.display_id for p in props),
        derived_from=[p.display_id for p in props],
        flags=flags,
        notes=[
            "Merged by a reviewer"
            + (" despite differences in: " + ", ".join(differences) if differences else "")
            + ". Confirm the statement holds for every source."
        ],
        run_id=None,
        cluster_id=None,
    )
    _copy_sources(db, new.id, sources)
    home = next((p.topic_id for p in props if p.topic_id), None)
    topics.attach(db, new, new.proposed_statement, beside=home)
    for p in props:
        p.status, p.revision = "merged", p.revision + 1
    for tid in sorted({p.topic_id for p in props if p.topic_id}):
        topics.sync(db, tid, ctx.principal.person_id)
    ctx.event(
        "candidate.merged",
        "proposal",
        new.id,
        category="audit",
        payload={
            "from": [p.display_id for p in props],
            "differences": sorted(differences),
            "sources": len(sources),
        },
    )
    return proposal_summary(ctx, new)


def promote(
    ctx: Ctx, answer_version_id: uuid.UUID, category: str, reason: str, sentence_index: int | None = None
) -> dict[str, Any]:
    """Explicit route: make a candidate from rare but important history (M3 §7), with a stated reason."""
    ctx = history_ctx(ctx)
    db = ctx.db
    if category not in EXPLICIT_CATEGORIES:
        raise ServiceError(422, "bad_category", "Choose why this should be reviewed.")
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Say why this should be reviewed.")
    av = db.get(AnswerVersion, answer_version_id)
    if av is None or av.origin != "historical":
        raise not_found("Historical answer")
    customer = db.scalar(
        select(Questionnaire.customer_name)
        .join(Question, Question.questionnaire_id == Questionnaire.id)
        .where(Question.id == av.question_id)
    )
    in_restricted = db.scalars(
        select(Cluster.flags)
        .join(ClusterMember, ClusterMember.cluster_id == Cluster.id)
        .where(ClusterMember.answer_version_id == av.id, Cluster.flags.overlap(list(RESTRICTED_FLAGS)))
    ).all()
    state = db.get(AnswerRestriction, av.id)
    flags = sorted(
        set(_text_restricted(av.text, customer))
        | {f for fl in in_restricted for f in fl if f in RESTRICTED_FLAGS}
        | (set(state.flags) - set(state.cleared_flags) if state else set())
        | ({"manual"} if state is not None and state.manual == "restricted" else set())
    )
    # An unclassified answer counts as restricted too (unknown is not permission).
    if (flags or state is None or state.restricted) and not _restricted_viewer(ctx):
        raise ServiceError(403, "restricted_content", "Promoting restricted content needs restricted access.")
    # Validated after the restriction check, so the errors reveal nothing about restricted answers.
    claims = split_claims(av.text or "") or ([av.text] if (av.text or "").strip() else [])
    if not claims:
        raise ServiceError(422, "no_statement", "This answer has no statement to promote (choice only).")
    idx = sentence_index or 1
    if idx < 1 or idx > len(claims):
        raise ServiceError(422, "bad_sentence", "That sentence does not exist in this answer.")
    existing = db.execute(
        select(Proposal.display_id)
        .join(ProposalSource, ProposalSource.proposal_id == Proposal.id)
        .where(
            ProposalSource.answer_version_id == av.id,
            ProposalSource.sentence_index == idx,
            Proposal.status == "open",
        )
    ).first()
    if existing:
        raise conflict("already_a_candidate", f"This is already waiting for review ({existing[0]}).")
    src = ProposalSource(
        answer_version_id=av.id, sentence_index=idx, claim_text=claims[idx - 1], representative=True
    )
    new = _new_from_sources(
        ctx,
        [src],
        statement=as_sentence(claims[idx - 1]),
        route="explicit",
        reason=f"{category.replace('_', ' ')}: {reason.strip()[:1000]}",
        derived_from=[av.display_id or str(av.id)],
        flags=flags,
        notes=["Selected by a reviewer from history; recurrence was not required. One source only."],
        run_id=None,
        cluster_id=None,
    )
    _copy_sources(db, new.id, [src])
    asked = db.scalar(select(Question.text).where(Question.id == av.question_id))
    topics.attach(db, new, asked or new.proposed_statement)
    ctx.event(
        "candidate.promoted",
        "proposal",
        new.id,
        category="audit",
        payload={"category": category, "hist_id": av.display_id},
    )
    return proposal_summary(ctx, new)


# --- Coverage --------------------------------------------------------------------------------------


def coverage(ctx: Ctx) -> dict[str, Any]:
    """Where every historical claim of the latest run stands now, reconciled to source records."""
    db = ctx.db
    run = db.scalars(
        select(NormalizationRun)
        .where(NormalizationRun.status == "completed")
        .order_by(NormalizationRun.finished_at.desc())
    ).first()
    if run is None:
        return {"run": None}
    total_answers = run.input_count
    members = db.execute(
        select(
            ClusterMember.answer_version_id,
            ClusterMember.sentence_index,
            Cluster.proposed,
            Cluster.attention,
            Cluster.feature_vector,
            Cluster.id,
        )
        .join(Cluster, Cluster.id == ClusterMember.cluster_id)
        .where(Cluster.run_id == run.id)
    ).all()
    status_of: dict[tuple[uuid.UUID, int], str] = {}
    for av_id, idx, status, _route in db.execute(
        select(
            ProposalSource.answer_version_id, ProposalSource.sentence_index, Proposal.status, Proposal.route
        )
        .join(Proposal, Proposal.id == ProposalSource.proposal_id)
        .where(Proposal.status.notin_(INACTIVE_STATUSES))
    ):
        prev = status_of.get((av_id, idx))
        rank = {
            "accepted": 0,
            "edited_accepted": 1,
            "open": 2,
            "deferred": 3,
            "history_only": 4,
            "rejected": 5,
        }
        if prev is None or rank.get(status, 9) < rank.get(prev, 9):
            status_of[(av_id, idx)] = status
    buckets: dict[str, int] = defaultdict(int)
    for av_id, idx, _proposed, _attention, _fv, _cid in members:
        st = status_of.get((av_id, idx))
        if st == "accepted":
            buckets["accepted_as_stated"] += 1
        elif st == "edited_accepted":
            buckets["accepted_after_correction"] += 1
        elif st == "open":
            buckets["awaiting_review"] += 1
        elif st == "deferred":
            buckets["deferred"] += 1
        elif st in ("history_only", "rejected"):
            buckets["kept_as_history_or_rejected"] += 1
        elif _attention:
            buckets["needs_scope_or_contradiction_review"] += 1
        else:
            buckets["history_only_never_proposed"] += 1
    answers_with_claims = len({m[0] for m in members})
    excluded = run.stats.get("excluded_by_reason", {})
    return {
        "run": run_out(run),
        "answers": total_answers,
        "answers_with_claims": answers_with_claims,
        "answers_excluded": int(run.stats.get("records_excluded", 0)),
        "excluded_by_reason": excluded,
        "claims": len(members),
        "claims_by_state": dict(buckets),
        "reconciles": answers_with_claims + int(run.stats.get("records_excluded", 0)) == total_answers
        and sum(buckets.values()) == len(members),
        "note": (
            "Accepted means accepted as a candidate for later review: not verified and not authorized for "
            "disclosure."
        ),
    }
