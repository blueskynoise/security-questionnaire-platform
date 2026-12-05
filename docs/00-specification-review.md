# 00 — Specification Review

Status: **Planning**. Nothing in this document is implemented yet.

This review tests the MVP specification against its own principles, especially principle 12 ("introduce complexity only when observed requirements or evaluation results justify it") and the final instruction that the application should show the same restraint it expects from its answers.

The objective holds up and the architectural constraints are sound. The specification is also very broad: it lists 11 primary application areas, about 40 metrics, a six-stage knowledge lifecycle, eight question dispositions, browser active-time instrumentation, a bidirectional Slack adapter and a five-tier evaluation ladder. Building all of that at the same depth would produce exactly the maintenance burden the product exists to reduce.

Each finding below states what the specification says, why it is a problem, what to do instead, and where the decision is recorded.

---

## 1. Summary of recommendations

| # | Recommendation | Effect |
|---|---|---|
| S1 | Collapse the six-stage lifecycle into one `status` field plus one `maintenance` field, and compute "stale" instead of storing it | Removes four stored states and the transition rules between them |
| S2 | Case-specific approved responses stay as answers. They never become knowledge items | A one-off question creates no maintenance obligation, by construction |
| S3 | Isolate the workspace at the deployment and database level, not with per-row tenant filtering | Stronger isolation and no `workspace_id` in every query. Synthetic data cannot mix with production data |
| S4 | Normalize history on demand: propose knowledge only for recurring clusters. Singletons stay searchable history | The review queue is sized to what reviewers can actually get through |
| S5 | Replace open-ended "internal research" with bounded, deterministic retrieval plus at most one reformulation | No autonomous agent loop and no tool use by the model |
| S6 | Don't build browser active-time instrumentation in the MVP | Removes a privacy-sensitive subsystem whose validation cost is high and whose consumers (the optimization recommendations) must work without it anyway |
| S7 | Ship about 22 core operational metrics, plus 9 format metrics (added with doc 11). Response-quality metrics are evaluation-only, plus optional reviewer signals | Avoids mandatory classification work and metrics that are impossible to observe |
| S8 | Optimization recommendations are deterministic rules over events, with no model involved | Traceable, testable, reproducible, and not affected by the AI provider |
| S9 | Post-questionnaire analysis is a deterministic report built from events. A model narrative is optional and deferred | Same benefits as S8 |
| S10 | Events are the canonical history and state tables are the canonical current state. No full event sourcing | Metrics stay reproducible without the cost of rebuilding projections |
| S11 | Durable jobs run on a PostgreSQL-backed queue. No Redis or broker | One fewer infrastructure component |
| S12 | Store objects on a local volume behind a storage interface. No MinIO or S3 in the MVP | One fewer infrastructure component |
| S13 | Initially present Corpus Health, Analytics and Optimization as one **Insights** area with three tabs | Smaller navigation and design surface. Each can be split out if usage warrants it |
| S14 | Export knowledge as YAML in the MVP. Defer YAML import | Avoids provenance validation for externally authored corpora until someone needs it |
| S15 | **CSV-only format support in the MVP**, with lossless round trips (added by the format requirements; see 11). XLSX, DOCX and PDF adapters come later, prioritized by observed demand | The largest single reduction in ingestion scope; fidelity work goes into one format |

---

## 2. Simplifications in detail

### S1 — Knowledge lifecycle

**Spec (§8):** discovered/draft → case-specific approved → reusable with eligibility checks → canonical maintained → stale/suspended → archived.

**Concern:** These are not six points on one axis. They mix three independent questions:
- Has it been approved? (status)
- Who keeps it current? (maintenance strategy)
- Is it still current? (freshness, which depends on time and events)

Storing "stale" as a status makes the system responsible for transitioning it on a schedule, and that drifts. "Case-specific approved response" is not knowledge at all (see S2).

**Recommendation:**
- `status ∈ {draft, approved, suspended, archived, rejected}`
- `maintenance ∈ {on_demand, maintained}`. This is only meaningful once an item is approved, and the default is `on_demand`.
- Freshness is **derived** when it is read: it comes from `last_verified_at`, the freshness window and any open `reverification` flags. Nothing runs on a schedule to mark items stale.

The spec's six stages map onto this model as follows:

