"""The format adapter contract (11 §2). The core depends only on this module, never on `sqp.formats`.

Adapters (CSV now; XLSX, DOCX or a browser capture later) register themselves in `REGISTRY` at
application wiring time. Everything an adapter needs to find its place in a source again lives in
opaque `source_ref` / `target` dictionaries that the core stores and hands back without reading.

Profiles are opaque too, except for two optional keys the core reads: `media_type` (stored on the
document) and `export_output` (`"file"`, the default, or `"fill_plan"` for sources such as a portal
capture whose export is a list of values the user applies; the application never submits it).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Severity = Literal["block", "warn", "info"]
Slot = Literal["choice", "text"]

# Roles a column (or a field of a non-file source) can take (11 §4.1).
ROLES = (
    "question_id",
    "question_text",
    "section",
    "response",
    "explanation",
    "allowed_values",
    "required",
    "guidance",
    "vendor_metadata",
    "ignored",
)
WRITABLE_ROLES = frozenset({"response", "explanation"})


@dataclass(frozen=True)
class Limits:
    """Configurable safety limits (05 T5). Not workload caps (A1/A2)."""

    max_bytes: int = 50 * 1024 * 1024
    max_records: int = 200_000
    max_field_chars: int = 1_000_000


@dataclass(frozen=True)
class SourceInput:
    data: bytes
    filename: str


@dataclass(frozen=True)
class Problem:
    """A located problem. `code` is a stable reason code used in events and metrics."""

    code: str
    message: str
    byte_offset: int | None = None
    line: int | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.byte_offset is not None:
            out["byte_offset"] = self.byte_offset
        if self.line is not None:
            out["line"] = self.line
        if self.detail:
            out["detail"] = self.detail
        return out


class FormatError(Exception):
    """The whole document is rejected; nothing is partially imported (11 §3.1)."""

    def __init__(self, problem: Problem, *, status: Literal["malformed", "unsupported"] = "malformed"):
        super().__init__(problem.message)
        self.problem = problem
        self.status = status


class MappingInvalid(ValueError):
    """The operator's mapping cannot be applied to this source."""


@dataclass(frozen=True)
class TargetInfo:
    """A human-readable location of a write target and the value currently there (export preview)."""

    label: str
    original: str
    exists: bool = True


@dataclass(frozen=True)
class Detection:
    kind: str
    profile: dict[str, Any]
    confidence: float
    # Reasons the operator must confirm the profile before import continues (e.g. Windows-1252).
    needs_confirmation: tuple[str, ...] = ()
    preview: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ParsedRecord:
    ordinal: int
    values: tuple[str, ...]
    source_ref: dict[str, Any]
    fingerprint: str


@dataclass
class ParsedSource:
    kind: str
    profile: dict[str, Any]
    records: list[ParsedRecord]
    opaque: Any = None  # adapter-private state (e.g. the tokenized byte spans)


@dataclass(frozen=True)
class ColumnProposal:
    index: int
    label: str
    role: str
    confidence: float
    hints: tuple[str, ...] = ()  # values seen in existing responses: hints only, never constraints


@dataclass(frozen=True)
class MappingProposal:
    header_row: int
    header: tuple[str, ...]
    fingerprint: str
    columns: tuple[ColumnProposal, ...]
    write_authorized: tuple[int, ...]
    constraints: dict[str, dict[str, Any]]
    confident: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExtractedQuestion:
    ordinal: int
    text: str
    section: str | None
    vendor_question_id: str | None
    constraints: dict[str, Any]
    prefilled: dict[str, Any] | None  # {"choice": str | None, "text": str}
    guidance: str | None
    targets: dict[str, dict[str, Any]]  # slot -> opaque write target; only write-authorized slots


@dataclass(frozen=True)
class ExtractedRecord:
    ordinal: int
    kind: str
    status: str
    reason: str | None = None


@dataclass
class ExtractionResult:
    records: list[ExtractedRecord]
    questions: list[ExtractedQuestion]
    warnings: list[Problem]
    counts: dict[str, int]


@dataclass(frozen=True)
class FieldWrite:
    question_id: str
    slot: Slot
    target: dict[str, Any]
    value: str


@dataclass(frozen=True)
class Issue:
    check: str
    severity: Severity
    message: str
    question_id: str | None = None
    slot: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "severity": self.severity,
            "message": self.message,
            "question_id": self.question_id,
            "slot": self.slot,
            "detail": self.detail,
        }


@dataclass
class ExportPlan:
    kind: str
    writes: list[FieldWrite]
    applied: int
    issues: list[Issue]
    opaque: Any = None


@dataclass(frozen=True)
class ExportArtifact:
    media_type: str
    data: bytes | None = None
    fill_plan: tuple[dict[str, Any], ...] | None = None  # non-file sources: values applied by the user


@dataclass
class VerificationReport:
    ok: bool
    checks: dict[str, bool]
    issues: list[Issue]


class FormatAdapter(Protocol):
    kind: str

    def detect(self, source: SourceInput, limits: Limits) -> Detection: ...

    def parse(self, source: SourceInput, profile: dict[str, Any], limits: Limits) -> ParsedSource: ...

    def propose_mapping(self, parsed: ParsedSource, header_row: int | None = None) -> MappingProposal: ...

    def fingerprint(self, parsed: ParsedSource, header_row: int) -> tuple[str, tuple[str, ...]]: ...

    def extract(self, parsed: ParsedSource, mapping: dict[str, Any]) -> ExtractionResult: ...

    def locate(self, parsed: ParsedSource, mapping: dict[str, Any], target: dict[str, Any]) -> TargetInfo: ...

    def plan_export(
        self, parsed: ParsedSource, mapping: dict[str, Any], writes: list[FieldWrite], options: dict[str, Any]
    ) -> ExportPlan: ...

    def render(self, source: SourceInput, plan: ExportPlan) -> ExportArtifact: ...

    def verify(
        self, source: SourceInput, artifact: ExportArtifact, plan: ExportPlan
    ) -> VerificationReport: ...


REGISTRY: dict[str, FormatAdapter] = {}


def register(adapter: FormatAdapter) -> None:
    REGISTRY[adapter.kind] = adapter


def get_adapter(kind: str) -> FormatAdapter:
    try:
        return REGISTRY[kind]
    except KeyError:
        raise LookupError(f"no format adapter registered for {kind!r}") from None
