"""Export by byte splicing, and independent verification (11 §5.2–5.5).

The export is built from the immutable original bytes: only the byte spans of written fields are
replaced; every other byte is copied. Writes are applied in descending offset order so replacements of
different lengths never shift each other. The verifier re-tokenizes the output with this tokenizer and,
separately, with Python's `csv` module, and checks structure (V9), untouched bytes (V10) and written
values (V11).
"""

from __future__ import annotations

import csv
import io
import sys
from dataclasses import dataclass
from typing import Any

from sqp.core.format_port import FieldWrite, FormatError, Issue
from sqp.formats.csv.dialect import decode
from sqp.formats.csv.formula import classify
from sqp.formats.csv.tokenizer import Record, tokenize

NEWLINES = {"CRLF": "\r\n", "LF": "\n", "CR": "\r"}


@dataclass(frozen=True)
class Splice:
    start: int
    end: int
    data: bytes
    ordinal: int
    fields: tuple[tuple[int, str], ...]  # (field index, expected decoded value)
    extension: bool = False


def _normalize_newlines(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _same_text(original: str, approved: str) -> bool:
    return _normalize_newlines(original) == _normalize_newlines(approved)


def export_newline(profile: dict[str, Any]) -> str:
    return NEWLINES[profile.get("multiline_newline") or profile.get("dominant_terminator") or "CRLF"]


def encode_value(value: str, profile: dict[str, Any]) -> str:
    """Internal text uses \\n; convert to the file's multiline convention."""
    return _normalize_newlines(value).replace("\n", export_newline(profile))


def field_token(value: str, *, delimiter: str, quote: str, was_quoted: bool) -> str:
    needs = (
        was_quoted
        or delimiter in value
        or quote in value
        or "\r" in value
        or "\n" in value
        or value != value.strip()
    )
    if not needs:
        return value
    return quote + value.replace(quote, quote + quote) + quote


def unrepresentable(value: str, encoding: str) -> list[str]:
    bad = []
    for ch in dict.fromkeys(value):
        try:
            ch.encode(encoding)
        except UnicodeEncodeError:
            bad.append(ch)
    return bad


def plan(
    records: list[Record],
    profile: dict[str, Any],
    mapping: dict[str, Any],
    question_ordinals: set[int],
    writes: list[FieldWrite],
    options: dict[str, Any],
) -> tuple[list[Splice], list[Issue], int]:
    enc: str = profile["encoding"]
    delim: str = profile["delimiter"]
    quote: str = profile.get("quote", '"')
    roles: list[str] = mapping["roles"]
    authorized = set(mapping.get("write_authorized") or [])
    acknowledged: set[tuple[str, str]] = set(options.get("acknowledged_formulas") or [])
    allow_extension = bool(options.get("confirm_structural_extensions"))
    by_ordinal = {r.ordinal: r for r in records}
    issues: list[Issue] = []
    splices: list[Splice] = []
    extensions: dict[int, dict[int, tuple[str, str]]] = {}
    seen_targets: set[tuple[int, int]] = set()
    noop = 0

    for w in writes:
        ordinal, col = w.target.get("ordinal"), w.target.get("field")
        rec = by_ordinal.get(ordinal) if isinstance(ordinal, int) else None
        # V5: only write-authorized response/explanation fields of question records.
        if (
            rec is None
            or not isinstance(col, int)
            or col not in authorized
            or col >= len(roles)
            or roles[col] not in ("response", "explanation")
            or ordinal not in question_ordinals
            or (ordinal, col) in seen_targets
        ):
            issues.append(
                Issue(
                    "V5",
                    "block",
                    "Write target is not an authorized field of a question record",
                    w.question_id,
                    w.slot,
                    {"target": w.target},
                )
            )
            continue
        seen_targets.add((ordinal, col))
        value = encode_value(w.value, profile)
        bad = unrepresentable(value, enc)
        if bad:
            issues.append(
                Issue(
                    "V6",
                    "block",
                    f"Characters cannot be represented in {profile.get('encoding_label', enc)}",
                    w.question_id,
                    w.slot,
                    {"characters": bad[:20]},
                )
            )
            continue
        cls = classify(w.value)
        if cls == "executable_risk":
            if (w.question_id, w.slot) in acknowledged:
                issues.append(
                    Issue(
                        "V7",
                        "info",
                        "Formula-like value acknowledged",
                        w.question_id,
                        w.slot,
                        {"class": cls, "acknowledged": True},
                    )
                )
            else:
                issues.append(
                    Issue(
                        "V7",
                        "block",
                        "Value could run as a formula in spreadsheet software",
                        w.question_id,
                        w.slot,
                        {"class": cls},
                    )
                )
                continue
        elif cls == "leading_symbol_text":
            issues.append(
                Issue(
                    "V7",
                    "info",
                    "Starts with a symbol; may display oddly in a spreadsheet",
                    w.question_id,
                    w.slot,
                    {"class": cls},
                )
            )
        if col >= len(rec.fields):
            extensions.setdefault(ordinal, {})[col] = (value, w.question_id)
            continue
        f = rec.fields[col]
        if _same_text(f.value, w.value):
            # No-op writes keep the original bytes (11 §5.2 step 4). Line breaks are compared normalized:
            # an approved copy of an existing value must not re-encode its CRLF/LF/CR bytes.
            noop += 1
            continue
        token = field_token(value, delimiter=delim, quote=quote, was_quoted=f.quoted)
        splices.append(Splice(f.start, f.end, token.encode(enc), ordinal, ((col, value),)))

    for ordinal, cols in sorted(extensions.items()):
        rec = by_ordinal[ordinal]
        if not allow_extension:
            for col, (_, qid) in cols.items():
                issues.append(
                    Issue(
                        "structural_extension",
                        "block",
                        "The record ends before this field; writing it adds fields and needs confirmation",
                        qid,
                        None,
                        {"ordinal": ordinal, "field": col, "record_fields": len(rec.fields)},
                    )
                )
            continue
        parts: list[str] = []
        expected: list[tuple[int, str]] = []
        for i in range(len(rec.fields), max(cols) + 1):
            v = cols[i][0] if i in cols else ""
            parts.append(delim + field_token(v, delimiter=delim, quote=quote, was_quoted=False))
            expected.append((i, v))
        splices.append(Splice(rec.end, rec.end, "".join(parts).encode(enc), ordinal, tuple(expected), True))
    return splices, issues, noop


def render(original: bytes, splices: list[Splice]) -> bytes:
    if not splices:
        return bytes(original)  # still a fresh copy through the same path
    out = bytearray(original)
    for s in sorted(splices, key=lambda s: s.start, reverse=True):
        out[s.start : s.end] = s.data
    return bytes(out)


def _csv_rows(text: str, delimiter: str, quote: str) -> list[list[str]]:
    csv.field_size_limit(sys.maxsize)
    rows = list(
        csv.reader(
            io.StringIO(text, newline=""),
            delimiter=delimiter,
            quotechar=quote,
            doublequote=True,
            strict=False,
        )
    )
    return [r if r else [""] for r in rows]


def verify(
    original: bytes, output: bytes, profile: dict[str, Any], splices: list[Splice]
) -> tuple[dict[str, bool], list[Issue]]:
    issues: list[Issue] = []
    checks = {"V9": True, "V10": True, "V11": True, "V11_independent": True}
    enc, delim, quote = profile["encoding"], profile["delimiter"], profile.get("quote", '"')

    # V10: every byte outside written spans equals the original.
    prev = 0
    cur = 0
    for s in sorted(splices, key=lambda s: s.start):
        seg = original[prev : s.start]
        if output[cur : cur + len(seg)] != seg:
            checks["V10"] = False
            break
        cur += len(seg)
        if output[cur : cur + len(s.data)] != s.data:
            checks["V10"] = False
            break
        cur += len(s.data)
        prev = s.end
    else:
        if output[cur:] != original[prev:]:
            checks["V10"] = False
    if not checks["V10"]:
        issues.append(Issue("V10", "block", "Bytes outside written fields changed (defect)"))

    try:
        d_orig = decode(original, enc)
        d_out = decode(output, enc)
    except FormatError as exc:
        issues.append(Issue("V9", "block", f"Output does not decode: {exc.problem.message} (defect)"))
        return {k: False for k in checks}, issues
    base = len(d_out.bom)
    try:
        orig_recs = list(
            tokenize(d_orig.text, delimiter=delim, encoding=enc, base=len(d_orig.bom), quote=quote)
        )
        out_recs = list(tokenize(d_out.text, delimiter=delim, encoding=enc, base=base, quote=quote))
    except FormatError as exc:
        issues.append(Issue("V9", "block", f"Output does not tokenize: {exc.problem.message} (defect)"))
        return {k: False for k in checks}, issues

    extended = {s.ordinal: max(i for i, _ in s.fields) + 1 for s in splices if s.extension}
    if len(orig_recs) != len(out_recs) or d_orig.bom != d_out.bom:
        checks["V9"] = False
    else:
        for a, b in zip(orig_recs, out_recs, strict=True):
            want = extended.get(a.ordinal, len(a.fields))
            if a.terminator != b.terminator or len(b.fields) != want:
                checks["V9"] = False
                break
    if not checks["V9"]:
        issues.append(Issue("V9", "block", "Output structure differs from the original (defect)"))
        checks["V11"] = checks["V11_independent"] = False
        return checks, issues

    expected: dict[tuple[int, int], str] = {}
    for s in splices:
        for col, val in s.fields:
            expected[(s.ordinal, col)] = val
    for (ordinal, col), val in expected.items():
        if out_recs[ordinal].fields[col].value != val:
            checks["V11"] = False
            issues.append(
                Issue(
                    "V11",
                    "block",
                    "A written field does not hold the approved value (defect)",
                    detail={"ordinal": ordinal, "field": col},
                )
            )
            break

    # Independent verifier: a different code path (Python's csv module) for every field value.
    try:
        a_rows = _csv_rows(d_orig.text, delim, quote)
        b_rows = _csv_rows(d_out.text, delim, quote)
    except csv.Error:
        checks["V11_independent"] = False
    else:
        if len(a_rows) != len(b_rows):
            checks["V11_independent"] = False
        else:
            for i, (ra, rb) in enumerate(zip(a_rows, b_rows, strict=True)):
                want_row = list(ra) + [""] * (extended.get(i, len(ra)) - len(ra))
                for (o, col), val in expected.items():
                    if o == i:
                        want_row[col] = val
                if rb != want_row:
                    checks["V11_independent"] = False
                    break
    if not checks["V11_independent"]:
        issues.append(Issue("V11", "block", "Independent re-read of the output disagrees (defect)"))
    return checks, issues