| Spec stage | Representation |
|---|---|
| Discovered / draft | `knowledge_item.status = draft` (often created from a normalization proposal) |
| Case-specific approved response | An approved `answer_version`. No knowledge item |
| Reusable, subject to eligibility and freshness checks | `approved` + `on_demand` |
| Canonical, proactively maintained | `approved` + `maintained` (has an owner and a review cadence) |
| Stale | Derived: approved, and either outside the freshness window or with an open reverification flag |
| Suspended | `status = suspended` (an explicit human decision) |
| Archived historical information | Historical answers (always), or `status = archived` for retired knowledge |

### S2 — One-off answers never enter the corpus by default

Per §17, the persistence decision for a novel manual answer defaults to **archive only**. In this model, "archive only" means "do nothing": the approved answer is already preserved on the questionnaire with full version history, and it is searchable as history. Only *reuse on demand*, *promote* and *update existing* create or modify knowledge, and each of those produces a draft that needs approval. This satisfies MVP criterion "manual responses do not automatically expand the maintained corpus" structurally, not through a policy check.

### S3 — Workspace isolation

**Spec (§18, §3):** "workspace and data isolation" and a "separate, isolated synthetic demonstration environment."

**Concern:** Multi-tenant row filtering puts a `workspace_id` predicate on every query. One missed predicate is a data leak. The product is deployed into *an* organization, and nothing in the specification calls for several organizations in one deployment.

**Recommendation:** One deployment serves one workspace. Isolation is enforced by giving each workspace its own database and object storage volume. The synthetic demo is a second deployment of the same image against a separate database:
- Its workspace row carries an immutable `environment = 'demo'` flag.
- The UI shows a persistent banner reading "SYNTHETIC DEMONSTRATION DATA".
- Demo seeding commands refuse to run unless both the configuration and the database flag say `demo`.
- Production refuses to start against a database flagged `demo`, and the demo refuses to start against one flagged `production`.

**Revisit if:** a real requirement for multiple workspaces per deployment appears, for example hosting for several business units with hard separation.

### S4 — Normalize on demand, not exhaustively

**Context:** 50–100 historical questionnaires × roughly 100–300 questions gives about 5,000–30,000 Q/A pairs. Even after deduplication, proposing a knowledge item for every distinct statement would produce thousands of review tasks. Most would describe obscure one-off questions, contradicting §12 and §17.

**Recommendation:**
- Ingest everything as **historical answers**. These are immediately searchable and labeled *"previously communicated — not verified"*.
- Cluster the historical answers.
- Propose draft knowledge **only for clusters that recur**. The default threshold is at least 3 occurrences across at least 2 distinct questionnaires, and it is configurable.
- Rank the review queue by recurrence and recency.
- Singletons stay as history. When live demand reaches a historical singleton, the system recommends promoting it (rule `promote_on_demand`, see Metrics and Optimization).

This makes the most valuable day-one capability — searching what was previously communicated — independent of both normalization and the AI provider.

### S5 — Bounded research, not agentic research

**Spec (§10):** distinguishes "questions requiring limited internal research" and asks for investigation budgets.

**Concern:** §23 excludes integrations with GitHub, AWS, HRIS and similar systems. That leaves only three internal sources: approved knowledge, historical answers and SME input. "Research" over those sources is retrieval. An autonomous tool-using agent would add cost, nondeterminism and an attack surface for prompt injection without adding information.

**Recommendation:** Research is a fixed pipeline:
1. Retrieval over eligible knowledge.
2. At most **one** query reformulation (when an AI provider is configured).
3. Deterministic retrieval of historical answers, shown **to the operator only**.

The model never chooses tools and never changes state. The investigation budget is the number of model calls per question plus a token ceiling per questionnaire, and both are enforced in code. See `02-architecture.md` §6.

### S6 — Active-time instrumentation is deferred

**Spec (§14):** "If useful, investigate privacy-preserving browser activity instrumentation…" Any such metric must be validated against controlled sessions, deduplicated across tabs and documented as an approximation.

**Assessment:**
- **Cost:** A heartbeat client, a server that leases attribution across tabs, crash and idle handling, a validation protocol with controlled working sessions, and acceptance thresholds. This is a substantial subsystem.
- **Value:** §14 itself requires the optimization recommendations to stay useful without it, and the MVP's decisions (what to maintain, where automation helps) can be made from counts, recurrence and elapsed latencies.
- **Risk:** For a small team, application-side activity measurement is easily perceived as surveillance, whatever the implementation does.

