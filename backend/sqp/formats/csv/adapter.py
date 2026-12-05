"""The CSV format adapter (11 §3): implements `sqp.core.format_port.FormatAdapter`."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from sqp.core.format_port import (
    Detection,
    ExportArtifact,
    ExportPlan,
    ExtractionResult,
    FieldWrite,
    FormatError,
    Issue,
    Limits,
    MappingProposal,
    ParsedRecord,
    ParsedSource,
    Problem,
    SourceInput,
    TargetInfo,
    VerificationReport,
)
from sqp.formats.csv import dialect
from sqp.formats.csv import export as csv_export
from sqp.formats.csv import mapping as csv_mapping
from sqp.formats.csv.extract import extract as csv_extract
from sqp.formats.csv.formula import classify
from sqp.formats.csv.tokenizer import Record, tokenize

PREVIEW_RECORDS = 30


@dataclass
class _State:
    records: list[Record]
    decoded: dialect.Decoded


def _check_size(source: SourceInput, limits: Limits) -> None:
    if len(source.data) > limits.max_bytes:
        raise FormatError(
            Problem(
                "limit_exceeded",
                f"File is larger than the {limits.max_bytes} byte safety limit",
                detail={"limit": limits.max_bytes, "size": len(source.data)},
            ),
            status="unsupported",
        )
    if not source.data:
        raise FormatError(Problem("empty_file", "The file is empty"), status="malformed")


def _tokenize_all(decoded: dialect.Decoded, delimiter: str, limits: Limits) -> list[Record]:
    return list(
        tokenize(
            decoded.text,
            delimiter=delimiter,
            encoding=decoded.encoding,
            base=len(decoded.bom),
            max_records=limits.max_records,
            max_field_chars=limits.max_field_chars,
        )
    )


def _profile(decoded: dialect.Decoded, delimiter: str, records: list[Record]) -> dict[str, Any]:
    terms = dialect.terminator_summary(records)
    return {
        "adapter": "csv",
        "media_type": "text/csv",
        "encoding": decoded.encoding,
        "encoding_label": dialect.ENCODING_LABELS[decoded.encoding],
        "bom": bool(decoded.bom),
        "delimiter": delimiter,
        "quote": '"',
        "terminators": terms,
        "dominant_terminator": dialect.dominant_terminator(terms),
        "mixed_terminators": sum(1 for v in terms.values() if v) > 1,
        "trailing_newline": bool(records and records[-1].terminator),
        "multiline_newline": dialect.multiline_convention(records),
        "record_count": len(records),
    }


def _column_letter(index: int) -> str:
    out = ""
    n = index + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _record_fingerprint(data: bytes, r: Record) -> str:
    return hashlib.sha256(data[r.start : r.end]).hexdigest()


class CsvAdapter:
    kind = "csv"

    def detect(self, source: SourceInput, limits: Limits) -> Detection:
        _check_size(source, limits)
        decoded = dialect.decode(source.data)
        choice = dialect.detect_delimiter(decoded)
        records = _tokenize_all(decoded, choice.delimiter, limits)  # validates the whole file
        profile = _profile(decoded, choice.delimiter, records)
        needs = []
        preview: dict[str, Any] = {
            "delimiter_candidates": choice.candidates,
            "records": [list(r.values) for r in records[:PREVIEW_RECORDS]],
        }
        if decoded.needs_confirmation:
            needs.append("encoding_windows_1252")
            preview["non_ascii"] = dialect.non_ascii_preview(decoded.text)
        if choice.ambiguous:
            needs.append("delimiter_ambiguous")
        confidence = choice.confidence * (0.5 if decoded.needs_confirmation else 1.0)
        return Detection("csv", profile, round(confidence, 3), tuple(needs), preview)

    def parse(self, source: SourceInput, profile: dict[str, Any], limits: Limits) -> ParsedSource:
        _check_size(source, limits)
        decoded = dialect.decode(source.data, profile["encoding"])
        delimiter = profile["delimiter"]
        if delimiter not in dialect.DELIMITERS:
            raise FormatError(
                Problem("unsupported_delimiter", f"Unsupported delimiter {delimiter!r}"), status="unsupported"
            )
        records = _tokenize_all(decoded, delimiter, limits)
        full = _profile(decoded, delimiter, records)
        parsed = [
            ParsedRecord(
                r.ordinal,
                r.values,
                {
                    "start": r.start,
                    "end": r.end,
                    "terminator": dialect.TERMINATOR_NAMES.get(r.terminator, ""),
                    "line": r.line,
                    "fields": [[f.start, f.end, f.quoted] for f in r.fields],
                },
                _record_fingerprint(source.data, r),
            )
            for r in records
        ]
        return ParsedSource("csv", full, parsed, _State(records, decoded))

    def propose_mapping(self, parsed: ParsedSource, header_row: int | None = None) -> MappingProposal:
        st: _State = parsed.opaque
        return csv_mapping.propose(st.records, parsed.profile["delimiter"], header_row)

    def fingerprint(self, parsed: ParsedSource, header_row: int) -> tuple[str, tuple[str, ...]]:
        st: _State = parsed.opaque
        header = next((r.values for r in st.records if r.ordinal == header_row), ())
        return csv_mapping.fingerprint(parsed.profile["delimiter"], header_row, header), header

    def extract(self, parsed: ParsedSource, mapping: dict[str, Any]) -> ExtractionResult:
        st: _State = parsed.opaque
        return csv_extract(st.records, mapping)

    def locate(self, parsed: ParsedSource, mapping: dict[str, Any], target: dict[str, Any]) -> TargetInfo:
        st: _State = parsed.opaque
        ordinal, col = target.get("ordinal"), target.get("field")
        rec = next((r for r in st.records if r.ordinal == ordinal), None)
        if rec is None or not isinstance(col, int):
            return TargetInfo("unknown location", "", exists=False)
        header = next((r for r in st.records if r.ordinal == mapping.get("header_row")), None)
        name = header.fields[col].value.strip() if header and col < len(header.fields) else ""
        label = f"line {rec.line}, column {_column_letter(col)}" + (f" ({name})" if name else "")
        if col >= len(rec.fields):
            return TargetInfo(label, "", exists=False)
        return TargetInfo(label, rec.fields[col].value)

    def plan_export(
        self, parsed: ParsedSource, mapping: dict[str, Any], writes: list[FieldWrite], options: dict[str, Any]
    ) -> ExportPlan:
        st: _State = parsed.opaque
        extraction = csv_extract(st.records, mapping)
        q_ordinals = {q.ordinal for q in extraction.questions}
        splices, issues, noop = csv_export.plan(
            st.records, parsed.profile, mapping, q_ordinals, writes, options
        )
        # Customer-provided fields are never modified; formula-like ones are reported as a safety notice.
        written = {(s.ordinal, i) for s in splices for i, _ in s.fields}
        risky = []
        for r in st.records:
            if r.ordinal <= mapping["header_row"]:
                continue
            for f in r.fields:
                if (r.ordinal, f.index) not in written and classify(f.value) == "executable_risk":
                    risky.append({"line": r.line, "field": f.index + 1})
        if risky:
            issues.append(
                Issue(
                    "customer_formula",
                    "info",
                    f"{len(risky)} customer-provided fields look like formulas; they are exported unchanged",
                    detail={"count": len(risky), "locations": risky[:50]},
                )
            )
        return ExportPlan(
            "csv", writes, len(splices), issues, {"splices": splices, "noop": noop, "profile": parsed.profile}
        )

    def render(self, source: SourceInput, plan: ExportPlan) -> ExportArtifact:
        data = csv_export.render(source.data, plan.opaque["splices"])
        return ExportArtifact("text/csv", data=data)

    def verify(self, source: SourceInput, artifact: ExportArtifact, plan: ExportPlan) -> VerificationReport:
        assert artifact.data is not None
        profile = plan.opaque.get("profile") if isinstance(plan.opaque, dict) else None
        if profile is None:
            raise ValueError("plan has no profile")
        checks, issues = csv_export.verify(source.data, artifact.data, profile, plan.opaque["splices"])
        return VerificationReport(all(checks.values()), checks, issues)
