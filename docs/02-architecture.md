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
| Semantic retrieval | **Optional local embedding model** (`bge-small-en-v1.5`, ONNX Runtime, in-process), behind `SQP_SEMANTIC_RETRIEVAL`; vectors in a plain table, compared in memory | `pgvector`; a separate vector database; hosted embeddings | No new infrastructure and no new data destination. Off by default, so the app works without it. A few thousand 384-number vectors need no index | Approved statements in the tens of thousands, or p95 retrieval above 500 ms → `pgvector` |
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
2. **Exact deduplication.** Group by hash of the canonical form. **Recurrence counting** (D6) runs after questionnaire-level deduplication. Identical files are already merged by SHA-256. Questionnaires that are copies or re-imports — the same customer reference (or both unknown) with ≥90% of question-answer pairs identical after canonicalization — form one *questionnaire family* and count once.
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
5. **Conflict detection over all clusters, including singletons** (D6). Clusters about the same subject — high topical similarity but different features, or opposite polarity ("we do not…") — are linked as *conflicts*, with source dates shown so recency is visible. **Surfacing is bounded:** a conflict enters the review queue only if it touches approved knowledge, an open proposal, a commitment-flagged statement or a question with live demand. Every other conflict is recorded and shown as a badge on history search results, and counted in Health metric H4b.
6. **Flags.**
   - `universal_claim`: quantifier is universal.
   - `customer_commitment`: commitment markers present, or the customer's name appears in the text.
   - `possibly_outdated`: a temporal marker is present, or the newest source is older than the configured window, or a newer conflicting cluster exists.
   - `sensitive`: specificity markers (tool names, versions, network details, named vulnerabilities) or a configured sensitive-topic lexicon.
   - `unsupported_generalization`: a universal claim in a cluster whose other members are scoped.
7. **Routes to a knowledge proposal.** Recurrence is *one* route, not an eligibility requirement (D6):
   - **Recurrence:** feature-constrained clusters at or above the threshold (default ≥3 occurrences across ≥2 distinct questionnaire families) get an automatic promotion recommendation.
   - **Explicit promotion:** an operator can propose any historical answer, cluster or manual answer as knowledge at any time. Typical reasons: foundational knowledge useful for composition, commercially important, contractually significant, high-risk. The reason is optional free text and is recorded.
   - **Live demand:** rule `promote_on_demand` (07 §6), so knowledge that becomes important despite little history is surfaced.
   - **Attention lane (not proposals):** below-threshold statements flagged `customer_commitment`, or in conflict with approved knowledge, are listed in a bounded, filterable Attention view ranked by flag severity and recency. It is a list, not a task queue. Each item can be dismissed, left alone, or promoted explicitly.
   - Everything else stays as searchable history with no maintenance obligation.

   Proposed wording:
   - *Without AI:* the representative is the newest member that carries no flags.
   - *With AI (optional):* a model proposes consolidated wording **constrained to the cluster's feature vector**. The proposal is rejected automatically if its extracted features differ from the cluster's.
   - Proposals are never auto-approved.
   - Statements detected as non-English are marked `language_unsupported` and excluded from clustering, so they are never reported as normalized (A8).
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

All provider-specific code lives behind this interface. Nothing outside `ai.providers.*` imports a provider SDK, and an `import-linter` contract enforces this (D4).

```python
class ModelProvider(Protocol):
    def generate_structured(self, *, purpose: Purpose, system: str, input: list[Message],
                            schema: type[BaseModel], max_tokens: int) -> StructuredResult: ...
class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...
```