**Recommendation:** Don't build it in the MVP. Active labor is **not reported** anywhere. Elapsed-time metrics are always labeled "elapsed" (see `07-metric-definitions.md`). A validation protocol for a possible post-MVP experiment is sketched in `06-instrumentation.md` §6, so the decision can be revisited with evidence instead of assumption.

### S7 — Metric set

**Concern:** §15 lists about 40 metrics. Several cannot be observed in production without asking humans to classify outcomes, which contradicts §13 ("do not require users to manually classify every interaction"). Examples: overstatement, unnecessary commitments, excessive disclosure, incorrect applicability, escalation accuracy.

**Recommendation:** There are three classes of metric:

1. **Core operational metrics.** About 22, plus 9 format metrics, fully defined, computed from events and reconciled to records.
2. **Optional-signal metrics.** These are computed only from reviewer feedback that is volunteered: one click, never required. They are always shown with their coverage (for example, "reasons given for 14 of 52 rejections").
3. **Evaluation-only metrics.** Response quality is measured against synthetic ground truth, where correctness is known.

See `07-metric-definitions.md`.

### S8 / S9 — Deterministic recommendations and analysis

Recommendations are produced by versioned rules over events and state, for example:

> "Knowledge item KN-0042 was cited in 9 live answers in 90 days and has had no verification in 400 days → recommend refresh."

Every recommendation stores the rule identifier, the rule version and the evidence (record and event IDs). A model is not needed to decide *what* to recommend, and using one would make recommendations non-reproducible. Post-questionnaire analysis works the same way. An optional model-written summary is deferred until users ask for one.

### S10 — Events vs state

Full event sourcing (rebuilding all state from events) is not justified here. Instead:
- Every state change writes its event **in the same database transaction**.
- State tables answer "what is true now".
- Events answer "what happened and when", and they feed metrics, audit and analysis.

This gives reproducible aggregation without projection-rebuild machinery, and it needs no outbox because producer and consumer share one database.

### S11 / S12 — Infrastructure

The MVP runs three containers: `api` (which also serves the built SPA), `worker` and `postgres`.
- Jobs use PostgreSQL `SKIP LOCKED` through a small library or a minimal in-house queue.
- Files live on a mounted volume behind a `BlobStore` interface. An S3-compatible adapter is a later, additive change.
- Redis, a message broker, MinIO and a separate vector database are excluded until there is a demonstrated need.

---

## 3. Requirement conflicts and resolutions

| # | Conflict | Resolution |
|---|---|---|
| C1 | §3 requires manual operation without an AI provider. §6 requires semantic deduplication and extraction of reusable statements, which need models | Normalization has a **degraded deterministic mode**: exact and near-duplicate clustering by normalized hashes and trigram similarity, plus lexical flags. The proposed statement is the most recent representative of the cluster, and the reviewer edits it. Model-based extraction and semantic clustering activate only once a provider is configured. Both modes have tests |
| C2 | §13 says don't require classification. §15 asks for response-quality and "incorrect applicability" metrics | Evaluation-only, plus optional signals (S7). Unknown classifications are allowed and are never imputed |
| C3 | §14 asks to investigate active-time instrumentation. Principles 10 and 12 require restraint | Deferred (S6) |
| C4 | §4 says dashboards must use actual data. Production starts empty (§3) | Every visualization has an empty state that explains why there is no data and what will produce it. A null value is never shown as 0. Synthetic metrics exist only in the demo deployment (S3) |
| C5 | §17 recommends "promote recurring historical knowledge". §5 says historical responses must not automatically become approved | Promotion only ever creates a *draft* proposal that needs approval. No code path moves historical content into `approved` |
| C6 | §9 asks for compositional answers. §9 also says don't invent relationships between statements | The composer may only join cited statements with neutral connectives. The validator requires every output sentence to map to at least one cited statement, and it flags causal or quantitative connectives ("therefore", "as a result", "all", "every") that the sources don't contain |
| C7 | §11 requires separate technical accuracy and external disclosure approvals. Small teams can't afford two-person review on every item | Two approval *kinds* are recorded. Workspace policy decides whether the same person may grant both. The default allows it for compliance engineers and records both approvals explicitly. Unknown disclosure always blocks external use (§7) |
| C8 | §20 asks to evaluate baseline 5 (full SME collaboration and knowledge optimization) | Measuring this needs longitudinal simulation. The MVP uses a **two-round** simulation with scripted SMEs driven by the fact base. It measures whether round-2 SME requests and manual resolutions fall after round-1 recommendations are applied. The limitations are documented |
| C9 | §15 lists "customer follow-ups where observable" | Only observable if follow-up questions are entered into the app. Supported through an optional `is_follow_up` flag on added questions. Otherwise the metric is reported as *unavailable*, not 0 |

