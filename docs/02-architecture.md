# 02 — Architecture Proposal

Status: **Planning**.

## 1. Shape

The system is a **modular monolith**: one backend codebase deployed as two processes (API and worker), one PostgreSQL database, one blob volume and one single-page web app.

```
             ┌──────────────────────────── single host / docker compose ─────────────────────────┐
 Browser ───▶│  api (FastAPI)  ── serves SPA build, REST/JSON, session auth, authorization       │
  (SPA)      │      │                                                                            │
             │      ├── PostgreSQL 16 (state, events, FTS, pg_trgm, [pgvector], job queue)       │
             │      └── blob volume (original documents, exports; content-addressed)             │
             │  worker ── same codebase: import parsing, normalization, AI drafts, metrics,       │
             │            recommendation rules, freshness sweeps, Slack socket-mode listener      │
             └──────────────────────────────────────────────────────────────────────────────────┘
                    │ (optional, admin-enabled)              │ (optional, admin-enabled)
                    ▼                                        ▼
             AI provider API                            Slack API
```

Three containers: `api`, `worker`, `postgres`. Optional outbound destinations (an AI provider and Slack) are **off by default** and are enabled explicitly by an administrator.

## 2. Backend modules

Each module owns its tables and exposes a Python service interface. Modules don't query each other's tables directly. Modules marked **pure** have no I/O and are tested in isolation.

| Module | Responsibility | Pure core? |
|---|---|---|
| `core` | Configuration, database session, authentication, authorization policies, the event writer, idempotency | — |
| `blobs` | `BlobStore` interface. Local filesystem implementation, content-addressed by SHA-256 | — |
| `formats` | Format adapters behind the `FormatAdapter` protocol (MVP: `csv`), dialect detection, span-preserving tokenizer, template detection, versioned mappings, export planning, splicing and verification (see 11) | Tokenizer, detection, export planning and verification: **pure** |
| `ingestion` | Upload handling, safe archive expansion, batches (historical vs live), source-record persistence, reconciliation | — |
| `questionnaires` | Questionnaires, questions, answer versions, approvals, assignments, dispositions, the export service (calls `formats` through the protocol only) | Disposition derivation: **pure** |
| `knowledge` | Items, revisions, sources, approvals, scopes, search, **eligibility**, freshness | Eligibility and freshness: **pure** |
| `normalization` | Turns historical answers into clusters and proposals | **pure** engine; thin persistence wrapper |
| `response` | Interpret → retrieve → sufficiency → compose → validate → route, with budgets | Validators and the budget controller: **pure** |
| `ai` | Provider-independent adapter, data-destination policy, call logging, deterministic fake provider | — |
| `sme` | Requests, question links, messages, interpretations, channels (`native`, `slack`) | Interpretation state machine: **pure** |
| `analytics` | Metric definitions, computation, snapshots, drill-down, post-questionnaire analysis | Metric functions: **pure** |
| `optimization` | Recommendation rules, the backlog, decisions | Rules: **pure** |
| `admin` | Settings, users and people, integrations (encrypted credentials), retention and deletion | — |

The pure modules are where the specification asks for "independently testable" subsystems: normalization, analytics, validation and eligibility.

## 3. Technology evaluation

