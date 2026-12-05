# 11 — Questionnaire Format Subsystem (Import, Template Mapping, Export)

Status: **Planning — decisions D12–D17 approved 2026-12-05**. This document takes precedence over format details elsewhere.

## 1. Priorities

1. **CSV first, with lossless round trips.** A customer's CSV template is imported, completed, and exported back in *its own structure*, so it can be returned or reimported into the platform it came from.
2. **Fidelity over breadth.** XLSX, DOCX and PDF adapters are added incrementally, prioritized by observed demand (metric F9) and failure frequency. They are not in the initial MVP and must not delay the CSV workflow.
3. **The internal questionnaire model is format-agnostic.** Retrieval, generation, review, SME collaboration, approval and analytics never see CSV, XLSX, DOCX or browser structures.
4. **Never generate a replacement format** when the original template can be preserved.

## 2. Layering

```
 external source                 format adapter (formats.*)                        core (format-agnostic)
 ───────────────                 ──────────────────────────                        ──────────────────────
 CSV bytes ──────────▶ detect dialect ─▶ tokenize with byte spans ─▶ classify records ─▶ Questionnaire / Question /
 (future) XLSX/DOCX                     ─▶ apply template mapping ──────────────────────▶ prefilled AnswerVersion
 (future) portal capture                          │                                         │
                                                  ▼                                         │ (all workflows)
                                   SourceRecord(source_ref: opaque JSON) ◀── question_id ───┘
                                                  │
 completed file ◀── splice approved values into original bytes ◀── export validation ◀── approved answers
 (future) FillPlan for a browser extension (user-applied, never auto-submitted)
```

**Adapter contract** (the core depends only on this):

```python
class FormatAdapter(Protocol):
    kind: str                                    # "csv", later "xlsx", "docx", "portal"
    def detect(self, source: SourceInput) -> Detection: ...            # confidence + dialect/profile
    def parse(self, source: SourceInput, profile: FormatProfile) -> ParsedSource: ...
        # ParsedSource = records[] with kind, raw field values, source_ref (opaque to core)
    def propose_mapping(self, parsed: ParsedSource) -> MappingProposal: ...   # roles + per-role confidence
    def extract(self, parsed: ParsedSource, mapping: TemplateMapping) -> ExtractionResult: ...
        # questions, prefilled responses, constraints, per-record status; no record dropped
    def plan_export(self, original: SourceInput, parsed: ParsedSource, mapping: TemplateMapping,
                    writes: list[FieldWrite]) -> ExportPlan: ...       # pure; nothing written yet
    def render(self, plan: ExportPlan) -> ExportArtifact: ...          # bytes (files) or FillPlan (portal)
    def verify(self, original: SourceInput, artifact: ExportArtifact, plan: ExportPlan) -> VerificationReport: ...
```

**Boundary enforcement:**
- `import-linter` contracts forbid any core module (`questionnaires`, `knowledge`, `response`, `sme`, `analytics`, `optimization`) from importing `formats.*`.
- Only the `questionnaires` export service calls adapters, and it does so through the protocol.
- A test-only `FakePortalAdapter`, with non-file `source_ref`s and a `FillPlan` output, runs the full workflow in CI. This proves that the core makes no file assumptions (the acceptance criterion "additional adapters without redesign").

## 3. CSV adapter

### 3.1 Dialect and encoding detection → `FormatProfile`

| Property | Supported | Detection | Uncertain → |
|---|---|---|---|
| Encoding | UTF-8 (with or without BOM), UTF-16 LE/BE **with BOM**, Windows-1252 (D15) | BOM; strict UTF-8 decode; Windows-1252 considered only if strict UTF-8 fails | Windows-1252 always needs operator confirmation with a preview of the non-ASCII characters. BOM-less UTF-16 (NUL-byte pattern) and anything else is **surfaced as unsupported or ambiguous**. Never converted lossily |
| Delimiter | `,` `;` `\t` `\|` | Consistency of field counts across the first N records, outside quotes | Operator picks, with a live preview |
| Quote character | `"` with doubled-quote escaping | Observed | Backslash escaping → **unsupported structure** (surfaced; not guessed) |
| Record terminators | CRLF, LF, CR, and mixed | Recorded **per record** | — (preserved byte for byte) |
| Trailing newline at end of file | present or absent | Recorded | — |
| Header row | Row index 0..K (some templates have title or instruction rows above the header) | Header scoring (§4.2) | Operator confirms |

