"""Export into the customer's original template (11 §5), through the format port only.

Core checks: V1 approval, V2 completeness, V3 response type, V4 template and original immutability,
V8 internal references, V12 control characters. The adapter runs V5–V7 at planning and V9–V11 on the
rendered bytes. Writes are built only from approved, current answer versions, so drafts, unapproved and
prefilled-but-unapproved content can never reach a file (INV-15).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import select

from sqp.core.blobs import BlobIntegrityError
from sqp.core.format_port import (
    ExportArtifact,
    FieldWrite,
    FormatError,
    Issue,
    ParsedSource,
    SourceInput,
    get_adapter,
)
from sqp.core.workspace_settings import WorkspaceSettings
from sqp.models import (
    AnswerVersion,
    Document,
    Export,
    FormatTemplate,
    Question,
    Questionnaire,
    ReimportOutcome,
    TemplateMapping,
    ValueAcknowledgment,
    Workspace,
)
from sqp.models.questionnaires import RESOLVED_STATUSES
from sqp.questionnaires.answers import missing_choice, validate_values
from sqp.questionnaires.common import Ctx, ServiceError, Stopwatch, conflict, not_found

Kind = Literal["working", "completed"]
CORE_CHECKS = ("V1", "V2", "V3", "V4", "V8", "V12")
ADAPTER_PLAN_CHECKS = ("V5", "V6", "V7")
_SLOT_NAMES = {"choice": "response", "text": "explanation"}
VERIFY_CHECKS = ("V9", "V10", "V11")
INTERNAL_PATTERNS = (
    re.compile(r"\b(?:KN|HIST|SR|QN|Q)-\d{2,}\b"),  # display IDs
    re.compile(r"\[\^\d+\]"),  # footnote-style citation markers
    re.compile(r"\[\[(?:KN|HIST|SR)[^\]]*\]\]"),
    re.compile(r"【\d+[^】]*】"),
)


@dataclass
class Built:
    questionnaire: Questionnaire
    document: Document
    template: FormatTemplate
    mapping: TemplateMapping
    source: SourceInput
    parsed: ParsedSource
    writes: list[FieldWrite]
    issues: list[Issue]
    preview: list[dict[str, Any]]
    acknowledgments: list[dict[str, Any]]
    plan: Any = None
    checks_run: list[str] = field(default_factory=list)
    approved_versions: dict[str, str] = field(default_factory=dict)  # display ID -> version written from

    def blocking(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "block"]


def export_filename(original: str, kind: Kind, *, fill_plan: bool = False) -> str:
    """The customer's filename; a working export says so in the name and nowhere in the content (D13).
    A non-file source (e.g. a portal capture) exports a fill plan the user applies, never a file."""
    stem, dot, ext = original.rpartition(".")
    if not dot:
        stem, ext = original, ""
    if fill_plan:
        stem, ext = stem + ".fill-plan", "json"
    if kind == "working":
        stem += ".WORKING-INCOMPLETE"
    return f"{stem}.{ext}" if ext else stem


def internal_reference_hits(value: str, markers: list[str]) -> list[str]:
    hits = [m.group(0) for p in INTERNAL_PATTERNS for m in p.finditer(value)]
    lower = value.lower()
    hits += [mk for mk in markers if mk.strip() and mk.strip().lower() in lower]
    return hits


def _markers(ctx: Ctx) -> list[str]:
    ws = ctx.db.scalars(select(Workspace)).first()
    return WorkspaceSettings.model_validate((ws.settings if ws else None) or {}).export_internal_markers


def _load(
    ctx: Ctx, questionnaire_id: uuid.UUID
) -> tuple[Questionnaire, Document, TemplateMapping, FormatTemplate]:
    qn = ctx.db.get(Questionnaire, questionnaire_id)
    if qn is None:
        raise not_found("Questionnaire")
    if qn.origin != "live":
        raise conflict("not_exportable", "Historical questionnaires cannot be exported.")
    if qn.source_document_id is None or qn.template_mapping_id is None:
        raise conflict(
            "no_template", "This questionnaire was not imported from a file, so there is no template to fill."
        )
    doc = ctx.db.get(Document, qn.source_document_id)
    mapping = ctx.db.get(TemplateMapping, qn.template_mapping_id)
    assert doc is not None and mapping is not None
    tpl = ctx.db.get(FormatTemplate, mapping.template_id)
    assert tpl is not None
    return qn, doc, mapping, tpl


def original(ctx: Ctx, questionnaire_id: uuid.UUID) -> tuple[bytes, str, str]:
    qn, doc, _, _ = _load(ctx, questionnaire_id)
    try:
        data = ctx.blobs.get(doc.blob_key or "")
    except (BlobIntegrityError, ValueError) as exc:
        raise ServiceError(409, "original_unavailable", "The original upload is missing or damaged.") from exc
    ctx.event(
        "document.original_downloaded",
        "document",
        doc.id,
        correlation_id=qn.id,
        payload={"questionnaire_id": str(qn.id)},
    )
    return data, doc.filename or "original.csv", doc.media_type


def build(
    ctx: Ctx, questionnaire_id: uuid.UUID, kind: Kind, options: dict[str, Any], *, lock: bool = False
) -> Built:
    qn, doc, mapping, tpl = _load(ctx, questionnaire_id)
    issues: list[Issue] = []
    # V4: the original exists and still matches its recorded hash; mapping and fingerprint still match.
    try:
        data = ctx.blobs.get(doc.blob_key or "")
        v4_ok = hashlib.sha256(data).hexdigest() == doc.sha256
    except (BlobIntegrityError, ValueError):
        data, v4_ok = b"", False
    if not v4_ok:
        raise ServiceError(
            409,
            "original_unavailable",
            "The original upload is missing or does not match its recorded hash. Nothing can be exported.",
            {"check": "V4"},
        )
    adapter = get_adapter(doc.adapter or tpl.adapter)
    source = SourceInput(data, doc.filename or "original")
    try:
        parsed = adapter.parse(source, doc.format_profile or {}, ctx.limits)
    except FormatError as exc:
        raise ServiceError(409, "original_unparseable", exc.problem.message, {"check": "V4"}) from exc
    fp, _ = adapter.fingerprint(parsed, mapping.mapping["header_row"])
    if fp != tpl.fingerprint or doc.template_mapping_id != mapping.id:
        issues.append(Issue("V4", "block", "The source no longer matches the mapping it was imported with"))

    # Generating holds the question rows FOR SHARE until the export is stored: a reopen or save (which
    # take them FOR UPDATE) waits, so the file is written from exactly the versions approved when it is
    # recorded (M2 closeout). Planning reads without a lock.
    stmt = select(Question).where(Question.questionnaire_id == qn.id).order_by(Question.ordinal)
    questions = list(ctx.db.scalars(stmt.with_for_update(read=True) if lock else stmt))
    approved_ids = [q.approved_answer_version_id for q in questions if q.approved_answer_version_id]
    versions = (
        {v.id: v for v in ctx.db.scalars(select(AnswerVersion).where(AnswerVersion.id.in_(approved_ids)))}
        if approved_ids
        else {}
    )
    acks = (
        list(
            ctx.db.scalars(
                select(ValueAcknowledgment).where(ValueAcknowledgment.answer_version_id.in_(approved_ids))
            )
        )
        if approved_ids
        else []
    )
    ack_by = {(a.answer_version_id, a.slot, a.kind): a for a in acks}
    markers = _markers(ctx)

    writes: list[FieldWrite] = []
    preview: list[dict[str, Any]] = []
    used_acks: list[dict[str, Any]] = []
    formula_acked: list[tuple[str, str]] = []
    approved_versions: dict[str, str] = {}
    unresolved_required: list[Question] = []
    unresolved_other: list[Question] = []
    for q in questions:
        if q.status not in RESOLVED_STATUSES:
            (unresolved_required if (q.constraints or {}).get("required") else unresolved_other).append(q)
            continue
        if q.status != "approved":
            continue  # N/A and restricted are resolved and write nothing unless an answer is approved
        v = versions.get(q.approved_answer_version_id)  # type: ignore[arg-type]
        # V1: the written value is the approved, current version of its question.
        if v is None or q.approved_answer_version_id != q.current_answer_version_id:
            issues.append(Issue("V1", "block", "Approved answer is not the current version", q.display_id))
            continue
        approved_versions[q.display_id] = str(v.id)
        for problem in validate_values(q, v.choice, v.text):
            issues.append(Issue(problem["check"], "block", problem["message"], q.display_id, problem["slot"]))
        if missing_choice(q, v.choice):
            no_choice = "No response chosen from the allowed values"
            issues.append(Issue("V3", "block", no_choice, q.display_id, "choice"))
        values = {"choice": v.choice, "text": v.text}
        # Approved content with nowhere to go never silently disappears (review L1, M2 closeout). A
        # completed export needs a destination or a recorded decision to leave it out (`not_exported`
        # acknowledgment, bound to this answer version); a working copy only warns.
        for slot in ("choice", "text"):
            if slot in q.targets or not (values[slot] or "").strip():
                continue
            excluded = ack_by.get((v.id, slot, "not_exported"))
            if excluded is not None:
                used_acks.append(_ack_out(excluded, q))
                issues.append(
                    Issue(
                        "no_destination",
                        "info",
                        "Left out of the file by a recorded decision",
                        q.display_id,
                        slot,
                        {"excluded": True, "reason": excluded.reason[:200]},
                    )
                )
                continue
            where = (
                "No column of this template takes answers for this question"
                if not q.targets
                else "This template has no explanation field"
                if slot == "text"
                else "This template has no response field"
            )
            issues.append(
                Issue(
                    "no_destination",
                    "block" if kind == "completed" else "warn",
                    f"{where}; the approved {_SLOT_NAMES[slot]} has nowhere to go",
                    q.display_id,
                    slot,
                )
            )
        for slot, target in sorted(q.targets.items()):
            value = values.get(slot)
            if value is None or value == "":
                # An empty slot never silently erases the customer's file, but an approved question must
                # not leave unapproved text beside its answer either (review M1): block, or clear on request.
                info = adapter.locate(parsed, mapping.mapping, target)
                if info.exists and info.original.strip():
                    if options.get("clear_unapproved_values"):
                        writes.append(FieldWrite(q.display_id, slot, target, ""))  # type: ignore[arg-type]
                        preview.append(
                            {
                                "question_id": str(q.id),
                                "display_id": q.display_id,
                                "slot": slot,
                                "location": info.label,
                                "original": info.original,
                                "value": "",
                                "replaces_existing": True,
                                "unchanged": False,
                            }
                        )
                    else:
                        issues.append(
                            Issue(
                                "unapproved_existing_value",
                                "block",
                                "The file already has a value here that isn't part of the approved answer",
                                q.display_id,
                                slot,
                                {"original": info.original[:200]},
                            )
                        )
                continue
            hits = internal_reference_hits(value, markers)
            if hits:
                ack = ack_by.get((v.id, slot, "internal_reference"))
                if ack is None:
                    issues.append(
                        Issue(
                            "V8",
                            "block",
                            "Contains what looks like an internal reference",
                            q.display_id,
                            slot,
                            {"matches": sorted(set(hits))[:10]},
                        )
                    )
                    continue
                used_acks.append(_ack_out(ack, q))
            formula = ack_by.get((v.id, slot, "formula"))
            if formula is not None:
                formula_acked.append((q.display_id, slot))
                used_acks.append(_ack_out(formula, q))
            writes.append(FieldWrite(q.display_id, slot, target, value))  # type: ignore[arg-type]
            info = adapter.locate(parsed, mapping.mapping, target)
            preview.append(
                {
                    "question_id": str(q.id),
                    "display_id": q.display_id,
                    "slot": slot,
                    "location": info.label,
                    "original": info.original,
                    "value": value,
                    "replaces_existing": bool(info.original.strip())
                    and info.original.replace("\r\n", "\n") != value.replace("\r\n", "\n"),
                    "unchanged": info.original.replace("\r\n", "\n").replace("\r", "\n")
                    == value.replace("\r\n", "\n").replace("\r", "\n"),
                }
            )
    unresolved = unresolved_required + unresolved_other
    if unresolved:
        issues.append(
            Issue(
                "V2",
                "block" if kind == "completed" else "info",
                f"{len(unresolved)} questions are not resolved"
                + (
                    f" ({len(unresolved_required)} marked required by the template)"
                    if unresolved_required
                    else ""
                ),
                detail={
                    "count": len(unresolved),
                    "required": len(unresolved_required),
                    "questions": [q.display_id for q in unresolved[:200]],
                },
            )
        )
    plan = adapter.plan_export(
        parsed,
        mapping.mapping,
        writes,
        {
            "acknowledged_formulas": formula_acked,
            "confirm_structural_extensions": bool(options.get("confirm_structural_extensions")),
        },
    )
    issues.extend(plan.issues)
    return Built(
        qn,
        doc,
        tpl,
        mapping,
        source,
        parsed,
        writes,
        issues,
        preview,
        used_acks,
        plan,
        list(CORE_CHECKS + ADAPTER_PLAN_CHECKS),
        approved_versions,
    )


def _ack_out(a: ValueAcknowledgment, q: Question) -> dict[str, Any]:
    return {
        "question": q.display_id,
        "slot": a.slot,
        "kind": a.kind,
        "person_id": str(a.person_id),
        "reason": a.reason,
        "at": a.created_at.isoformat() if a.created_at else None,
    }


def _question_uuids(ctx: Ctx, built: Built) -> dict[str, str]:
    return {
        q.display_id: str(q.id)
        for q in ctx.db.scalars(select(Question).where(Question.questionnaire_id == built.questionnaire.id))
    }


def plan_out(ctx: Ctx, built: Built, kind: Kind) -> dict[str, Any]:
    uuids = _question_uuids(ctx, built)
    issues = []
    for i in built.issues:
        d = i.as_dict()
        d["question"] = d.pop("question_id")
        d["question_uuid"] = uuids.get(d["question"]) if d["question"] else None
        issues.append(d)
    blocking = built.blocking()
    return {
        "kind": kind,
        "filename": export_filename(
            built.document.filename or "export",
            kind,
            fill_plan=(built.document.format_profile or {}).get("export_output") == "fill_plan",
        ),
        "can_export": not blocking,
        "issues": issues,
        "blocking": len(blocking),
        "writes": len(built.writes),
        "changes": [p for p in built.preview if not p["unchanged"]],
        "unchanged": sum(1 for p in built.preview if p["unchanged"]),
        "compatibility": built.template.compatibility,
        "compatibility_label": "Structure preserved"
        if built.template.compatibility == "structural"
        else f"Verified reimport into {built.template.platform_label}",
        "template": {"label": built.template.label, "version": built.mapping.version},
        "acknowledgments": built.acknowledgments,
    }


def _failures(issues: list[Issue]) -> dict[str, int]:
    return dict(Counter(i.check for i in issues if i.severity == "block"))


def generate(ctx: Ctx, questionnaire_id: uuid.UUID, kind: Kind, options: dict[str, Any]) -> dict[str, Any]:
    watch = Stopwatch()
    built = build(ctx, questionnaire_id, kind, options, lock=True)
    qn = built.questionnaire
    adapter = get_adapter(built.document.adapter or built.template.adapter)
    artifact: ExportArtifact | None = None
    if not built.blocking():
        artifact = adapter.render(built.source, built.plan)
        report = adapter.verify(built.source, artifact, built.plan)
        built.checks_run += list(VERIFY_CHECKS)
        built.issues.extend(report.issues)
        if not report.ok:
            # V9–V11 failing means a defect, never an operator problem: refuse and record it.
            ctx.event(
                "export.verification_failed",
                "questionnaire",
                qn.id,
                correlation_id=qn.id,
                category="audit",
                payload={"kind": kind, "checks": {k: v for k, v in report.checks.items() if not v}},
            )
    if any(i.check == "V5" and i.severity == "block" for i in built.issues):
        ctx.event(
            "export.write_authorization_violation",
            "questionnaire",
            qn.id,
            correlation_id=qn.id,
            category="audit",
            payload={"kind": kind, "count": sum(1 for i in built.issues if i.check == "V5")},
        )
    blocking = built.blocking()
    ctx.event(
        "export.validated",
        "questionnaire",
        qn.id,
        correlation_id=qn.id,
        payload={
            "kind": kind,
            "checks_run": built.checks_run,
            "failures_by_check": _failures(built.issues),
            "blocked": bool(blocking),
            "template_id": str(built.template.id),
        },
    )
    if blocking or artifact is None:
        return {"exported": False, **plan_out(ctx, built, kind)}

    is_plan = artifact.data is None
    data = artifact.data if artifact.data is not None else _fill_plan_bytes(artifact)
    key = ctx.blobs.put(data)
    sha = hashlib.sha256(data).hexdigest()
    report_json = {
        "checks_run": built.checks_run,
        "issues": [i.as_dict() for i in built.issues],
        "writes": len(built.writes),
        "applied": built.plan.applied,
        "approved_versions": built.approved_versions,
    }
    extensions = sum(1 for i in built.issues if i.check == "structural_extension")
    exp = Export(
        questionnaire_id=qn.id,
        kind=kind,
        template_mapping_id=built.mapping.id,
        source_document_id=built.document.id,
        blob_key=key,
        sha256=sha,
        size_bytes=len(data),
        filename=export_filename(built.document.filename or "export", kind, fill_plan=is_plan),
        writes_count=built.plan.applied,
        structural_extensions=extensions,
        byte_identical_to_original=sha == built.document.sha256,
        validation_report=report_json,
        acknowledgments=built.acknowledgments,
        created_by=ctx.principal.person_id,
    )
    ctx.db.add(exp)
    ctx.db.flush()
    ctx.event(
        "export.generated",
        "export",
        exp.id,
        key=f"export.generated:{exp.id}",
        correlation_id=qn.id,
        payload={
            "kind": kind,
            "questionnaire_id": str(qn.id),
            "template_id": str(built.template.id),
            "writes": built.plan.applied,
            "structural_extensions": extensions,
            "byte_identical": exp.byte_identical_to_original,
            "duration_ms": watch.ms(),
        },
    )
    ctx.event(
        "questionnaire.exported",
        "questionnaire",
        qn.id,
        key=f"questionnaire.exported:{exp.id}",
        correlation_id=qn.id,
        payload={"format": adapter.kind, "kind": kind, "export_id": str(exp.id)},
    )
    return {"exported": True, "export": export_out(exp), **plan_out(ctx, built, kind)}


def _fill_plan_bytes(artifact: ExportArtifact) -> bytes:
    """A fill plan is stored and downloaded as JSON; the application never submits it anywhere."""
    import json

    return json.dumps({"fill_plan": list(artifact.fill_plan or ())}, ensure_ascii=False, indent=2).encode()


def export_out(e: Export) -> dict[str, Any]:
    return {
        "id": str(e.id),
        "kind": e.kind,
        "filename": e.filename,
        "sha256": e.sha256,
        "size_bytes": e.size_bytes,
        "writes_count": e.writes_count,
        "byte_identical_to_original": e.byte_identical_to_original,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


def download(ctx: Ctx, export_id: uuid.UUID) -> tuple[bytes, str]:
    exp = ctx.db.get(Export, export_id)
    if exp is None:
        raise not_found("Export")
    try:
        data = ctx.blobs.get(exp.blob_key)
    except (BlobIntegrityError, ValueError) as exc:
        raise ServiceError(409, "export_unavailable", "The export file is missing or damaged.") from exc
    return data, exp.filename


def list_exports(ctx: Ctx, questionnaire_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = ctx.db.scalars(
        select(Export).where(Export.questionnaire_id == questionnaire_id).order_by(Export.created_at.desc())
    )
    out = []
    for e in rows:
        item = export_out(e)
        outcome = ctx.db.scalars(
            select(ReimportOutcome)
            .where(ReimportOutcome.export_id == e.id)
            .order_by(ReimportOutcome.created_at.desc())
        ).first()
        item["reimport_outcome"] = outcome.outcome if outcome else None
        out.append(item)
    return out


def record_reimport_outcome(ctx: Ctx, export_id: uuid.UUID, outcome: str, note: str | None) -> dict[str, Any]:
    exp = ctx.db.get(Export, export_id)
    if exp is None:
        raise not_found("Export")
    if outcome not in ("accepted", "rejected", "partial"):
        raise ServiceError(422, "invalid_outcome", "Outcome must be accepted, rejected or partial.")
    row = ReimportOutcome(
        export_id=exp.id, outcome=outcome, note=(note or None), recorded_by=ctx.principal.person_id
    )
    ctx.db.add(row)
    ctx.db.flush()
    mapping = ctx.db.get(TemplateMapping, exp.template_mapping_id)
    ctx.event(
        "export.reimport_outcome_recorded",
        "export",
        exp.id,
        key=f"export.reimport_outcome_recorded:{row.id}",
        correlation_id=exp.questionnaire_id,
        payload={
            "outcome": outcome,
            "export_kind": exp.kind,
            "template_id": str(mapping.template_id) if mapping else None,
        },
    )
    return {"id": str(row.id), "outcome": outcome}


def acknowledge(ctx: Ctx, question_id: uuid.UUID, slot: str, kind: str, reason: str) -> dict[str, Any]:
    """An approver's or admin's recorded decision about one approved value (R1): export a flagged value
    unchanged (`formula`, `internal_reference`), or leave a value with no destination out of the file
    (`not_exported`)."""
    if slot not in ("choice", "text") or kind not in ("formula", "internal_reference", "not_exported"):
        raise ServiceError(422, "invalid_acknowledgment", "Unknown slot or kind.")
    if not reason.strip():
        raise ServiceError(422, "reason_required", "Give a reason.")
    q = ctx.db.get(Question, question_id, with_for_update=True)
    if q is None:
        raise not_found("Question")
    if q.status != "approved" or q.approved_answer_version_id is None:
        raise conflict("not_approved", "Only an approved answer can be acknowledged.")
    existing = ctx.db.scalars(
        select(ValueAcknowledgment).where(
            ValueAcknowledgment.answer_version_id == q.approved_answer_version_id,
            ValueAcknowledgment.slot == slot,
            ValueAcknowledgment.kind == kind,
        )
    ).first()
    if existing is not None:
        return {"id": str(existing.id), "created": False}
    ack = ValueAcknowledgment(
        question_id=q.id,
        answer_version_id=q.approved_answer_version_id,
        slot=slot,
        kind=kind,
        reason=reason.strip()[:2000],
        person_id=ctx.principal.person_id,
    )
    ctx.db.add(ack)
    ctx.db.flush()
    ctx.event(
        "export.value_acknowledged",
        "question",
        q.id,
        key=f"export.value_acknowledged:{ack.id}",
        correlation_id=q.questionnaire_id,
        category="audit",
        payload={"slot": slot, "kind": kind, "answer_version_id": str(q.approved_answer_version_id)},
    )
    return {"id": str(ack.id), "created": True}