- **Workloads and model assignment** (D4): `normalization`, `embeddings`, `interpretation`, `generation` (sufficiency and composition), `validation` (optional; off unless evaluation justifies an AI check beyond the deterministic validators), `sme_translation`. Each workload is assigned independently to a provider destination and model ID in configuration. One real provider is enough for the MVP.
- **Purposes** are an enumeration: `interpret`, `sufficiency`, `compose`, `normalize_consolidate`, `sme_interpretation`, `validate`. Each purpose has a fixed system prompt (versioned in code) and a fixed output schema. Purposes add their own *content* rules on top of processing authorization (for example, compose accepts only `EligibleStatement`, `03` §4).
- **Processing authorization (D27, `12-data-processing-policy.md`).** *Superseded text:* an earlier version of this section gave normalization a data class `internal` meaning "anything not `restricted`", which made the absence of a lexicon match sufficient for transmission and contradicted §8. That rule is withdrawn. Every provider call goes through one boundary (`sqp.processing.boundary` → `sqp.ai.gateway.AIGateway.invoke`), which requires, for every item in the request and every source it derives from:
  - a workspace processing policy whose mode is not `disabled` (the default);
  - the destination authorized by that policy, at its current configuration digest, for the workload;
  - source authorization (`authorized_sources` mode, batch or questionnaire level) or record authorization (`explicit_records` mode);
  - no hold at any level and no manual restricted mark; in `authorized_sources` with `withhold_flagged`, no uncleared restricting flag.
  Sensitivity classification only ever subtracts. Re-authorization happens on every attempt, immediately before transmission.
- **Data-destination configuration vs authorization** (D4, A5, D27). Administrators configure destinations (provider, model, region, retention terms, credential reference). Configuration authorizes nothing. The processing policy authorizes a destination per workload, pinned to the configuration digest, so any configuration change requires a new, confirmed authorization. Authorizing a destination for generation does **not** authorize it for embeddings or any other workload.
- **Customer identifiers** known from questionnaire metadata are replaced with stable keyed pseudonyms by default (`12` §4); the policy may allow original identifiers. This is substitution of known identifiers, not anonymization.
- **Call log.** Every authorization writes a `processing_decisions` row (ids, digests, policy version, reason codes; no text). Every call emits an `ai.call.completed` event with provider, model, purpose, latency, token counts, input record IDs, the decision id and outcome. Prompt and completion text are **not** stored by default. A short-retention debug mode can be enabled.
- **Implementations:**
  - `FakeProvider`: deterministic and scriptable; used in tests and the default for evaluation replay.
  - One hosted provider adapter first.
  - An evaluation **response cache** keyed by `(purpose, prompt_version, model, input_hash)` makes evaluation runs replayable.
- **Hosted provider notes (first adapter: Anthropic Messages API):**
  - Use schema-constrained structured outputs for every purpose.
  - Handle `refusal` and `max_tokens` stop reasons explicitly; they route to manual handling, never to a retry loop.
  - The model ID comes from configuration, not code.
  - Retention and zero-data-retention eligibility differ by model and account, so the destination record must state the retention terms the administrator approved.
  - Embeddings do not go through a provider. A **local ONNX** model runs in-process (`sqp.knowledge.embedding`, adopted after the C1 evaluation: D5, O5), so no text leaves the deployment and no destination or policy is involved. Hosted embeddings are not offered. Lexical retrieval is the default, and the system works fully without embeddings.

## 8. Authentication and authorization boundaries

**Authentication (D3).** Authentication is separate from authorization, so OIDC can be added without restructuring:

```
 credentials ──▶ IdentityProvider (LocalPasswordProvider now; OidcProvider later)
                    └─▶ ExternalIdentity{provider, subject, email, display_name, verified}
                           └─▶ IdentityLinker ─▶ Person (people.id)   [identity_links table]
                                  └─▶ SessionService (server-side session, revocable) ─▶ Principal{person_id, roles, grants}
 every request ──▶ session cookie ─▶ Principal ─▶ authorization policies (service layer)
```

- `IdentityProvider` implementations only establish *who* someone is. Roles and grants live on `people` and are never taken from the identity provider in the MVP. Mapping IdP groups to roles is a later, additive option.
- **Local authentication** follows sound practice:
  - Argon2id hashing.
  - At least 12 characters, checked against a small common-password list.
  - Login rate limiting per account and per source.
  - Generic error messages.
  - Server-side sessions with idle and absolute timeouts.
  - Rotation on login and privilege change.
  - HttpOnly, SameSite=Lax cookies (Secure outside local development).
  - CSRF double-submit token on every mutating request.
  - **No development bypass or default credentials.**
- **Production-readiness notice:** a production-environment deployment using local authentication shows an admin-visible notice (10 §5).