Malformed input (an unterminated quote, NUL bytes, invalid bytes for the confirmed encoding) **fails the document with the exact byte or line location**. Nothing is partially imported.

### 3.2 Span-preserving tokenizer

Python's `csv` module doesn't expose byte positions, so the adapter has a small, purpose-built tokenizer. It works on **bytes** in the confirmed encoding: ASCII-compatible encodings are tokenized directly, and UTF-16 is tokenized in code units with an offset map. Its output is:

```
Record{ ordinal, byte_start, byte_end, terminator_bytes, fields: [Field{ index, byte_start, byte_end, quoted: bool, value: str }] }
```

Required properties, each tested with hypothesis property tests and differential tests against Python's `csv` module on the RFC 4180 subset:
- **Reconstruction identity:** concatenating every record's bytes and terminators reproduces the input exactly.
- **Value agreement:** decoded field values equal `csv.reader` output for the same dialect.
- **Ragged rows** (records with fewer or more fields than the header) are preserved and reported, never padded. Trailing empty fields are preserved exactly.
- **No type coercion:** every value stays a string. Leading zeros, numeric-looking or date-looking identifiers, and values like `1E5` are never converted.
- **Streaming:** records are tokenized incrementally with bounded memory. No limit on file size or record count beyond the configurable safety limits (A1/A2).

### 3.3 Record classification

Every physical record gets exactly one kind, and **every record is kept**:

| Kind | Rule (after mapping) |
|---|---|
| `preamble` | Above the header row |
| `header` | The confirmed header row |
| `question` | Has non-empty question text (or a question ID with text) in the mapped columns |
| `section` | Non-empty section column or a section-pattern row (single non-empty cell, often a numbered heading) with no question text |
| `blank` | Every field empty or whitespace |
| `instruction` | Non-question text in a template-designated instruction column, or long text in a single cell after the header with no response field |
| `unknown` | Anything else. **Surfaced** in the import review and preserved in export |

### 3.4 Stable source identity

**No assumption is made that question identifiers exist or are unique.**

- `source_record_key` = `(document_id, record ordinal)`. The physical position in the original file is the identity, and export writes go to `(record ordinal, field index)` for that key.
- The question ID column, if one is mapped, is stored as **vendor metadata** and is validated:
  - Duplicate IDs → a warning (imported normally; the mapping still uses the record key).
  - Missing IDs → allowed.
- **Duplicate question wording is irrelevant to the mapping.** Two identical questions are two records and two questions, each answered and exported at its own position. The workspace may offer "apply the same answer to identical questions" as an explicit bulk action.
- `record_fingerprint` = hash of the record's original bytes. It is used to align records when a later version of the same template is imported (§4.3), never as the primary key.

## 4. Template discovery and reusable mappings

### 4.1 Column roles

| Role | Meaning | Written on export? |
|---|---|---|
| `question_id` | Vendor question identifier | Never |
| `question_text` | Question wording (several columns may be concatenated for display, for example "Control" plus "Question") | Never |
| `section` | Section or category | Never |
| `response` | Primary answer field (may hold choice values) | **Yes, if write-authorized** |
| `explanation` | Comment, explanation or justification field | **Yes, if write-authorized** |
| `allowed_values` | Per-row allowed values provided by the template | Never |
| `required` | Per-row required flag provided by the template | Never |
| `guidance` | Instructions or help text shown to the operator | Never |
| `vendor_metadata` | Anything else that is shown or kept | Never |

Columns are identified by **index**, not by name. Duplicate header names are therefore allowed, shown with their column position ("C: Comments" and "F: Comments"), and kept in the fingerprint in order.
| `ignored` | Not displayed; preserved byte for byte | Never |

Only the `response` and `explanation` roles can be marked **write-authorized**, and only by explicit approval of the mapping. Every other field is read-only by construction: the export planner refuses writes to non-authorized field indexes.

### 4.2 Automatic detection

- **Header scoring:** header text matched against role keyword sets (`question`, `requirement`, `control`; `response`, `answer`, `vendor response`; `comment`, `explanation`, `justification`, `notes`; `id`, `ref`, `#`; `section`, `domain`, `category`; `options`, `allowed values`; `required`, `mandatory`).
- **Column profiles:** text length, share of empty cells, enumerated-looking values.
- Each proposed role gets a **confidence**. If any required role (question text; at least one response field) is below the confidence threshold, or two columns compete for one role, import pauses at **"Confirm structure"**.

