# 10 — Exclusions, Assumptions and Unresolved Decisions

Status: **Planning**.

## 1. Explicit exclusions and non-goals

From specification §23, plus the deferrals in this review:

- Continuous compliance monitoring, automated SOC 2 control testing, technical evidence collection, domain-specific control evaluators.
- Integrations with HRIS, AWS, GitHub, Wiz or other evidence sources.
- A comprehensive security ontology. Knowledge stays as statements plus optional metadata.
- Autonomous changes to approved knowledge, by models or by rules.
- Employee activity surveillance; manual time tracking; active-time measurement (deferred, 00 S6).
- Fabricated productivity, time-saved or cost-saved estimates.
- Automated submission to customers or portals.
- Model fine-tuning.
- Microservices, a message broker, a separate vector database, object storage servers.
- Multiple workspaces per deployment (00 S3).
- Agentic, tool-using research (00 S5).
- Ingesting Slack history; any Slack reading outside request threads the app created.
- Real-time collaborative editing.
- XLSX, DOCX and PDF questionnaire adapters in the initial MVP (demand-driven later).
- A browser extension for portal questionnaires (the adapter contract supports it; 11 §8). Never: automatic external submission, access-restriction bypass, unrelated browser data collection.
- Claims of vendor-specific platform compatibility without representative fixtures and an authorized reimport test.
- Generating replacement questionnaire formats when the original template can be preserved.
- Exporting internal annotations (citations, reasoning, SME text) inside customer-facing files.

## 2. Assumptions

| # | Assumption | If wrong |
|---|---|---|
| A1 | One organization per deployment; 2–6 operators; up to about 50 SMEs | Revisit S3 and the role model |
| A2 | Historical volume is at most 100 files and at most 50,000 answers at onboarding; live volume is a few questionnaires per week | Revisit search infrastructure (the trigger is in 02 §3) |
| A3 | CSV templates (often exported from assessment platforms) cover the primary workflow; portals are handled by copy and paste in the MVP | F9 shows demand → add XLSX, DOCX or PDF adapters, or the browser-extension adapter |
| A4 | Single-host Docker deployment is acceptable for the MVP | Add the S3 blob store and stateless API replicas |
| A5 | The deploying organization will approve at most one hosted AI provider, or none | The adapter design already supports several |
| A6 | Compliance engineers may hold both approval kinds by default (C7) | Set the policy to require distinct approvers |
| A7 | Slack is the only chat tool needing an adapter | Add another channel implementation; the SME core is channel-agnostic |
| A8 | English-language questionnaires | The normalization lexicons are language-specific; add locales |
| A9 | A 365-day default freshness window for on-demand knowledge is reasonable | It is configurable per workspace |
| A10 | Customer names in historical files are acceptable to store, subject to the configured retention | Add redaction at import |

## 3. Unresolved decisions (need the product owner's input)

| ID | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | Workspace isolation model | (a) one workspace per deployment; (b) multi-tenant rows | **(a)** |
| D2 | Active-time measurement | (a) excluded from the MVP; (b) build plus validation in M7 | **(a)** |
| D3 | Authentication for the MVP | (a) local accounts, OIDC in M9; (b) OIDC from M1; (c) local plus TOTP | **(a)**, with OIDC required before production use |
| D4 | First hosted AI provider adapter | Organization's choice | Anthropic Messages API as the first adapter (structured outputs, explicit refusal handling); others through the same interface |
| D5 | Embedding source (only if evaluation justifies semantic retrieval) | (a) local ONNX model (data stays in the deployment, larger image); (b) hosted embedding API (another data destination) | **(a)** if retained, decided after the M5 evaluation |
| D6 | Recurrence threshold for proposals | ≥2, ≥3 or ≥4 occurrences across ≥2 questionnaires | **≥3 / ≥2**, tuned on SynthCo during M3 |
| D7 | Default approval policy | Same person may grant both approval kinds, or distinct approvers | Same person allowed; both recorded |
| D8 | NDA disclosure tier | Keep `nda` as a distinct class, or fold it into `internal` | Keep it; pen test and audit report summaries commonly need it |
| D9 | Job queue library | `procrastinate` or an in-house `SKIP LOCKED` queue | Spike in M1; pick the smaller dependency surface that supports retries and periodic jobs |
| D10 | Insights area structure | One area with tabs, or three top-level areas | Tabs first (00 S13) |
| D12 | Formula-like values in app-written export fields | (a) block until edited or acknowledged, with mapping-declared neutralization optional; (b) always neutralize | **(a)** (11 §5.5) |
| D13 | Allow partial (approved-only) exports | Yes or no | **Yes**, clearly labeled |
| D14 | Template material-change rule | (a) any header difference → revalidate; (b) heuristic compatible changes | **(a)** |
| D15 | Supported CSV encodings | UTF-8 (± BOM), UTF-16 with BOM, Windows-1252, others | These three; others surfaced as unsupported |
| D11 | Retention defaults | Per class | Original documents 24 months; SME messages 24 months; debug AI logs 7 days (off by default); events indefinite (they carry no content) |

## 4. Open risks

| Risk | Mitigation |
|---|---|
| Structure detection fails on unusual layouts, so mapping work is heavy | Mapping templates reused by fingerprint; mapping correction is fast and keyboard driven; measure `mapping.applied` reuse |
| Lexical assertion features miss phrasings, causing false merges | Hard regression ladders; merges are proposals only, and reviewers see member variants |
| Validators produce too many false flags, causing alert fatigue | Measure the false-flag rate in evaluation (decision rule ≤10%); flags are informative except the hard failures |
| SMEs ignore Slack requests | Native inbox; grouping reduces volume; S4 and S8 make friction visible |
| Synthetic evaluation flatters the design because the generator and the system share assumptions | Generator distortions are written independently of the normalizer lexicons; labels are human-reviewed; limitations stated |