**Authorization.** The roles are `admin`, `compliance` (the operator), `approver` (an optional extra; compliance can approve by default), `sme` and `viewer`.

Policies are code-level functions such as `can(actor, action, resource)`. They are checked in the service layer, not only in routes, and they are tested as a matrix.

Restricted knowledge and restricted historical answers can be read only by `admin` and `compliance` users who have the `restricted_access` grant.

**Explicit grants and restricted information (M3.1).** Roles say what kind of work someone does. They never open the historical corpus on their own. Two explicit grants sit on `people`, are off by default and are set only by an administrator:

- `curation_access`: past questionnaires and unverified candidates.
- `restricted_access`: restricted content.

Administrators are not exempt: an administrator without `restricted_access` cannot read restricted content. `can()` requires both the role and every grant the action needs (`authz.GRANTS`).

The six permissions are kept apart:

| Permission | Actions (now or planned) | Who |
|---|---|---|
| Inspect original historical sources | `history.read`, `history.import` | Role (admin, compliance, approver, viewer; import: admin, compliance) **and** `curation_access` |
| Curate candidates | `history.candidate_review`, `history.normalize_run`, `history.restriction_mark` | Role (admin, compliance, approver) **and** `curation_access` |
| Inspect restricted content | Viewing any restricted or unclassified answer or candidate; `history.restriction_clear` | `restricted_access` (clearing also needs admin/compliance and `curation_access`) |
| Approve factual representations | Approved-knowledge actions (M4) | Approver/compliance roles; separate from curation |
| Authorize external disclosure | Disclosure workflow (M4/M5) | A separate action. Never implied by any of the above. |
| Use approved knowledge in responses | Response actions (M5) | Operators. Approved knowledge only, never the raw corpus. |

Operators and SMEs do not receive historical sources or unverified candidates automatically.

**Restriction is stored state, not a classification run at read time.**

- `answer_restrictions` holds one row per historical answer version, with the following fields:
  - `flags`: sticky; a later classifier can add flags but never remove them.
  - `cleared_flags`: flags cleared by a person, with the reason recorded.
  - `manual`: a deliberate restricted mark.
  - `classifier_version`: a hash of the classifier source.
  - `content_digest`.
  - `restricted`: the effective value.
- **A missing row counts as restricted.** Unknown sensitivity never broadens access.
- An answer is re-classified only when its content or the classifier version changes.
- Manual marks propagate to the candidates built from the answer. A mark on a candidate is stored as a manual mark on every one of its source answers. That way it also hides those answers in search, and it survives runs that re-cluster the wording.
- Related items are redacted when the other side's candidate or any of its source answers is restricted.
- Every mark and clear is appended, with its reason, to the row's `log`. Only restricted viewers see the log.
- Clearing is deliberate: it is a separate action with a reason, it is audited (`history.restriction_cleared` / `candidate.restriction_cleared`), and it survives later runs and classifier changes.
- The lexical classifier only assists. It can make something *more* restricted, never less. A perfect classification is not assumed.

**Search has no oracle.** For a viewer without `restricted_access`, restricted and unclassified answers are removed from the population **before** matching, ranking, counting and pagination. Totals, offsets and ids are therefore identical for a term that occurs only in restricted material and for a term that occurs nowhere (tested in `test_m31_authorization.py`). Nothing is redacted after the search runs.

**Model transmission and disclosure do not depend on sensitivity classification.**

- Whether data may be sent to a hosted model is a separate processing authorization (`12-data-processing-policy.md`): workspace policy, destination and workload authorization, and source or record authorization.
- Whether data may be disclosed externally is a separate authorized workflow.
- Neither is ever decided by the lexical classifier, and an "unrestricted" classification grants neither.
- Development and evaluation transmit synthetic data only.

**Embedded instructions** in imported content are untrusted data. They are never executed or followed. Reviewers who may see the source are shown them as quoted, labelled questionnaire text. Detection is a hint, not the defence: no workflow treats imported text as instructions.

Every route declares an `action`. A router-level check fails closed if a route has no declared action, and a test enumerates all routes to prove it.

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
