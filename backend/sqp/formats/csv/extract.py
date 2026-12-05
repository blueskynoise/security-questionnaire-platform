"""Record classification and question extraction (11 §3.3–3.4, §4.5–4.6). Every record is kept."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqp.core.format_port import (
    ROLES,
    WRITABLE_ROLES,
    ExtractedQuestion,
    ExtractedRecord,
    ExtractionResult,
    MappingInvalid,
    Problem,
)
from sqp.formats.csv.mapping import is_truthy, parse_allowed_cell
from sqp.formats.csv.tokenizer import Record

INSTRUCTION_LEN = 120  # a lone cell this long reads as instructions, shorter as a heading


__all__ = ["MappingInvalid", "extract", "slot_binding", "validate_mapping"]


def validate_mapping(mapping: dict[str, Any], width: int) -> None:
    roles = mapping.get("roles")
    if not isinstance(roles, list) or not roles:
        raise MappingInvalid("roles must be a non-empty list")
    if len(roles) > width:
        raise MappingInvalid("more roles than columns")
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise MappingInvalid(f"unknown roles: {sorted(set(bad))}")
    if "question_text" not in roles:
        raise MappingInvalid("a question text column is required")
    for single in ("response", "explanation", "question_id", "section", "allowed_values", "required"):
        if roles.count(single) > 1:
            raise MappingInvalid(f"at most one {single} column")
    if "response" not in roles and "explanation" not in roles:
        raise MappingInvalid("a response or explanation column is required")
    for idx in mapping.get("write_authorized", []):
        if not isinstance(idx, int) or idx >= len(roles) or roles[idx] not in WRITABLE_ROLES:
            raise MappingInvalid("only response and explanation columns can be write-authorized")
    for key, cfg in (mapping.get("constraints") or {}).items():
        if not key.isdigit() or int(key) >= len(roles) or roles[int(key)] not in WRITABLE_ROLES:
            raise MappingInvalid("constraints apply to response or explanation columns only")
        allowed = cfg.get("allowed_values")
        if allowed is not None and (
            not isinstance(allowed, list) or not allowed or not all(isinstance(a, str) and a for a in allowed)
        ):
            raise MappingInvalid("allowed_values must be a non-empty list of strings")
        if allowed is not None and roles[int(key)] != "response":
            raise MappingInvalid("allowed values apply to the response column only")
        ml = cfg.get("max_length")
        if ml is not None and (not isinstance(ml, int) or ml < 1):
            raise MappingInvalid("max_length must be a positive integer")
        if cfg.get("match", "exact") not in ("exact", "case_insensitive"):
            raise MappingInvalid("match must be exact or case_insensitive")
    hr = mapping.get("header_row")
    if not isinstance(hr, int) or hr < 0:
        raise MappingInvalid("header_row must be a non-negative integer")


def slot_binding(mapping: dict[str, Any]) -> dict[str, int]:
    """Which column holds the internal `choice` and `text` (11 §4.5)."""
    roles: list[str] = mapping["roles"]
    resp = roles.index("response") if "response" in roles else None
    expl = roles.index("explanation") if "explanation" in roles else None
    constraints = mapping.get("constraints") or {}
    constrained = resp is not None and (
        bool((constraints.get(str(resp)) or {}).get("allowed_values")) or "allowed_values" in roles
    )
    out: dict[str, int] = {}
    if resp is not None and (expl is not None or constrained):
        out["choice"] = resp
    elif resp is not None:
        out["text"] = resp
    if expl is not None:
        out["text"] = expl
    return out


def _cell(r: Record, idx: int | None) -> str:
    if idx is None or idx >= len(r.fields):
        return ""
    return r.fields[idx].value


def extract(records: list[Record], mapping: dict[str, Any]) -> ExtractionResult:
    width = max([len(r.fields) for r in records] + [len(mapping["roles"])])
    validate_mapping(mapping, width)
    roles: list[str] = mapping["roles"]
    header_row: int = mapping["header_row"]
    constraints = mapping.get("constraints") or {}
    authorized = set(mapping.get("write_authorized") or [])

    def idx(role: str) -> int | None:
        return roles.index(role) if role in roles else None

    q_cols = [i for i, r in enumerate(roles) if r == "question_text"]
    guidance_cols = [i for i, r in enumerate(roles) if r == "guidance"]
    i_id, i_sec, i_allowed, i_req = idx("question_id"), idx("section"), idx("allowed_values"), idx("required")
    slots = slot_binding(mapping)
    header = next((r for r in records if r.ordinal == header_row), None)
    header_width = len(header.fields) if header else len(roles)

    out_records: list[ExtractedRecord] = []
    questions: list[ExtractedQuestion] = []
    warnings: list[Problem] = []
    current_section: str | None = None
    ragged: list[int] = []
    short_targets: list[int] = []

    for r in records:
        if r.ordinal < header_row:
            out_records.append(ExtractedRecord(r.ordinal, "preamble", "n/a"))
            continue
        if r.ordinal == header_row:
            out_records.append(ExtractedRecord(r.ordinal, "header", "n/a"))
            continue
        if r.is_blank():
            out_records.append(ExtractedRecord(r.ordinal, "blank", "n/a"))
            continue
        if len(r.fields) != header_width:
            ragged.append(r.ordinal)
        text_parts = [_cell(r, i).strip() for i in q_cols]
        text = "\n".join(p for p in text_parts if p)
        sec_val = _cell(r, i_sec).strip()
        if text:
            section = sec_val or current_section
            if sec_val:
                current_section = sec_val
            qc: dict[str, Any] = {}
            if "choice" in slots:
                ccfg = dict(constraints.get(str(slots["choice"])) or {})
                row_allowed = parse_allowed_cell(_cell(r, i_allowed)) if i_allowed is not None else None
                allowed = row_allowed or ccfg.get("allowed_values")
                qc["choice"] = {
                    "allowed_values": allowed,
                    "source": "row" if row_allowed else ("mapping" if allowed else None),
                    "match": ccfg.get("match", "exact"),
                    "max_length": ccfg.get("max_length"),
                }
            if "text" in slots:
                tcfg = constraints.get(str(slots["text"])) or {}
                qc["text"] = {"max_length": tcfg.get("max_length")}
            if i_req is not None:
                qc["required"] = is_truthy(_cell(r, i_req))
            pre_choice = _cell(r, slots["choice"]) if "choice" in slots else ""
            pre_text = _cell(r, slots["text"]) if "text" in slots else ""
            prefilled = None
            if pre_choice.strip() or pre_text.strip():
                prefilled = {"choice": pre_choice if "choice" in slots else None, "text": pre_text}
            targets = {}
            for slot, col in slots.items():
                if col in authorized:
                    targets[slot] = {"ordinal": r.ordinal, "field": col}
                    if col >= len(r.fields):
                        short_targets.append(r.ordinal)
            guidance = "\n".join(_cell(r, i).strip() for i in guidance_cols if _cell(r, i).strip()) or None
            vid = _cell(r, i_id).strip() or None
            questions.append(
                ExtractedQuestion(r.ordinal, text, section, vid, qc, prefilled, guidance, targets)
            )
            out_records.append(ExtractedRecord(r.ordinal, "question", "extracted"))
            continue
        non_empty = [f for f in r.fields if f.value.strip()]
        if sec_val:
            current_section = sec_val
            out_records.append(ExtractedRecord(r.ordinal, "section", "n/a"))
        elif (
            any(_cell(r, i).strip() for i in guidance_cols)
            or len(non_empty) == 1
            and len(non_empty[0].value.strip()) >= INSTRUCTION_LEN
        ):
            out_records.append(ExtractedRecord(r.ordinal, "instruction", "n/a"))
        elif len(non_empty) == 1:
            current_section = non_empty[0].value.strip()
            out_records.append(ExtractedRecord(r.ordinal, "section", "n/a"))
        else:
            out_records.append(ExtractedRecord(r.ordinal, "unknown", "n/a", "no_question_text"))

    ids = Counter(q.vendor_question_id for q in questions if q.vendor_question_id)
    dups = sorted(v for v, n in ids.items() if n > 1)
    if dups:
        warnings.append(
            Problem(
                "duplicate_question_ids",
                f"{len(dups)} question identifiers appear more than once; each row is still its own question",
                detail={"count": len(dups), "examples": dups[:10]},
            )
        )
    missing = sum(1 for q in questions if not q.vendor_question_id)
    if i_id is not None and missing:
        warnings.append(
            Problem(
                "missing_question_ids", f"{missing} questions have no identifier", detail={"count": missing}
            )
        )
    if ragged:
        warnings.append(
            Problem(
                "ragged_records",
                f"{len(ragged)} records have a different number of fields than the header; preserved as is",
                detail={"count": len(ragged), "ordinals": ragged[:50]},
            )
        )
    if short_targets:
        warnings.append(
            Problem(
                "short_records",
                f"{len(short_targets)} question records end before their response field; writing to them "
                "needs explicit confirmation of a structural extension at export",
                detail={"count": len(short_targets), "ordinals": short_targets[:50]},
            )
        )
    counts = Counter(rec.kind for rec in out_records)
    return ExtractionResult(out_records, questions, warnings, dict(counts))