The mapping interface:
- Shows the first 30 records with column role pickers, the header row selector, and record classification badges.
- Shows counts by record kind, which update live as roles change.
- Takes one confirmation action.

### 4.3 Fingerprints, versions and material changes

- `template_fingerprint` = hash of: the adapter kind, the delimiter, the header row's exact cell values in order (duplicates included), and the header row index.
- Mappings are stored as `template_mapping(template_id, version, roles, write_authorized_fields, constraint_config, combine_rule, status ∈ {draft, approved, superseded})`.

**On import:**

| Situation | Behavior |
|---|---|
| Fingerprint matches an **approved** mapping | Reuse it automatically. The import summary shows "Recognized template *X* (v3)" with record-kind counts, and the operator proceeds. No reconfiguration |
| Header differs in any way (a column added, removed, renamed or reordered; a different header row; a different delimiter) | **Material change → revalidation required** (D14). The most similar approved mapping is offered as a *suggestion*, aligned by header name and position, with a header diff. It applies only after confirmation, as a new mapping version. Never applied silently |
| No match | Automatic detection (§4.2) |

The rule is deliberately strict: *any* header difference triggers revalidation. A looser "compatible change" heuristic would need evidence that it is safe, and revalidation with prefilled roles costs one confirmation.

### 4.4 Response constraints (never invented)

Constraints come **only** from:
1. a template column mapped to `allowed_values` or `required` (per-row);
2. a header annotation that parses unambiguously, for example `Response (Yes/No/N/A)`, which the operator confirms in the mapping;
3. explicit operator configuration on the mapping (for example: "the Response column accepts Yes | No | N/A", or "max 2,000 characters").

Values observed in existing responses are shown as *hints* ("seen: Yes, No, Partially") but are **never treated as constraints** unless the operator confirms them under rule 3.

