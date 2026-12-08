"""Live import: upload, detection, template recognition, Confirm structure, questionnaire creation.

Format work happens only through `sqp.core.format_port` adapters found in the registry.
Every record of the source is stored with its classification; nothing is dropped (11 §3.3).
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sqp.core.format_port import (
    REGISTRY,
    Detection,
    FormatAdapter,
    FormatError,
    MappingInvalid,
    MappingProposal,
    ParsedSource,
    SourceInput,
    get_adapter,
)
from sqp.ids import uuid7
from sqp.models import (
    AnswerVersion,
    Document,
    FormatTemplate,
    Question,
    Questionnaire,
    SourceRecord,
    TemplateMapping,
)
from sqp.models._types import utcnow
from sqp.questionnaires.common import Ctx, ServiceError, Stopwatch, conflict, next_display_ids, not_found

PREVIEW_RECORDS = 30
PREVIEW_CELL_CHARS = 300
MAPPING_KEYS = ("header_row", "roles", "write_authorized", "constraints")

# Formats we recognise but cannot import yet. They are recorded, not silently skipped (F9).
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", "pdf"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole_office"),
    (b"\x89PNG", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"GIF8", "image"),
    (b"{\\rtf", "rtf"),
)
_EXTENSION_TYPES = {
    ".xlsx": "xlsx",
    ".xlsm": "xlsx",
    ".xls": "xls",
    ".docx": "docx",
    ".doc": "doc",
    ".pdf": "pdf",
    ".zip": "zip",
    ".json": "json",
    ".xml": "xml",
    ".html": "html",
}


def sniff_unsupported(data: bytes, filename: str) -> str | None:
    """A detected type for files no registered adapter handles, or None to try the adapters."""
    for magic, kind in _MAGIC:
        if data.startswith(magic):
            return kind
    if data.startswith(b"PK\x03\x04"):
        lower = filename.lower()
        if lower.endswith((".xlsx", ".xlsm")) or b"xl/" in data[:4096]:
            return "xlsx"
        if lower.endswith(".docx") or b"word/" in data[:4096]:
            return "docx"
        return "zip"
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in _EXTENSION_TYPES and ext not in (".csv", ".txt", ".tsv"):
        return _EXTENSION_TYPES[ext]
    return None


def clean_filename(name: str | None) -> str:
    base = (name or "upload.csv").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*').strip(" .")
    return base[:200] or "upload.csv"


def _normalize_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    out = {k: mapping.get(k) for k in MAPPING_KEYS}
    out["write_authorized"] = sorted(set(out.get("write_authorized") or []))
    out["constraints"] = {
        str(k): {kk: vv for kk, vv in (v or {}).items() if vv is not None}
        for k, v in sorted((out.get("constraints") or {}).items())
    }
    if mapping.get("confirmed_needs"):
        out["confirmed_needs"] = sorted(set(mapping["confirmed_needs"]))
    return out


def _same_mapping(a: dict[str, Any], b: dict[str, Any]) -> bool:
    na, nb = _normalize_mapping(a), _normalize_mapping(b)
    return all(na.get(k) == nb.get(k) for k in MAPPING_KEYS)


def _pending(needs: tuple[str, ...] | list[str], mapping: TemplateMapping) -> list[str]:
    confirmed = set(mapping.mapping.get("confirmed_needs") or ())
    return [n for n in needs if n not in confirmed]


def _overrides(body: dict[str, Any]) -> bool:
    return any(body.get(k) for k in ("encoding", "delimiter"))


def _approved_mapping(db: Session, template_id: uuid.UUID) -> TemplateMapping | None:
    return db.scalars(
        select(TemplateMapping)
        .where(TemplateMapping.template_id == template_id, TemplateMapping.status == "approved")
        .order_by(TemplateMapping.version.desc())
    ).first()


def _source(ctx: Ctx, doc: Document) -> SourceInput:
    assert doc.blob_key is not None
    return SourceInput(ctx.blobs.get(doc.blob_key), doc.filename or "upload")


def _profile_with(doc: Document, overrides: dict[str, Any]) -> dict[str, Any]:
    profile = dict(doc.format_profile or {})
    for key in ("encoding", "delimiter"):
        if overrides.get(key):
            profile[key] = overrides[key]
    return profile


def _parse(ctx: Ctx, adapter: FormatAdapter, doc: Document, profile: dict[str, Any]) -> ParsedSource:
    try:
        return adapter.parse(_source(ctx, doc), profile, ctx.limits)
    except FormatError as exc:
        raise ServiceError(422, exc.problem.code, exc.problem.message, exc.problem.as_dict()) from exc


def _recognize(
    db: Session, adapter: FormatAdapter, parsed: ParsedSource, proposal: MappingProposal
) -> tuple[FormatTemplate, TemplateMapping] | None:
    """Exact fingerprint match against approved mappings, at the proposed header row or any header row a
    known template of this adapter uses (a preamble can make header detection uncertain)."""
    rows = {proposal.header_row} | set(
        db.scalars(select(FormatTemplate.header_row).where(FormatTemplate.adapter == adapter.kind))
    )
    for row in sorted(rows, key=lambda r: (r != proposal.header_row, r)):
        fp, _ = adapter.fingerprint(parsed, row)
        tpl = db.scalars(select(FormatTemplate).where(FormatTemplate.fingerprint == fp)).first()
        if tpl is None:
            continue
        mapping = _approved_mapping(db, tpl.id)
        if mapping is not None:
            return tpl, mapping
    return None


def _similar(
    db: Session, adapter_kind: str, header: tuple[str, ...]
) -> tuple[FormatTemplate, TemplateMapping, float] | None:
    best: tuple[FormatTemplate, TemplateMapping, float] | None = None
    new = Counter(h.strip().lower() for h in header if h.strip())
    if not new:
        return None
    for tpl in db.scalars(select(FormatTemplate).where(FormatTemplate.adapter == adapter_kind)):
        mapping = _approved_mapping(db, tpl.id)
        if mapping is None:
            continue
        old = Counter(h.strip().lower() for h in tpl.header if h.strip())
        inter = sum((new & old).values())
        union = sum((new | old).values())
        score = inter / union if union else 0.0
        if score >= 0.5 and (best is None or score > best[2]):
            best = (tpl, mapping, score)
    return best


def header_diff(old: list[str], new: tuple[str, ...]) -> dict[str, Any]:
    old_n = [h.strip() for h in old]
    new_n = [h.strip() for h in new]
    added = [h for h in new_n if h and h not in old_n]
    removed = [h for h in old_n if h and h not in new_n]
    renamed = [
        {"position": i, "from": old_n[i], "to": new_n[i]}
        for i in range(min(len(old_n), len(new_n)))
        if old_n[i] != new_n[i] and old_n[i] in removed and new_n[i] in added
    ]
    common = [h for h in new_n if h in old_n]
    reordered = [h for h in common if old_n.index(h) != new_n.index(h)]
    return {
        "added": added,
        "removed": removed,
        "renamed": renamed,
        "reordered": reordered,
        "old_width": len(old_n),
        "new_width": len(new_n),
    }


def suggest_mapping(
    old_header: list[str], old_mapping: dict[str, Any], new_header: tuple[str, ...], proposal: MappingProposal
) -> dict[str, Any]:
    """Align an approved mapping to a changed header by name, then position. A suggestion only (D14)."""
    old_roles: list[str] = old_mapping["roles"]
    old_auth = set(old_mapping.get("write_authorized") or [])
    old_constraints = old_mapping.get("constraints") or {}
    used: set[int] = set()
    roles, write_authorized, constraints, basis = [], [], {}, []
    width = max(len(new_header), len(proposal.columns))
    old_norm = [h.strip().lower() for h in old_header]
    for i in range(width):
        label = new_header[i].strip().lower() if i < len(new_header) else ""
        src = next((j for j, h in enumerate(old_norm) if h == label and label and j not in used), None)
        how = "name"
        if (
            src is None
            and i < len(old_norm)
            and i not in used
            and (not old_norm[i] or old_norm[i] not in label)
        ):
            src, how = (i, "position") if i < len(old_roles) and not label else (None, "proposal")
        if src is not None and src < len(old_roles):
            used.add(src)
            roles.append(old_roles[src])
            if src in old_auth:
                write_authorized.append(i)
            if str(src) in old_constraints:
                constraints[str(i)] = old_constraints[str(src)]
            basis.append(how)
        else:
            col = proposal.columns[i] if i < len(proposal.columns) else None
            roles.append(col.role if col else "ignored")
            if i in proposal.write_authorized:
                write_authorized.append(i)
            if str(i) in proposal.constraints:
                constraints[str(i)] = proposal.constraints[str(i)]
            basis.append("proposal")
    return {
        "header_row": proposal.header_row,
        "roles": roles,
        "write_authorized": write_authorized,
        "constraints": constraints,
        "basis": basis,
    }


def _proposal_mapping(proposal: MappingProposal) -> dict[str, Any]:
    return {
        "header_row": proposal.header_row,
        "roles": [c.role for c in proposal.columns],
        "write_authorized": list(proposal.write_authorized),
        "constraints": proposal.constraints,
    }


def _proposal_out(proposal: MappingProposal) -> dict[str, Any]:
    return {
        "header_row": proposal.header_row,
        "header": list(proposal.header),
        "columns": [asdict(c) for c in proposal.columns],
        "mapping": _proposal_mapping(proposal),
        "confident": proposal.confident,
        "reasons": list(proposal.reasons),
    }


def _template_out(tpl: FormatTemplate, mapping: TemplateMapping) -> dict[str, Any]:
    return {
        "template_id": str(tpl.id),
        "label": tpl.label,
        "version": mapping.version,
        "mapping_id": str(mapping.id),
        "mapping": mapping.mapping,
        "compatibility": tpl.compatibility,
        "platform_label": tpl.platform_label,
    }


def _records_preview(parsed: ParsedSource, kinds: dict[int, str] | None = None) -> list[dict[str, Any]]:
    out = []
    for rec in parsed.records[:PREVIEW_RECORDS]:
        out.append(
            {
                "ordinal": rec.ordinal,
                "values": [v[:PREVIEW_CELL_CHARS] for v in rec.values],
                "kind": (kinds or {}).get(rec.ordinal),
            }
        )
    return out


def document_out(doc: Document) -> dict[str, Any]:
    return {
        "id": str(doc.id),
        "filename": doc.filename,
        "size_bytes": doc.size_bytes,
        "sha256": doc.sha256,
        "parse_status": doc.parse_status,
        "parse_error": doc.parse_error,
        "detected_type": doc.detected_type,
        "adapter": doc.adapter,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


def _state(
    ctx: Ctx, adapter: FormatAdapter, parsed: ParsedSource, proposal: MappingProposal, needs: tuple[str, ...]
) -> dict[str, Any]:
    """What the operator has to do next for this source."""
    recognized = _recognize(ctx.db, adapter, parsed, proposal)
    if recognized is not None:
        tpl, mapping = recognized
        pending = _pending(needs, mapping)
        if not pending:
            extraction = adapter.extract(parsed, mapping.mapping)
            return {
                "state": "recognized",
                "template": _template_out(tpl, mapping),
                "counts": extraction.counts,
                "questions": len(extraction.questions),
                "prefilled": sum(1 for q in extraction.questions if q.prefilled),
                "warnings": [w.as_dict() for w in extraction.warnings],
                "needs_confirmation": [],
            }
        needs = tuple(pending)
    similar = _similar(ctx.db, adapter.kind, proposal.header)
    out: dict[str, Any] = {"proposal": _proposal_out(proposal), "needs_confirmation": list(needs)}
    if recognized is not None:
        tpl, mapping = recognized
        out.update(state="confirm_profile", reason="low_confidence", template=_template_out(tpl, mapping))
        out["suggestion"] = {
            "mapping": mapping.mapping,
            "basis": ["approved"] * len(mapping.mapping["roles"]),
        }
    elif similar is not None:
        tpl, mapping, score = similar
        out.update(
            state="revalidation_required",
            reason="material_change",
            template=_template_out(tpl, mapping),
            similarity=round(score, 3),
            header_diff=header_diff(tpl.header, proposal.header),
            suggestion=suggest_mapping(tpl.header, mapping.mapping, proposal.header, proposal),
        )
    else:
        out.update(state="new_template", reason="new_template" if proposal.confident else "low_confidence")
    return out


class _NoAdapter(Exception):
    def __init__(self, adapter: FormatAdapter, error: FormatError) -> None:
        super().__init__(error.problem.message)
        self.adapter, self.error = adapter, error


def _detect(ctx: Ctx, source: SourceInput) -> tuple[FormatAdapter, Detection]:
    """Ask every registered adapter; the most confident detection wins. If none accepts the source,
    report the first adapter's reason (the registry order is the preference order)."""
    if not REGISTRY:
        raise RuntimeError("no format adapters registered")
    best: tuple[FormatAdapter, Detection] | None = None
    first_error: tuple[FormatAdapter, FormatError] | None = None
    for adapter in REGISTRY.values():
        try:
            detection = adapter.detect(source, ctx.limits)
        except FormatError as exc:
            first_error = first_error or (adapter, exc)
            continue
        if best is None or detection.confidence > best[1].confidence:
            best = (adapter, detection)
    if best is not None:
        return best
    assert first_error is not None
    raise _NoAdapter(*first_error)