---

## 4. Measurements that are unreliable or unobservable

| Measurement | Problem | Treatment |
|---|---|---|
| Active labor (anyone's) | Not observable without instrumentation that is deferred (S6) | **Omitted** |
| Time saved | Would need an assumed manual effort per question | **Omitted** (§14 forbids it) |
| SME effort from Slack timestamps | Elapsed time is not labor | **Omitted**. Latency is reported as elapsed time only |
| Questionnaire turnaround | Starts when the questionnaire is entered into the app, which may be later than receipt. Ends when someone marks it complete | Reported as elapsed time from `received_at` if one was given (a fact, not time tracking), otherwise from `created_at`. The start basis is labeled |
| SME latency | Responses given outside the app (hallway conversations, Slack DMs outside the adapter) are invisible | Reported only for requests answered through the app or the adapter. The share answered out of band is shown when it is marked |
| First-pass unedited acceptance | Can be inflated by bulk approval without reading | Always shown next to the post-approval reopen and revision rate. Bulk approvals are counted separately |
| Retrieval success | There is no ground truth in production | Two proxies are used: *support rate* (the final answer cites a retrieved item) and *miss rate* (the final answer cites an item that was eligible but not retrieved). Both are deterministic |
| Knowledge sufficiency | It is the system's own judgment | Compared with the human outcome (approved as drafted, revised, or replaced) |
| Response quality (overstatement and similar) | Needs a human label | Evaluation-only, plus optional signals |
| Escalation accuracy | Needs to know the counterfactual | Evaluation-only |

---

## 5. Deferred functionality

These are deferred, not rejected. Each has a trigger for reconsidering it.

| Item | Trigger to reconsider |
|---|---|
| Browser active-time measurement | Users ask a question that elapsed time and counts can't answer, *and* the validation protocol in 06 §6 passes |
| A model narrative for post-questionnaire analysis | Users report that the deterministic report is hard to read |
| Model-based "internal research" summaries over historical answers | Operators repeatedly read many historical variants by hand (observable as many historical matches viewed per question) |
| Embedding-based (semantic) retrieval | Evaluation shows lexical hybrid retrieval misses meaningful matches (see 08 §5) |
| Reference document ingestion (policies, SOC 2 report sections) | Repeated manual answers cite documents that aren't in the corpus |
| YAML corpus import | A need to migrate or seed a corpus from outside |
| OIDC/SAML SSO | Before any production deployment beyond a pilot. **Strongly recommended** |
| XLSX, DOCX and PDF adapters (import, and where feasible write-back) | Format demand metric F9 and failure metric F5 show sustained need |
| Browser-extension portal adapter | Portal questionnaires dominate intake *and* copy-answer proves too slow. The contract is already defined (11 §8) |
| An S3-compatible blob store | Deployment outside a single host |
| Multiple workspaces per deployment | See S3 |
| Splitting the Insights tabs into separate areas | Usage data shows the tabs are used independently and often |

---

## 6. Gaps in the specification

| # | Gap | Proposed handling |
|---|---|---|
| G1 | **Live questionnaire intake and export were not specified** in the original spec. | **Resolved by the format requirements:** CSV import, template mapping and export into the original structure by byte splicing (`11-questionnaire-format-subsystem.md`). Portal questionnaires: copy-answer controls in the MVP; a browser-extension adapter is designed for but not built |
| G2 | **Reference documents** (policies, standards) are a common source of truth in real organizations, and the spec doesn't mention them | Deferred (see §5). Knowledge items can carry free-text "basis" notes in the meantime |
| G3 | **SMEs may have no application account.** | A `people` directory, where login is optional. Slack identity is mapped to a person. SMEs who log in natively get a minimal role scoped to their own requests |
| G4 | **Concurrent editing** of one questionnaire by several engineers | Optimistic concurrency: each answer version records its parent version, and a stale write is rejected with a merge prompt. A per-question assignee is shown. No real-time co-editing |
| G5 | **Customer names are sensitive** but appear in historical files | Customer names are stored only on questionnaires, never copied into knowledge. They are redacted from model prompts by default, and the configuration says so explicitly |
| G6 | **CSV export formula injection.** Escaping silently would change approved answers (see §8, F3) | Surfaced as an export validation issue for the operator to resolve. Never silently altered (11 §5.5) |
| G7 | **Deadlines** are not mentioned, yet they drive the daily workflow | An optional `due_at` on questionnaires. The overview sorts by it |
| G8 | **Yes/No + comment answer formats** are very common | Answers carry an optional `choice` separately from `text`. Choices are mapped to the template's response field and text to its explanation field. Allowed values come only from the template or explicit configuration (11 §4.4–4.5) |

---

## 8. Review of the questionnaire format requirements (added later)

The CSV-first, fidelity-first direction is consistent with the restraint principles, and it replaces this review's earlier XLSX-first assumption (S15). Issues found and how they are resolved:

| # | Issue | Resolution |
|---|---|---|
| F1 | "Unchanged round trips are byte-identical" can't be met by parsing and re-serializing. CSV writers normalize quoting, terminators and encoding | Export is **byte splicing** into the original bytes, using field spans recorded by a span-preserving tokenizer (11 §3.2, §5.2). Untouched bytes are copied verbatim, so identity holds by construction and is checked by re-tokenizing the output (V9–V11) |
| F2 | Question identifiers can be missing or duplicated, and wording can repeat | Identity is the physical record position in the original document. Vendor IDs are metadata (11 §3.4) |
| F3 | Formula-injection escaping conflicts with "do not escape approved answers in ways that change their meaning". Bullet answers starting with `-` are legitimate | Surfaced per value. The operator edits the answer, acknowledges it, or applies a neutralization the template explicitly declares (11 §5.5). Customer-provided fields are never modified |
| F4 | Characters that the file's encoding can't represent (for example `≥` in Windows-1252) would otherwise be replaced silently | Strict encoding. The export is blocked with a list of characters to edit (V6) |
| F5 | Material template changes vs reuse: a "compatible change" heuristic is risky | *Any* header difference requires revalidation with a prefilled mapping (one confirmation). Strict on purpose (11 §4.3) |
| F6 | Templates with only one response field, but answers with a choice and text | Explicit, previewed combine rule per mapping, or text not exported with a warning. No implicit merging (11 §4.5) |
| F7 | Ragged rows: writing to a missing field changes structure | A structural extension needs explicit per-export confirmation (11 §5.2) |
| F8 | Exporting before every answer is approved is operationally necessary, for example to send progress | A **working export** writes only approved answers and leaves everything else untouched. It is marked incomplete in the app and in the filename. Unapproved content is never exported (11 §5.1, D13) |
| F9 | "Vendor reimport outcomes where observable" is only observable if the operator says so | An optional one-click outcome on the export record (metric F8, optional signal). Vendor compatibility is claimed only with fixtures and authorized reimport tests (11 §6) |
| F10 | Format metrics that include historical imports could conflict with "historical imports must not inflate live metrics" | Format metrics are reported **split by origin**. They are never included in questionnaire-operations metrics (07 §2, Formats) |
| F11 | Python's `csv` module gives no byte offsets | A small purpose-built tokenizer, justified by the fidelity requirement and verified differentially against `csv.reader` and by property tests |

## 9. Decisions

**Resolved.** The product owner approved the decisions on 2026-12-05. The authoritative register is `10-scope-assumptions-decisions.md` §3. The list below is kept as the historical record of what was asked.

The decisions themselves are listed in `10-scope-assumptions-decisions.md` §3. The most consequential are:

1. **Single workspace per deployment** (S3).
2. **Active time is deferred entirely** (S6).
3. **Recurrence threshold for normalization proposals** (S4). The default is at least 3 occurrences across at least 2 questionnaires.
4. **Format policies** (D12–D15): formula-like export values, partial exports, the template material-change rule, supported encodings.
5. **Authentication:** local accounts for the MVP, with OIDC as the first hardening item, or OIDC from M1.
6. **First AI provider adapter**, and whether semantic retrieval uses a local embedding model or a hosted one. This is about data destinations; see 05 §4.