**Validated types:** free text (no constraint), choice from an allowed set (case and whitespace handling as configured; by default an exact match against the template's spelling), length limit (only if configured). On a choice field, the internal answer `choice` is written using the template's exact spelling from the allowed set.

### 4.5 Response and explanation fields

The internal answer is `{choice?, text}`. Mapping options:

| Template shape | Mapping |
|---|---|
| `response` + `explanation` | `choice` → response, `text` → explanation |
| `response` only, constrained to choices | `choice` → response. `text` is **not exported**; validation warns if approved text exists and would be dropped |
| `response` only, free text | Either `text` only, or an explicit **combine rule** (for example `{choice}. {text}`) configured on the mapping and previewed. There is no implicit combination |
| `explanation` only | `text` → explanation |

### 4.6 Existing (prefilled) responses

Responses already in the template are imported as `answer_version(origin = prefilled)`. They are shown to the operator as "Provided in template". They are **never treated as approved** through our workflow (D13), never treated as knowledge, and never count toward completeness.

- **Keeping a prefilled answer** is an explicit approval action ("Approve existing response"). It creates an approved version with identical text, and it is counted and evented like any other approval.
- If a question is not answered and approved in the app, its original bytes are exported untouched.

## 5. Export

### 5.1 Three download kinds (D13)

| Kind | Content | Preconditions |
|---|---|---|
| **Original template** | The immutable uploaded bytes, unchanged | Authorized user only |
| **Working export** | Approved answers written. Unresolved questions are left exactly as in the original | Every check in §5.4 except completeness (V2). Marked **incomplete** in the application and in the download filename (for example `original-name.WORKING-INCOMPLETE.csv`). The file content and template structure are not changed to say so |
| **Completed export** | The approved answer for every mapped question | Every check passes, or each issue is resolved explicitly |

- **Unapproved generated responses are never written to any export**, and neither are drafts or prefilled answers that weren't approved in the app (INV-15).
- Exporting is a file download; nothing is submitted anywhere.

### 5.2 Byte splicing

The original upload is **immutable** (D16): its blob is content-addressed, written once, and never modified. Every export is computed from the original bytes plus the *current* approved answers, **never from a previous export**. So exports can't drift or accumulate errors.

The export is built from the **original bytes**:
1. For each authorized write `(record ordinal, field index, new value)`, encode the new value as a field token (§5.3).
2. Copy the original bytes and replace **only** each written field's original byte span `[byte_start, byte_end)`, including its quotes, with the new token.
3. Every other byte is copied verbatim: BOM, untouched fields, record terminators (per record), blank rows, section rows, preamble, quoting style and the trailing newline.
4. **No-op writes are skipped.** If an approved value decodes identically to the original field (for example "Approve existing response"), the field is not rewritten, so its bytes stay identical.
5. Replacements of different byte lengths are applied in descending offset order from the original, so spans never shift each other.

**Consequences:**
- **An unchanged export is byte-identical** (no writes means a pure copy). The test asserts SHA-256 equality through the full export code path, not a shortcut.
- A modified export differs from the original **only** inside the written spans.
- **Ragged rows:** if a write targets a field index beyond a record's field count, appending delimiters would change structure. That is reported as a **structural extension** needing explicit per-export confirmation; otherwise the write is blocked.

### 5.3 Field encoding (meaning-preserving, never truncating)

- Encode with the file's confirmed encoding in strict mode. Characters that can't be represented (for example `≥` in a Windows-1252 file) produce a **validation error** listing them. The operator edits the answer. **There is no silent replacement or transliteration.**
- **Quoting:** quote if the original token was quoted, or if the value contains the delimiter, the quote character, CR or LF, or leading or trailing whitespace. Embedded quotes are doubled.
- **Embedded line breaks:** internal text uses `\n`. On export it is encoded using the convention already observed in that file's multiline fields, falling back to the file's dominant record terminator. This choice appears in the export report.
- **No truncation, no wording changes.** A value longer than a *known* limit blocks export until edited.

### 5.4 Export validation

The export planner runs these checks before anything is written. The verifier re-tokenizes the output and runs the post-render checks. Results are stored as an internal `validation_report`, which is **never part of the file**.

| # | Check | When | Failure handling |
|---|---|---|---|
| V1 | **Approval:** every written value is the `text`/`choice` of an approved answer version that is current for its question | Plan | Block |
| V2 | **Completeness:** every mapped question has an approved answer (completed export only); questions marked required by the template are flagged first | Plan | Block the completed export (a working export is still available) |
| V3 | **Response type:** choices are in the allowed set; known length limits respected | Plan | Block until edited |
| V4 | **Template compatibility and immutability:** the questionnaire's source document fingerprint and mapping version still match; the original blob exists and its SHA-256 matches the recorded hash; the export is computed from the original, never from an earlier export | Plan | Block |
| V5 | **Write authorization:** every write targets a write-authorized role field of a `question` record | Plan | Block (indicates a bug; logged as a security event) |
| V6 | **Encoding representability** (§5.3) | Plan | Block until edited |
| V7 | **Formula-like content** in values the app writes, classified contextually (§5.5) | Plan | `executable_risk`: block until resolved; `leading_symbol_text`: informational |
| V8 | **Internal metadata scan:** written values contain no internal reference patterns (`KN-`, `HIST-`, `SR-`, `Q-` display-ID patterns, citation markers) or configured internal markers. Export adds no columns, rows, comments or notes. The default filename carries no internal IDs | Plan | Block; resolved by editing, or by an explicit per-value override recorded with a reason |
| V9 | **Structural preservation:** the output tokenizes into the same records, field counts and terminators as the original (except confirmed structural extensions) | Verify | Block (bug) |
| V10 | **Unmodified-field preservation:** every byte outside written spans is identical to the original | Verify | Block (bug) |
| V11 | **Written-value integrity:** each written field decodes to exactly the approved value (after the documented newline encoding) | Verify | Block (bug) |
| V12 | **Malformed content:** no NUL or control characters other than TAB, CR and LF in written values | Plan | Block until edited |

### 5.5 Formula-injection policy (D12)

A cell beginning with `=`, `+`, `-`, `@`, TAB or CR may be executed as a formula when the CSV is opened in spreadsheet software. Silently prefixing `'` would **change the approved answer** and could break reimport into the originating platform. Bullet lists starting with `- ` are also legitimate answers.

**Contextual detection** of app-written values, so legitimate formatting doesn't produce excessive false positives:

| Class | Rule (applied to the value's first line, after the trigger character) | Handling |
|---|---|---|
| `executable_risk` | Starts with `=` or `@`; or with `+` or `-` followed by a function-call pattern (`NAME(`), a cell reference or range (`A1`, `A1:B2`), a DDE or external-link pattern (`cmd\|`, `!`), or an arithmetic expression; or starts with TAB or CR followed by any of these | **Must be resolved:** edit the answer, *or* apply a neutralization the template mapping explicitly declares, *or* an **authorized acknowledgment** (R1: approver or admin, with a reason). Blocks working and completed exports until resolved |
| `leading_symbol_text` | Starts with `-`, `+` or `•` followed by a space and prose, for example a hyphenated bullet list `- Encryption at rest` | Shown as **informational** ("may display oddly if opened in a spreadsheet application"). Doesn't block. One acknowledgment can cover all such values in an export |
| `safe` | Anything else | — |

- Acknowledgments and any authorized neutralization are recorded on the export (`acknowledgments`: value location, class, decision, person, reason). **Nothing is altered silently.**
- **Customer-provided fields are never modified**, even when formula-like. Fields in `executable_risk` are listed in the export report and the export dialog as a safety notice for the operator, because changing them would violate fidelity.

### 5.6 Internal information never leaves in exports

Exports contain **only** approved customer-facing values in write-authorized fields. Never: knowledge or history references, citations, AI reasoning, interpretations, confidence or validator outputs, SME messages, approval metadata, internal notes.

This is enforced structurally:
- answer text is stored without citation markers (citations are a separate table);
- the export planner reads only `answer_versions.choice/text`;
- V8 scans the written values.

Any future "export with internal annotations" capability would be a separate, explicitly authorized workflow that produces a separate internal document. It is not in the MVP.

## 6. Compatibility levels (no unearned claims)

| Level | Meaning | How it is established |
|---|---|---|
| `structural` (default for every template) | Round trip preserves the original structure and bytes as specified, and the V9–V11 checks pass | Automatic, on every export |
| `platform_verified` | A specific third-party platform accepted a reimport of an export from this template version | A **representative fixture** (a real or authorized template from that platform) plus a recorded, **authorized reimport test** (who, when, outcome, export ID) |

- The UI says "Structure preserved" by default. It says "Verified reimport into ⟨platform label⟩ on ⟨date⟩" only for `platform_verified` profiles.
- No vendor-specific compatibility is claimed or shipped in the MVP. The synthetic evaluation uses **fictional** platform-style templates.
- **Reimport outcomes** are an optional one-click signal on an export record: "Reimported: accepted / rejected / partially — note". It is never required, and it feeds metric F8.

## 7. Historical ingestion with the same adapters

- **Shared:** dialect detection, the tokenizer, template detection, mappings (including fingerprint reuse), record classification and surfacing.
- **Distinct workflow:**
  - `import_batches.kind = historical` creates questionnaires with `origin = historical`.
  - Answers become historical answers (HIST-n) that feed normalization.
  - No export is available for historical questionnaires.
  - Events carry `origin = historical_import`, and no live operational metric counts them (07 §1).
- **Bulk:** CSV files and ZIP archives containing CSV, with ZIP safety limits as in 05 T5.
  - Files of other formats inside a ZIP or uploaded directly (XLSX, DOCX, PDF and others) are **recorded as `unsupported_format`**, stored with their hash and counted in F9. They are not silently skipped.
- **Surfaced per batch:** duplicate files (SHA-256), ambiguous mappings awaiting confirmation, unsupported structures, extraction failures with locations, and reconciled record counts by kind and status.
- **Historical template families:** the first file of a new structure is confirmed once. Later files with the same fingerprint reuse the approved mapping, so a batch of 80 files from 6 template families needs about 6 confirmations.

## 8. Future adapters

- **XLSX, DOCX, PDF:** added by demand using metric F9 (unsupported-format counts by origin) and F5 (failures). XLSX write-back would preserve the workbook by editing only the target cells in the package XML. The same V-checks apply, and byte identity is replaced by "all parts other than the edited cells are unchanged". This would be specified when the adapter is scheduled.
- **Browser extension (not in the MVP):** the adapter contract already supports it:
  - `parse` input is a **user-initiated capture** from an origin the operator has explicitly authorized. It contains visible question text and response-field descriptors only.
  - `source_ref` = `{origin, page key, field locator, label hash}`.
  - `render` returns a **FillPlan** (`[{source_ref, value}]`). The extension populates fields only when the user acts.
  - The extension **never submits**, never bypasses access restrictions, and never collects other browsing data.
  - The application remains authoritative for knowledge, responses, approvals and metrics.

## 9. Format instrumentation

Events (see 06 §3, "Formats"):
- `format.detected` (adapter, profile, confidence)
- `template.recognized` (template ID, mapping version) or `template.unrecognized`
- `template.revalidation_required` (header diff summary)
- `mapping.confirmed` (new version, automatic vs corrected roles count)
- `import.record_classified` counts in `document.parsed`
- `document.failed` (reason code, location)
- `document.unsupported_format` (detected type)
- `export.validated` (checks run, failures by check)
- `export.generated` (kind, writes count, structural extensions, duration in ms, byte identity for unchanged exports)
- `export.reimport_outcome_recorded` (optional)

Durations are system processing times measured by the server, not human time. Metrics F1–F9 are defined in `07-metric-definitions.md` §2.

## 10. Test corpus and acceptance

**Independently tested properties (each with its own test module):**
1. Byte-identical unchanged round trips (zero writes, and "approve existing response" no-op writes).
2. Preservation of all non-editable fields (every byte outside written spans).
3. Multiple replacements of different byte lengths in one export (shorter, longer, empty to non-empty, non-empty to empty).
4. BOMs and multibyte characters (UTF-8 multibyte, UTF-16 surrogate pairs, Windows-1252 high-range characters).
5. UTF-8, UTF-16 (LE and BE, with BOM) and Windows-1252, including strict rejection of unrepresentable characters.
6. Escaped quotes and embedded delimiters.
7. Multiline responses (embedded LF and CRLF; newline convention selection).
8. Mixed line endings within one file.
9. Duplicate and missing question identifiers.
10. Duplicate header names.
11. Blank rows and trailing empty fields.
12. Malformed or ambiguous structures (unterminated quotes, NUL bytes, backslash escapes, ambiguous delimiters, BOM-less UTF-16), each surfaced and never partially imported.
13. Leading zeros and numeric-looking identifiers, never coerced.
14. Post-export **independent verification** that only authorized fields changed (V9–V11), run on every export, including by a separate verifier that re-tokenizes with a different code path (Python's `csv` module for the field values).

**Fixture corpus** (`tests/fixtures/csv/`):
- Each supported encoding and BOM combination.
- Each delimiter.
- CRLF, LF, CR and mixed terminators. With and without a trailing newline.
- Multiline quoted fields, embedded quotes, Unicode (including emoji and right-to-left text).
- Preamble rows. Section and blank rows. Ragged rows.
- Duplicate and missing question IDs. Duplicate wording.
- Separate response and explanation columns. A response column only. Per-row allowed values. Header annotations.
- Formula-like customer metadata. Prefilled responses.
- Malformed files: an unterminated quote, NUL bytes, backslash escaping, invalid UTF-8.
- At least five **fictional platform-style templates** with distinct structures.

**Property tests:**
- Tokenizer reconstruction identity.
- Differential agreement with `csv.reader`.
- Export with zero writes → identical bytes.
- Export with random authorized writes → V9–V11 hold and every unwritten byte is identical.

**Acceptance criteria** (from the requirements) → evidence:

| Criterion | Evidence |
|---|---|
| CSV import → complete → export end to end | Playwright end-to-end test on each fictional template (manual answers; AI-assisted where configured) |
| Original templates retained | Blob plus SHA-256 test; retention policy respected |
| Unmodified round trip is byte-identical | Property test plus fixture-corpus SHA-256 assertions |
| Modified exports change only designated fields | V10 property test plus golden diffs |
| Mappings correct despite duplicate wording or IDs | Fixtures with duplicate IDs and duplicate questions; answers land at the correct ordinals |
| Repeated templates reuse approved mappings | Second import of the same fingerprint needs zero confirmations; a header change forces revalidation |
| Ambiguous and unsupported content surfaced | Import review shows every `unknown` record, unsupported structure and unsupported file; counts reconcile |
| Historical bulk import | SynthCo batch (CSV + ZIP + unsupported files) with reconciled counts |
| Export validation blocks unauthorized or incomplete content | V1, V2, V5 and V7 tests, including attempts to export draft answers |
| No internal metadata in exports | INV-13 (05 §6) over every fixture and evaluation export |
| Format metrics reconcile | F1–F9 fixtures (07 §7) |
| New adapters without core redesign | `FakePortalAdapter` end-to-end test plus `import-linter` boundary contracts |