def upload(ctx: Ctx, data: bytes, filename: str | None) -> dict[str, Any]:
    watch = Stopwatch()
    name = clean_filename(filename)
    sha = hashlib.sha256(data).hexdigest()
    duplicate_of = ctx.db.scalars(
        select(Document.id)
        .where(Document.sha256 == sha, Document.deleted_at.is_(None))
        .order_by(Document.created_at)
    ).first()
    doc = Document(
        origin="live",
        sha256=sha,
        filename=name,
        media_type="application/octet-stream",
        size_bytes=len(data),
        parse_status="detected",
        created_by=ctx.principal.person_id,
    )
    if len(data) <= ctx.limits.max_bytes and data:
        doc.blob_key = ctx.blobs.put(data)  # the immutable original (D16)
    ctx.db.add(doc)
    ctx.db.flush()
    ctx.event(
        "document.uploaded",
        "document",
        doc.id,
        key=f"document.uploaded:{doc.id}",
        payload={
            "sha256": sha,
            "size_bytes": len(data),
            "duplicate_of": str(duplicate_of) if duplicate_of else None,
        },
    )
    result: dict[str, Any] = {"document": None, "duplicate_of": str(duplicate_of) if duplicate_of else None}

    unsupported = sniff_unsupported(data, name)
    if unsupported is not None:
        doc.parse_status, doc.detected_type = "unsupported_format", unsupported
        doc.parse_error = {
            "code": "unsupported_format",
            "message": f"{unsupported.upper()} files are not supported yet",
        }
        ctx.event(
            "document.unsupported_format",
            "document",
            doc.id,
            key=f"document.unsupported_format:{doc.id}",
            payload={"detected_type": unsupported, "origin": "live"},
        )
        result.update(document=document_out(doc), state="unsupported")
        return result

    try:
        adapter, detection = _detect(ctx, SourceInput(data, name))
    except _NoAdapter as failure:
        adapter, exc = failure.adapter, failure.error
        doc.adapter = adapter.kind
        doc.parse_status = "unsupported_format" if exc.status == "unsupported" else "failed"
        doc.detected_type = adapter.kind if exc.status == "malformed" else (exc.problem.code or "unknown")
        doc.parse_error = exc.problem.as_dict()
        event = "document.unsupported_format" if exc.status == "unsupported" else "document.failed"
        payload: dict[str, Any] = {
            "reason_code": exc.problem.code,
            "adapter": adapter.kind,
            "duration_ms": watch.ms(),
        }
        if exc.problem.line is not None:
            payload["line"] = exc.problem.line
        if event == "document.unsupported_format":
            payload["detected_type"] = doc.detected_type
            payload["origin"] = "live"
        ctx.event(event, "document", doc.id, key=f"{event}:{doc.id}", payload=payload)
        result.update(
            document=document_out(doc), state="failed" if exc.status == "malformed" else "unsupported"
        )
        return result

    doc.adapter, doc.detected_type = detection.kind, detection.kind
    doc.media_type = str(detection.profile.get("media_type") or "application/octet-stream")
    doc.format_profile = {**detection.profile, "needs_confirmation": list(detection.needs_confirmation)}
    ctx.event(
        "format.detected",
        "document",
        doc.id,
        key=f"format.detected:{doc.id}",
        payload={
            "adapter": detection.kind,
            "confidence": detection.confidence,
            "encoding": detection.profile.get("encoding"),
            "delimiter": detection.profile.get("delimiter"),
            "needs_confirmation": list(detection.needs_confirmation),
        },
    )
    parsed = _parse(ctx, adapter, doc, detection.profile)
    proposal = adapter.propose_mapping(parsed)
    state = _state(ctx, adapter, parsed, proposal, detection.needs_confirmation)
    if state["state"] == "recognized":
        ctx.event(
            "template.recognized",
            "document",
            doc.id,
            key=f"template.recognized:{doc.id}",
            payload={
                "template_id": state["template"]["template_id"],
                "mapping_version": state["template"]["version"],
            },
        )
    else:
        doc.parse_status = "awaiting_mapping"
        if state["state"] == "revalidation_required":
            diff = state["header_diff"]
            ctx.event(
                "template.revalidation_required",
                "document",
                doc.id,
                key=f"template.revalidation_required:{doc.id}",
                payload={
                    "template_id": state["template"]["template_id"],
                    "added": len(diff["added"]),
                    "removed": len(diff["removed"]),
                    "renamed": len(diff["renamed"]),
                    "reordered": len(diff["reordered"]),
                },
            )
        else:
            ctx.event(
                "template.unrecognized",
                "document",
                doc.id,
                key=f"template.unrecognized:{doc.id}",
                payload={"reason": state.get("reason"), "proposal_reasons": list(proposal.reasons)},
            )
    result.update(
        document=document_out(doc),
        detection={
            "adapter": detection.kind,
            "confidence": detection.confidence,
            "profile": detection.profile,
            "needs_confirmation": list(detection.needs_confirmation),
            "delimiter_candidates": detection.preview.get("delimiter_candidates"),
            "non_ascii": detection.preview.get("non_ascii"),
        },
        records=_records_preview(parsed),
        **state,
    )
    return result


