"""A test-only adapter for a browser-portal capture (11 §2, §8).

Its source is a user-initiated JSON capture of visible question text and field descriptors; its
`source_ref`s are locators, not byte spans; its export is a FillPlan the user applies. Running the
whole workflow through it proves the core makes no file assumptions.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqp.core.format_port import (
    ColumnProposal,
    Detection,
    ExportArtifact,
    ExportPlan,
    ExtractedQuestion,
    ExtractedRecord,
    ExtractionResult,
    FieldWrite,
    FormatError,
    Issue,
    Limits,
    MappingInvalid,
    MappingProposal,
    ParsedRecord,
    ParsedSource,
    Problem,
    SourceInput,
    TargetInfo,
    VerificationReport,
)


def _capture(source: SourceInput) -> dict[str, Any]:
    try:
        data = json.loads(source.data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FormatError(Problem("not_a_capture", "Not a portal capture"), status="unsupported") from exc
    if not isinstance(data, dict) or "portal_capture" not in data:
        raise FormatError(Problem("not_a_capture", "Not a portal capture"), status="unsupported")
    return data["portal_capture"]  # type: ignore[no-any-return]


class FakePortalAdapter:
    kind = "portal"

    def detect(self, source: SourceInput, limits: Limits) -> Detection:
        cap = _capture(source)
        profile = {
            "adapter": "portal",
            "media_type": "application/json",
            "export_output": "fill_plan",
            "origin": cap["origin"],
            "page": cap["page"],
        }
        return Detection("portal", profile, 1.0)

    def parse(self, source: SourceInput, profile: dict[str, Any], limits: Limits) -> ParsedSource:
        cap = _capture(source)
        records = [
            ParsedRecord(
                i,
                (f["label"], f["question"], f.get("value", "")),
                {
                    "origin": cap["origin"],
                    "page": cap["page"],
                    "locator": f["locator"],
                    "label_hash": hashlib.sha256(f["label"].encode()).hexdigest()[:16],
                },
                hashlib.sha256(json.dumps(f, sort_keys=True).encode()).hexdigest(),
            )
            for i, f in enumerate(cap["fields"])
        ]
        return ParsedSource("portal", dict(profile), records, cap)

    def propose_mapping(self, parsed: ParsedSource, header_row: int | None = None) -> MappingProposal:
        fp, header = self.fingerprint(parsed, 0)
        cols = (
            ColumnProposal(0, "label", "question_id", 1.0),
            ColumnProposal(1, "question", "question_text", 1.0),
            ColumnProposal(2, "value", "response", 1.0),
        )
        return MappingProposal(0, header, fp, cols, (2,), {}, True)

    def fingerprint(self, parsed: ParsedSource, header_row: int) -> tuple[str, tuple[str, ...]]:
        locators = tuple(r.source_ref["locator"] for r in parsed.records)
        payload = json.dumps(["portal", parsed.profile["origin"], parsed.profile["page"], locators])
        return hashlib.sha256(payload.encode()).hexdigest(), ("label", "question", "value")

    def extract(self, parsed: ParsedSource, mapping: dict[str, Any]) -> ExtractionResult:
        if mapping.get("roles") != ["question_id", "question_text", "response"]:
            raise MappingInvalid("a portal capture maps label, question and value")
        authorized = 2 in (mapping.get("write_authorized") or [])
        questions = [
            ExtractedQuestion(
                r.ordinal,
                r.values[1],
                None,
                r.values[0],
                {"text": {"max_length": None}},
                {"choice": None, "text": r.values[2]} if r.values[2] else None,
                None,
                {"text": {"locator": r.source_ref["locator"]}} if authorized else {},
            )
            for r in parsed.records
        ]
        records = [ExtractedRecord(r.ordinal, "question", "extracted") for r in parsed.records]
        return ExtractionResult(records, questions, [], {"question": len(records)})

    def locate(self, parsed: ParsedSource, mapping: dict[str, Any], target: dict[str, Any]) -> TargetInfo:
        rec = next((r for r in parsed.records if r.source_ref["locator"] == target.get("locator")), None)
        if rec is None:
            return TargetInfo("unknown field", "", exists=False)
        return TargetInfo(f"field {rec.values[0]!r} on {parsed.profile['page']}", rec.values[2])

    def plan_export(
        self, parsed: ParsedSource, mapping: dict[str, Any], writes: list[FieldWrite], options: dict[str, Any]
    ) -> ExportPlan:
        known = {r.source_ref["locator"]: r for r in parsed.records}
        issues = [
            Issue("V5", "block", "Unknown field", w.question_id, w.slot)
            for w in writes
            if w.target.get("locator") not in known
        ]
        steps = [
            {"source_ref": known[w.target["locator"]].source_ref, "value": w.value}
            for w in writes
            if w.target.get("locator") in known
        ]
        return ExportPlan("portal", writes, len(steps), issues, {"steps": steps})

    def render(self, source: SourceInput, plan: ExportPlan) -> ExportArtifact:
        return ExportArtifact("application/json", fill_plan=tuple(plan.opaque["steps"]))

    def verify(self, source: SourceInput, artifact: ExportArtifact, plan: ExportPlan) -> VerificationReport:
        ok = artifact.fill_plan is not None and len(artifact.fill_plan) == plan.applied
        return VerificationReport(ok, {"fill_plan_complete": ok}, [])
