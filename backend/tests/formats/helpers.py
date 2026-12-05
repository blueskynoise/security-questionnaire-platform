"""Shared helpers: drive the CSV adapter through the same port the application uses."""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from typing import Any

from sqp.core.format_port import (
    ExportArtifact,
    ExportPlan,
    ExtractionResult,
    FieldWrite,
    Limits,
    ParsedSource,
    SourceInput,
    VerificationReport,
)
from sqp.formats.csv.adapter import CsvAdapter

ADAPTER = CsvAdapter()
LIMITS = Limits()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@dataclass
class Loaded:
    src: SourceInput
    parsed: ParsedSource
    mapping: dict[str, Any]
    extraction: ExtractionResult

    def question(self, n: int) -> Any:
        return self.extraction.questions[n]


def load(data: bytes, mapping: dict[str, Any] | None = None, profile: dict[str, Any] | None = None) -> Loaded:
    src = SourceInput(data, "t.csv")
    if profile is None:
        profile = ADAPTER.detect(src, LIMITS).profile
    parsed = ADAPTER.parse(src, profile, LIMITS)
    if mapping is None:
        p = ADAPTER.propose_mapping(parsed)
        mapping = {
            "header_row": p.header_row,
            "roles": [c.role for c in p.columns],
            "write_authorized": list(p.write_authorized),
            "constraints": {k: {"allowed_values": v["allowed_values"]} for k, v in p.constraints.items()},
        }
    return Loaded(src, parsed, mapping, ADAPTER.extract(parsed, mapping))


@dataclass
class Exported:
    plan: ExportPlan
    artifact: ExportArtifact
    report: VerificationReport

    @property
    def data(self) -> bytes:
        assert self.artifact.data is not None
        return self.artifact.data

    def blocking(self) -> list[str]:
        return [i.check for i in self.plan.issues if i.severity == "block"]


def export(loaded: Loaded, values: dict[int, dict[str, str]] | None = None, **options: Any) -> Exported:
    """values: question index -> {slot: value}."""
    writes = []
    for qi, slots in (values or {}).items():
        q = loaded.question(qi)
        for slot, v in slots.items():
            writes.append(FieldWrite(f"q{qi}", slot, q.targets[slot], v))  # type: ignore[arg-type]
    plan = ADAPTER.plan_export(loaded.parsed, loaded.mapping, writes, options)
    art = ADAPTER.render(loaded.src, plan)
    return Exported(plan, art, ADAPTER.verify(loaded.src, art, plan))


def csv_rows(data: bytes, encoding: str, delimiter: str = ",") -> list[list[str]]:
    text = data.decode(encoding)
    if text.startswith("﻿"):
        text = text[1:]
    return [r or [""] for r in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)]


def changed_ranges(a: bytes, b: bytes) -> tuple[int, int, int]:
    """Common prefix length and suffix length; used to show changes are confined."""
    p = 0
    while p < min(len(a), len(b)) and a[p] == b[p]:
        p += 1
    s = 0
    while s < min(len(a), len(b)) - p and a[-1 - s] == b[-1 - s]:
        s += 1
    return p, s, len(b) - p - s