def _load_document(ctx: Ctx, document_id: uuid.UUID, *, lock: bool = False, origin: str = "live") -> Document:
    doc = ctx.db.get(Document, document_id, with_for_update=lock)
    if doc is None or doc.origin != origin or doc.deleted_at is not None:
        raise not_found("Import")
    return doc


def preview(
    ctx: Ctx, document_id: uuid.UUID, body: dict[str, Any], *, origin: str = "live"
) -> dict[str, Any]:
    """Re-run detection with the operator's choices; classify with a candidate mapping (live counts)."""
    doc = _load_document(ctx, document_id, origin=origin)
    if doc.parse_status not in ("detected", "awaiting_mapping") or doc.adapter is None:
        raise conflict("import_closed", "This import is no longer awaiting confirmation.")
    adapter = get_adapter(doc.adapter)
    parsed = _parse(ctx, adapter, doc, _profile_with(doc, body))
    proposal = adapter.propose_mapping(parsed, body.get("header_row"))
    out: dict[str, Any] = {"profile": parsed.profile, "proposal": _proposal_out(proposal)}
    mapping = body.get("mapping")
    kinds: dict[int, str] = {}
    if mapping is not None:
        try:
            extraction = adapter.extract(parsed, mapping)
        except MappingInvalid as exc:
            out["mapping_errors"] = [str(exc)]
        else:
            kinds = {r.ordinal: r.kind for r in extraction.records}
            out.update(
                counts=extraction.counts,
                questions=len(extraction.questions),
                prefilled=sum(1 for q in extraction.questions if q.prefilled),
                warnings=[w.as_dict() for w in extraction.warnings],
                mapping_errors=[],
            )
    out["records"] = _records_preview(parsed, kinds)
    return out