| Concern | Decision | Alternatives considered | Rationale | Revisit if |
|---|---|---|---|---|
| Backend language | **Python 3.12** | TypeScript (Node) | Strong text processing and future document libraries (XLSX, DOCX, PDF); mature AI SDKs; data tooling for evaluation | — |
| Web framework | **FastAPI** + Pydantic v2 | Django, Litestar | Typed request and response models generate the OpenAPI schema → typed frontend client. Django's admin and ORM are not needed | We need Django-style admin screens (unlikely) |
| ORM and migrations | **SQLAlchemy 2** + Alembic | Django ORM, raw SQL | Explicit queries; good PostgreSQL feature support (JSONB, tsvector) | — |
| Database | **PostgreSQL 16** | SQLite | Concurrency, FTS, `pg_trgm`, JSONB, optional `pgvector`, `SKIP LOCKED` queue | — |
| Search | **PostgreSQL FTS + `pg_trgm`**, fused with reciprocal rank fusion | Elasticsearch/OpenSearch | Corpus size is tens of thousands of rows. No new infrastructure | p95 search above 500 ms at expected volume |
| Semantic retrieval | **Optional `pgvector`**, active only when an embedding provider is configured | Separate vector database | Same database. Off without a provider, so the app works without AI | Evaluation shows no gain → leave it off |
| Background jobs | **PostgreSQL-backed queue** (`procrastinate`, or a minimal in-house `SKIP LOCKED` table if that library doesn't fit) | Celery+Redis, RQ, Dramatiq | No broker. Durable, transactional enqueue in the same transaction as the state change | Throughput needs beyond a single database (not expected) |
| Object storage | **Local volume** behind `BlobStore` | MinIO, S3 | No new infrastructure for single-host deployment | Multi-host deployment |
| Frontend | **React + TypeScript + Vite** SPA | Next.js | No SSR or SEO need. Simpler deployment: static files served by the API | — |
| UI kit | **Tailwind + shadcn/ui** (Radix primitives) | MUI, Mantine | Components are owned code (no version lock-in) with accessible primitives; token-driven theming | — |
| Data grid | **TanStack Table** (+ TanStack Virtual) | AG Grid | Headless, so it matches the design system. Virtualization for 1,000+ rows | — |
| Server state | **TanStack Query** | Redux | Caching and invalidation of server state. No global client store needed | — |
| Charts | **Recharts** | visx, ECharts | Enough for the counts, rates and distributions the metrics need | — |
| Slack | **Slack Bolt for Python**, Socket Mode by default, HTTP mode optional | Raw Web API | Socket Mode needs no public inbound endpoint (good for single-host deployments); Bolt handles signature verification in HTTP mode | — |
| Tests | **pytest** (+ hypothesis for pure modules), **Vitest**, **Playwright** + axe-core | — | — | — |
| Packaging | Docker images; `compose.yaml` (production), `compose.demo.yaml` (synthetic) | Kubernetes manifests | Single host is enough for a small team | — |

## 4. Ingestion pipeline

The format subsystem — CSV adapter, template mappings, export by byte splicing and export validation — is specified in **`11-questionnaire-format-subsystem.md`**. This section covers only the surrounding pipeline.

```
upload → quarantine (size/type/magic checks) → hash → dedupe → [zip: safe expand → per-entry recurse]
      → adapter = registry.detect(file)  (MVP: csv; other formats → recorded as unsupported_format)
      → dialect profile (confirm if uncertain) → tokenize with byte spans → template fingerprint
      → approved mapping? reuse : propose mapping → operator confirms (new mapping version)
      → classify every record → source_records → reconcile counts
      → create questionnaire(origin) + questions (+ prefilled or historical answer versions)
```

- **Adapter interface:** `FormatAdapter` (11 §2). New formats are added by registering an adapter; the core is unchanged.
- **Reconciliation invariant**, checked before a batch can be marked complete: per document, `records_seen = Σ records by kind`, and every question record has status `extracted`, `failed` (with reason) or `needs_mapping`. Per batch: `files = parsed + duplicate + failed + unsupported_format`.
- **Metadata extraction.** Dates come from filename patterns and mapped columns, each with provenance (for example `source: "filename"`). Product mentions are matched only against scopes that already exist; other candidate mentions are proposed for the user to confirm. Customer names come from user input at upload, or from a filename-pattern suggestion that the user confirms. **Nothing is inferred without a source.**
- **Safety:** see `05-threat-model.md` §5. Parsing runs in the worker with time and memory limits for each file.

## 5. Normalization engine

**Input:** `HistoricalAnswer[]` (question text, choice, answer text, source ID, date if known, questionnaire ID).

**Output:** `Cluster[]`, `Proposal[]` and `Flag[]`. Pure and deterministic for a given input, configuration and (optional) cached model responses.

Stages:

1. **Canonicalize.** Normalize Unicode, whitespace, case and punctuation. Strip boilerplate ("Please see attached", "Yes."). Split compound answers into sentences.
2. **Exact deduplication.** Group by hash of the canonical form.
3. **Assertion feature extraction (deterministic lexicon).** Each sentence gets:
   - *modality*: `supports`/`can`/`available` < `required`/`must` < `enforced`/`enabled by default`
   - *quantifier*: `some`/`certain` < unqualified < `all`/`every`/`always`/`never`/`100%`
   - *assertion kind hints*: policy (`policy states`, `policy requires`), practice (`we perform`), capability (`supports`, `can`), enforcement (`enforced`, `blocked`, `required check`), coverage (`all users`, `all repositories`), effectiveness (`audited`, `tested`, `no exceptions`)
   - *commitment markers*: `we will`, `within N days`, `upon request`, `guarantee`, `contract`, `notify`
   - *temporal markers*: `currently`, `planned`, `by Q3`, `in 2025`, `will be migrating`
   - *specificity*: named tools, vendors, versions, numbers
4. **Near-duplicate clustering.**
   - Without AI: trigram similarity above a threshold.
   - With embeddings: cosine similarity plus trigram.
   - **Hard constraint:** two sentences can only be in the same cluster if they have identical modality, quantifier, commitment and scope feature vectors. So "MFA is supported" and "MFA is enforced for all users" can never merge, whatever their similarity.
5. **Conflict detection.** Clusters about the same subject — high topical similarity but different features, or opposite polarity ("we do not…") — are linked as *conflicts*, with the source dates shown so recency is visible.
6. **Flags.**
   - `universal_claim`: quantifier is universal.
   - `customer_commitment`: commitment markers present, or the customer's name appears in the text.
   - `possibly_outdated`: a temporal marker is present, or the newest source is older than the configured window, or a newer conflicting cluster exists.
   - `sensitive`: specificity markers (tool names, versions, network details, named vulnerabilities) or a configured sensitive-topic lexicon.
   - `unsupported_generalization`: a universal claim in a cluster whose other members are scoped.
7. **Proposal generation** for clusters at or above the recurrence threshold:
   - *Without AI:* the representative is the newest member that carries no flags.
   - *With AI (optional):* a model proposes consolidated wording **constrained to the cluster's feature vector**. The proposal is rejected automatically if its extracted features differ from the cluster's.
   - Proposals are never auto-approved.
8. **Provenance.** Every proposal lists every member source ID. Nothing is discarded; clusters below the threshold are kept with `proposed = false`.

Test fixtures include the MFA ladder (supported / required / enforced / enforced for all users), the CI ladder (required status check ≠ tests executed ≠ tests required to pass) and negation pairs. These are regression tests that must always pass.

## 6. Response engine

```
question ─▶ [1 Interpret] ─▶ [2 Retrieve] ─▶ [3 Sufficiency] ─▶ [4 Compose] ─▶ [5 Validate] ─▶ [6 Route] ─▶ draft + disposition
                 (AI)        (deterministic)       (AI)              (AI)        (deterministic)  (deterministic)
```

1. **Interpret** (AI, structured output). Returns `{requested_information, assertion_kind, universality_requested: bool, scope_mentions[], expects_choice: bool, specificity: low|medium|high, sensitive_topics[], possibly_not_applicable: bool}`. Without AI this step is skipped, and the user sees deterministic keyword retrieval only.
2. **Retrieve** (deterministic).
   - Hybrid search over **approved revisions**: FTS + trigram (+ vector if enabled), fused with reciprocal rank fusion, top *k* = 8.
   - The candidates are split by the **eligibility function** into `eligible` (may enter the composer) and `visible_ineligible`, which is shown to the human with a reason (stale, scope mismatch, unknown disclosure, NDA required, and so on).
   - Historical answers are retrieved separately and **only for display**.
3. **Sufficiency** (AI, structured output). For each eligible statement: `supports | partially_supports | irrelevant`, plus an overall `sufficient | qualified_answer_possible | insufficient`. It compares the requested `assertion_kind` and universality against the statements' metadata and wording.
4. **Compose** (AI, structured output). Input: the question and the eligible statements *only*. Output: `choice`, plus `sentences[]`, each with `citations[]`. Instructions favor the minimum sufficient answer.
5. **Validate** (deterministic; each check is a pure function):
   - Every sentence has at least one citation, and every citation is in the eligible set.
   - A universal quantifier in the draft must appear in a cited statement.
   - Commitment markers in the draft must appear in a cited statement.
   - Numbers, dates and proper nouns or tool names in the draft must appear in cited statements.
   - Each cited item's disclosure is re-checked against the questionnaire's NDA flag.
   - Length stays within a bound relative to the cited content.
   - Causal or relational connectives not present in the sources are flagged (C6).
   - **Outcome:** failures are attached as flags. Hard failures — an uncited sentence, an ineligible citation, a disclosure violation — **discard** the draft and route the question instead.
6. **Route** (deterministic) to a suggested disposition with reason codes, for example `insufficient_knowledge`, `universality_not_supported`, `stale_knowledge_available`, `disclosure_blocked`, `possibly_n_a`, `budget_exhausted`, `restricted_topic`.

**Budgets and stopping conditions.** These are enforced by a `BudgetController` and configured per workspace:
- At most 4 model calls per question (interpret, at most one reformulation, sufficiency, compose).
- At most 1 retrieval reformulation, and only if the first retrieval produced no eligible candidates.
- A token ceiling per questionnaire run.

**Stop when:**
- sufficiency is `sufficient`;
- the reformulated retrieval returns no new candidates;
- the budget is exhausted;
- the interpretation flags a restricted topic;
- sufficiency is `qualified_answer_possible` and the question asks for universality. In that case a qualified draft is offered *and* the question is flagged for a human decision.

**Bypass.** "Answer manually" never waits for generation. Pending generation for that question is cancelled and recorded as `bypassed`.

## 7. AI adapter

```python
class ModelProvider(Protocol):
    def generate_structured(self, *, purpose: Purpose, system: str, input: list[Message],
                            schema: type[BaseModel], max_tokens: int) -> StructuredResult: ...
class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...
```

- **Purposes** are an enumeration: `interpret`, `sufficiency`, `compose`, `normalize_consolidate`, `sme_interpretation`. Each purpose has a fixed system prompt (versioned in code), a fixed output schema and an allowed **data class**:
  - `external_eligible`: only knowledge eligible for external use (compose, sufficiency).
  - `internal`: may include historical answers and SME wording (normalization, SME interpretation).
  - **`restricted` content is never sent to any provider.** This is enforced in the adapter by checking the data class of every record attached to the call.
- **Data-destination policy.** The administrator enables a provider and records the approved destination, its region and its retention terms, and picks which purposes may use it. Nothing is sent until that is done.
- **Customer names** are replaced with placeholders in prompts by default.
- **Call log.** Every call emits an `ai.call.completed` event with provider, model, purpose, latency, token counts, input record IDs and outcome. Prompt and completion text are **not** stored by default. A short-retention debug mode can be enabled.
- **Implementations:**
  - `FakeProvider`: deterministic and scriptable; used in tests and the default for evaluation replay.
  - One hosted provider adapter first.
  - An evaluation **response cache** keyed by `(purpose, prompt_version, model, input_hash)` makes evaluation runs replayable.
- **Hosted provider notes (first adapter: Anthropic Messages API):**
  - Use schema-constrained structured outputs for every purpose.
  - Handle `refusal` and `max_tokens` stop reasons explicitly; they route to manual handling, never to a retry loop.
  - The model ID comes from configuration, not code.
  - Retention and zero-data-retention eligibility differ by model and account, so the destination record must state the retention terms the administrator approved.
  - Embeddings need a separate `EmbeddingProvider`: either a local ONNX model, which keeps data inside the deployment, or a hosted embedding service, which is another destination. This is decision D5.

## 8. Authorization model

The roles are `admin`, `compliance` (the operator), `approver` (an optional extra; compliance can approve by default), `sme` and `viewer`.

Policies are code-level functions such as `can(actor, action, resource)`. They are checked in the service layer, not only in routes, and they are tested as a matrix.

Restricted knowledge and restricted historical answers can be read only by `admin` and `compliance` users who have the `restricted_access` grant.

## 9. Concurrency and idempotency

- Mutating API calls accept an `Idempotency-Key` header, which is stored with its response for 24 hours.
- Answer and knowledge revisions carry `parent_version_id`. A write against a stale parent returns `409` with the current version.
- Jobs are keyed (for example `generate_draft:{question_id}:{answer_version_id}`), so enqueueing the same job twice is a no-op.
- Slack events are deduplicated on Slack's `event_id`, or for interactive payloads on the `(action_ts, user)` pair.

## 10. Configuration and deployment

- **Required environment variables:** `DATABASE_URL`, `SECRET_KEY` (session signing), `ENCRYPTION_KEY` (integration credentials), `ENVIRONMENT ∈ {production, demo}`, `BLOB_PATH`.
- `docker compose up` runs the migrations and then starts the API and worker. On first visit, the setup wizard asks for the workspace name and creates the first administrator.
- The demo stack (`compose.demo.yaml`) uses separate volumes. `make demo-seed` refuses to run unless `ENVIRONMENT=demo` *and* the database workspace row says `demo`.

## 11. Testing strategy

| Layer | Tooling | Focus |
|---|---|---|
| Pure modules | pytest + hypothesis | Normalization ladders, validators, eligibility truth table, freshness, metric fixtures, recommendation rules, interpretation state machine |
| Services and API | pytest + a PostgreSQL test container | Authorization matrix, event emission per workflow, idempotency, reconciliation invariants |
| Formats and ingestion | CSV fixture corpus (11 §10), property tests (tokenizer reconstruction, zero-write byte identity, unwritten-byte preservation), differential tests against `csv.reader`, ZIP and hostile files, `FakePortalAdapter` | Fidelity, extraction counts, locations, failure surfacing, adapter extensibility |
| Frontend | Vitest + Testing Library | Components, keyboard handling, state |
| End to end | Playwright + axe-core | Critical flows, accessibility, both themes |
| Evaluation | Offline harness (see 08) | Baseline comparisons, quality metrics |