def _parse_dt(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        value = value.isoformat()
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ServiceError(422, "invalid_date", "Dates must be ISO 8601.") from exc
    if parsed.tzinfo is None:
        raise ServiceError(
            422, "invalid_date", "Dates need a time zone offset (for example 2026-01-31T00:00:00Z)."
        )
    return parsed


def resolve_mapping(
    ctx: Ctx,
    doc: Document,
    adapter: FormatAdapter,
    parsed: ParsedSource,
    proposal: MappingProposal,
    body: dict[str, Any],
) -> tuple[FormatTemplate, TemplateMapping, bool, str | None]:
    """The approved mapping to extract with: a recognized one when the body has none, otherwise the
    operator's (a new template, or a new mapping version). Shared by live and historical import."""
    requested = body.get("mapping")
    reason = None
    db = ctx.db

    if requested is None:
        recognized = _recognize(db, adapter, parsed, adapter.propose_mapping(parsed))
        if recognized is None:
            raise ServiceError(
                422, "mapping_required", "This template is not recognized. Confirm its structure."
            )
        tpl, mapping_row = recognized
        needs = tuple((doc.format_profile or {}).get("needs_confirmation") or ())
        if _pending(needs, mapping_row) and not _overrides(body):
            raise ServiceError(
                422,
                "profile_confirmation_required",
                "Confirm how the file is read first.",
                {"needs": list(needs)},
            )
        reused = True
    else:
        mapping_in = _normalize_mapping(requested)
        try:
            adapter.extract(parsed, mapping_in)
        except MappingInvalid as exc:
            raise ServiceError(422, "mapping_invalid", str(exc)) from exc
        # Submitting the structure confirms how the file is read; later files of this template with the
        # same detection doubts need no confirmation again.
        doubts = list((doc.format_profile or {}).get("needs_confirmation") or [])
        if doubts:
            mapping_in["confirmed_needs"] = sorted(set(doubts))
        fp, header = adapter.fingerprint(parsed, mapping_in["header_row"])
        found = db.scalars(
            select(FormatTemplate).where(FormatTemplate.fingerprint == fp).with_for_update()
        ).first()
        # A template only history has read (automatic drafts, never approved) is still new to people.
        known = found is not None and (
            db.scalars(
                select(TemplateMapping.id).where(
                    TemplateMapping.template_id == found.id,
                    TemplateMapping.status.in_(("approved", "superseded")),
                )
            ).first()
            is not None
        )
        similar = _similar(db, adapter.kind, header) if not known else None
        reason = "material_change" if similar else ("low_confidence" if known else "new_template")
        if found is None:
            candidate = FormatTemplate(
                adapter=adapter.kind,
                fingerprint=fp,
                label=(body.get("template_label") or doc.filename or "Template")[:300],
                header_row=mapping_in["header_row"],
                header=list(header),
            )
            try:
                with db.begin_nested():  # two first confirms of one layout race on the unique fingerprint
                    db.add(candidate)
                    db.flush()
                found = candidate
            except IntegrityError:
                found = db.scalars(
                    select(FormatTemplate).where(FormatTemplate.fingerprint == fp).with_for_update()
                ).one()
        tpl = found
        current = _approved_mapping(db, tpl.id)
        if current is not None and _same_mapping(current.mapping, mapping_in):
            mapping_row, reused = current, True
        else:
            proposed = _proposal_mapping(proposal)
            corrected = sum(
                1
                for i, role in enumerate(mapping_in["roles"])
                if i >= len(proposed["roles"]) or proposed["roles"][i] != role
            )
            version = (
                db.scalars(
                    select(TemplateMapping.version)
                    .where(TemplateMapping.template_id == tpl.id)
                    .order_by(TemplateMapping.version.desc())
                ).first()
                or 0
            ) + 1
            if current is not None:
                current.status = "superseded"
            now = utcnow()
            mapping_row = TemplateMapping(
                template_id=tpl.id,
                version=version,
                mapping=mapping_in,
                status="approved",
                proposal_stats={"roles": len(mapping_in["roles"]), "corrected": corrected},
                created_by=ctx.principal.person_id,
                approved_by=ctx.principal.person_id,
                approved_at=now,
            )
            db.add(mapping_row)
            db.flush()
            ctx.event(
                "mapping.confirmed",
                "template_mapping",
                mapping_row.id,
                key=f"mapping.confirmed:{mapping_row.id}",
                payload={
                    "template_id": str(tpl.id),
                    "version": version,
                    "document_id": str(doc.id),
                    "roles_total": len(mapping_in["roles"]),
                    "roles_corrected": corrected,
                    "reason": reason,
                },
            )
            reused = False

    return tpl, mapping_row, reused, reason


def _template_for(
    db: Session, adapter: FormatAdapter, parsed: ParsedSource, header_row: int, label: str
) -> FormatTemplate:
    fp, header = adapter.fingerprint(parsed, header_row)
    found = db.scalars(
        select(FormatTemplate).where(FormatTemplate.fingerprint == fp).with_for_update()
    ).first()
    if found is not None:
        return found
    candidate = FormatTemplate(
        adapter=adapter.kind, fingerprint=fp, label=label[:300], header_row=header_row, header=list(header)
    )
    try:
        with db.begin_nested():
            db.add(candidate)
            db.flush()
        return candidate
    except IntegrityError:
        return db.scalars(
            select(FormatTemplate).where(FormatTemplate.fingerprint == fp).with_for_update()
        ).one()


def automatic_mapping(
    ctx: Ctx, doc: Document, adapter: FormatAdapter, parsed: ParsedSource, proposal: MappingProposal
) -> TemplateMapping | None:
    """A machine-proposed mapping for reading a historical file without an operator, or None when the
    proposal is not safe to apply alone.

    Stored as a `draft`: only approved mappings are ever recognized, so a live import of the same layout
    still asks a person before anything is written back to a customer file. Files of one layout share
    one draft."""
    if not proposal.confident:
        return None
    mapping_in = _normalize_mapping(_proposal_mapping(proposal))
    try:
        extraction = adapter.extract(parsed, mapping_in)
    except MappingInvalid:
        return None
    if not extraction.questions:
        return None
    db = ctx.db
    tpl = _template_for(
        db, adapter, parsed, mapping_in["header_row"], doc.entry_name or doc.filename or "Template"
    )
    for existing in db.scalars(
        select(TemplateMapping).where(
            TemplateMapping.template_id == tpl.id, TemplateMapping.status == "draft"
        )
    ):
        if _same_mapping(existing.mapping, mapping_in):
            return existing
    for _attempt in range(3):  # concurrent workers on one new layout race on (template, version)
        version = (
            db.scalars(
                select(TemplateMapping.version)
                .where(TemplateMapping.template_id == tpl.id)
                .order_by(TemplateMapping.version.desc())
            ).first()
            or 0
        ) + 1
        row = TemplateMapping(
            template_id=tpl.id,
            version=version,
            mapping=mapping_in,
            status="draft",
            proposal_stats={"roles": len(mapping_in["roles"]), "corrected": 0, "automatic": True},
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            same = db.scalars(
                select(TemplateMapping).where(
                    TemplateMapping.template_id == tpl.id, TemplateMapping.status == "draft"
                )
            ).all()
            match = next((m for m in same if _same_mapping(m.mapping, mapping_in)), None)
            if match is not None:
                return match
            continue
        ctx.event(
            "mapping.auto_applied",
            "template_mapping",
            row.id,
            key=f"mapping.auto_applied:{row.id}",
            payload={"template_id": str(tpl.id), "version": version, "document_id": str(doc.id)},
        )
        return row
    return None


def confirm(ctx: Ctx, document_id: uuid.UUID, body: dict[str, Any]) -> dict[str, Any]:
    """Create the questionnaire. With no mapping in the body, a recognized approved mapping is reused."""
    watch = Stopwatch()
    db = ctx.db
    doc = _load_document(ctx, document_id, lock=True)
    if doc.parse_status not in ("detected", "awaiting_mapping") or doc.adapter is None:
        raise conflict("import_closed", "This file has already been imported or cannot be imported.")
    adapter = get_adapter(doc.adapter)
    profile = _profile_with(doc, body)
    parsed = _parse(ctx, adapter, doc, profile)
    proposal = adapter.propose_mapping(parsed, (body.get("mapping") or {}).get("header_row"))
    requested = body.get("mapping")
    tpl, mapping_row, reused, reason = resolve_mapping(ctx, doc, adapter, parsed, proposal, body)
    mapping = mapping_row.mapping
    extraction = adapter.extract(parsed, mapping)
    title = (body.get("title") or "").strip() or (doc.filename or "Questionnaire").rsplit(".", 1)[0]
    qn = Questionnaire(
        display_id=next_display_ids(db, "questionnaire_display_seq", "QN", 1)[0],
        origin="live",
        title=title[:300],
        customer_name=(body.get("customer_name") or None),
        due_at=_parse_dt(body.get("due_at")),
        received_at=_parse_dt(body.get("received_at")),
        source_document_id=doc.id,
        template_mapping_id=mapping_row.id,
        created_by=ctx.principal.person_id,
    )
    db.add(qn)
    db.flush()

    kinds = {r.ordinal: r for r in extraction.records}
    record_rows = []
    record_ids: dict[int, uuid.UUID] = {}
    for rec in parsed.records:
        rid = uuid7()
        record_ids[rec.ordinal] = rid
        er = kinds.get(rec.ordinal)
        record_rows.append(
            {
                "id": rid,
                "document_id": doc.id,
                "ordinal": rec.ordinal,
                "kind": er.kind if er else "unknown",
                "status": er.status if er else "failed",
                "reason": er.reason if er else "not_classified",
                "source_ref": rec.source_ref,
                "record_fingerprint": rec.fingerprint,
                "question_id": None,
            }
        )
    display = next_display_ids(db, "question_display_seq", "Q", len(extraction.questions))
    question_rows, answer_rows = [], []
    for i, q in enumerate(extraction.questions):
        qid = uuid7()
        current_version = None
        if q.prefilled:
            current_version = uuid7()
            answer_rows.append(
                {
                    "id": current_version,
                    "question_id": qid,
                    "version": 1,
                    "parent_version_id": None,
                    "choice": q.prefilled.get("choice") or None,
                    "text": q.prefilled.get("text") or "",
                    "origin": "prefilled",
                    "author_id": None,
                    "persistence_decision": None,
                    "display_id": None,
                }
            )
        question_rows.append(
            {
                "id": qid,
                "display_id": display[i],
                "questionnaire_id": qn.id,
                "ordinal": q.ordinal,
                "section": q.section,
                "text": q.text,
                "guidance": q.guidance,
                "vendor_question_id": q.vendor_question_id,
                "constraints": q.constraints,
                "targets": q.targets,
                "source_record_id": record_ids.get(q.ordinal),
                "status": "open",
                "current_answer_version_id": current_version,
                "approved_answer_version_id": None,
                "revision": 0,
                "is_follow_up": False,
                "assignee_id": None,
            }
        )
    by_ordinal = {r["ordinal"]: r for r in record_rows}
    for qr in question_rows:
        by_ordinal[qr["ordinal"]]["question_id"] = qr["id"]
    if record_rows:
        db.execute(insert(SourceRecord), record_rows)
    if question_rows:
        db.execute(insert(Question), question_rows)
    if answer_rows:
        db.execute(insert(AnswerVersion), answer_rows)

    doc.parse_status = "parsed"
    doc.format_profile = parsed.profile
    doc.template_mapping_id = mapping_row.id
    statuses = Counter(r["status"] for r in record_rows)
    ctx.event(
        "mapping.applied",
        "document",
        doc.id,
        key=f"mapping.applied:{doc.id}",
        correlation_id=qn.id,
        payload={"template_id": str(tpl.id), "mapping_version": mapping_row.version, "reused": reused},
    )
    ctx.event(
        "document.parsed",
        "document",
        doc.id,
        key=f"document.parsed:{doc.id}",
        correlation_id=qn.id,
        payload={
            "adapter": adapter.kind,
            "records_by_kind": extraction.counts,
            "records_by_status": dict(statuses),
            "questions": len(question_rows),
            "warnings": [w.code for w in extraction.warnings],
            "confirmation": None if reused and requested is None else (reason or "confirmed"),
            "duration_ms": watch.ms(),
        },
    )
    ctx.event(
        "questionnaire.created",
        "questionnaire",
        qn.id,
        key=f"questionnaire.created:{qn.id}",
        correlation_id=qn.id,
        payload={
            "origin": "live",
            "source": "import",
            "document_id": str(doc.id),
            "question_count": len(question_rows),
            "prefilled_count": len(answer_rows),
            "received_at": qn.received_at.isoformat() if qn.received_at else None,
        },
    )
    return {"questionnaire_id": str(qn.id), "display_id": qn.display_id, "questions": len(question_rows)}


def list_imports(db: Session, limit: int = 100) -> list[dict[str, Any]]:
    docs = db.scalars(
        select(Document)
        .where(Document.origin == "live", Document.deleted_at.is_(None))
        .order_by(Document.created_at.desc())
        .limit(limit)
    )
    out = []
    for d in docs:
        qn = db.scalars(select(Questionnaire.id).where(Questionnaire.source_document_id == d.id)).first()
        item = document_out(d)
        item["questionnaire_id"] = str(qn) if qn else None
        out.append(item)
    return out


def get_import(ctx: Ctx, document_id: uuid.UUID) -> dict[str, Any]:
    """Resume an import awaiting confirmation (e.g. after a page reload)."""
    doc = _load_document(ctx, document_id)
    out: dict[str, Any] = {"document": document_out(doc)}
    if doc.parse_status not in ("detected", "awaiting_mapping") or doc.adapter is None:
        qn = ctx.db.scalars(
            select(Questionnaire.id).where(Questionnaire.source_document_id == doc.id)
        ).first()
        out["questionnaire_id"] = str(qn) if qn else None
        out["state"] = doc.parse_status
        return out
    adapter = get_adapter(doc.adapter)
    parsed = _parse(ctx, adapter, doc, doc.format_profile or {})
    proposal = adapter.propose_mapping(parsed)
    needs = tuple((doc.format_profile or {}).get("needs_confirmation") or ())
    out.update(_state(ctx, adapter, parsed, proposal, needs))
    out["detection"] = {
        "adapter": doc.adapter,
        "profile": doc.format_profile,
        "needs_confirmation": list(needs),
    }
    out["records"] = _records_preview(parsed)
    return out
