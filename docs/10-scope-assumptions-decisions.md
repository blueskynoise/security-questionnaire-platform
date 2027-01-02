# 10 — Exclusions, Assumptions and Decision Register

Status: **Planning — decisions reconciled 2026-12-05**.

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

## 2. Assumptions (approved as refined, 2026-12-05)

| # | Assumption | Treatment |
|---|---|---|
| A1/A2 | Initial envelope: 2–6 operators, about 50 SMEs, at most 100 historical files and 50,000 answers at onboarding, a few live questionnaires per week | **Planning and performance-test assumptions, not product limits.** No caps on users, files or answers. Use background processing, pagination, bounded memory (streamed parsing) and resumable imports. Test the envelope and stress-test beyond it (at least 5× the answer volume). Record observed performance and real limits in the evidence notes. File-size and ZIP limits are configurable **safety** limits (05 T5), not workload caps |
| A3 | CSV-first | Perfect CSV import, mapping, editing, validation and original-template export before adding formats. Other formats and the browser extension are demand-driven (F9). No vendor compatibility claims without fixtures and authorized reimport testing |
| A4 | Single-host Docker deployment | No object storage service, orchestrator or horizontal scaling without demonstrated need. A documented and tested **backup and restore procedure** covering database records and original uploaded files is required (09 M1, M9) |
| A5 | An organization may authorize one hosted provider, or none | Authorization is **per destination and per purpose**: authorizing an answer-generation provider does not authorize an embedding provider or any other purpose (02 §7) |
| A6 | Approvals | As refined in D7 |
| A7 | Slack is the only external collaboration adapter | The SME workflow is channel-independent |
| A8 | English-language processing | Questions or answers detected as non-English are marked `language_unsupported` and never reported as successfully normalized. They remain searchable as history |
| A9 | Freshness | 365 days is a configurable **workspace fallback**, not a universal requirement. Optional per-record override (`review_interval_days`). Expired on-demand knowledge is reconfirmed when needed, with no recurring tasks. Retrieval and reuse never reset freshness. Missing `last_verified_at` means stale, never current |
| A10 | Customer information | Customer names and context are retained where authorized, because they matter for scope, historical commitments and disclosure. Exposure is minimized: replaced with placeholders in model prompts and excluded from embeddings, Slack messages and event payloads (IDs only). No manual redaction is required before onboarding |

## 3. Decision register

Decision states:
- **Approved:** confirmed by the product owner (2026-12-05).
- **Open:** needs organizational input before the dependent milestone.

These are configurable product defaults, not established requirements of any particular organization.

### 3.1 Approved

| ID | Decision | Design consequence |
|---|---|---|
| D1 | One workspace per deployment; synthetic and production deployments entirely separate; **no multi-tenancy** | 00 S3, INV-11 |
| D2 | **No active-time measurement in the MVP.** No browser activity instrumentation, manual time entry, timers or estimated labor reporting | 06 §6 kept as a *deferred consideration* with no implementation effort allocated. Analytics and recommendations are designed to need no labor time |
| D3 | **Local authentication for development and synthetic evaluation; OIDC required before production use involving real organizational information.** M1 establishes authentication and authorization boundaries that OIDC plugs into without restructuring. Local authentication still follows sound practice: Argon2id hashing, rate limiting, server-side revocable sessions, CSRF protection, no authorization bypasses or development backdoors | 02 §8; production-readiness gate §5 |
| D4 | **Anthropic is the first real provider adapter**, behind a provider-independent interface, plus a deterministic mock provider for automated tests. Model assignments are configured **per workload** (normalization, embeddings, interpretation, generation, validation, SME translation) without needing several real providers. No real organizational data goes to an external provider without explicit organizational authorization. Manual workflows need no provider | 02 §7 |
| D5 | **Embeddings are not assumed necessary.** Lexical hybrid retrieval is the baseline. A **local ONNX** embedding model is adopted only if evaluation shows a meaningful gain, weighed against false matches, resource requirements and operational complexity. No hosted embeddings by default **Adopted 2027-01-01:** the C1 evaluation showed the gain (`docs/evidence/C1-ai-evaluation.md` §3, §7), the product owner accepted the model (O5), and it is built behind `SQP_SEMANTIC_RETRIEVAL`, off by default (14 §1.1) | 08 §5–6 |
| D6 | **3 occurrences across ≥2 distinct questionnaires** is the initial configurable threshold for *automatic promotion recommendations*. Recurrence is counted after **deduplicating repeated imports and copies of the same questionnaire**. The threshold is **not an eligibility requirement**: foundational, commercially important, contractually significant or high-risk knowledge can be promoted explicitly at any time. Contradiction detection covers **all** historical records. One-off answers stay searchable history without maintenance obligations | 02 §5 |
| D6c | Historical answers stay unverified until approved through the knowledge workflow. Historical retrieval is never a fallback for customer-facing claims | T3, INV-16 |
| D7 | The **same authorized person may grant both** the technical-accuracy and the disclosure approval, recorded as **separate decisions**. Separation of approvers is configurable (workspace-wide, or required for specific disclosure classes) but not required by default. **Material edits invalidate affected approvals** | 03 §3–4 |
| D8 | **`nda` stays a distinct disclosure class**, but an NDA **does not automatically authorize** every NDA-classified record. Eligibility also requires an NDA authorization rule on the record that covers this customer, scope and any restrictions. **Unknown authorization defaults to restricted use.** Historical disclosure to one customer never establishes authorization for another | 03 §4 |
| D9 | Job queue: M1 spike. **Prefer a maintained, appropriately scoped PostgreSQL-backed library** if it meets the requirements. Don't build custom queue infrastructure just to cut dependency count. Evaluated on durable execution, retries and backoff, idempotency, recovery after worker interruption, cancellation, concurrent claiming, periodic jobs, status and failure visibility, and dependency maintenance and security | Recorded in `docs/adr/0001-job-queue.md` |
| D10 | One consolidated **Insights** area with tabs (Analytics, Health, Recommendations), with drill-downs | Revisit only if usage data supports it |
| D11 | **Configurable retention by data class** (§3.3). Detailed operational events are **not** kept indefinitely: they may contain sensitive metadata even without questionnaire content. Deletion is defined across every derived store, and provenance survives deletion as tombstones | 05 T14, 03 §7 |
| D12 | **Formula-like values:** option A. Contextual detection separates potentially executable content from legitimate text (such as hyphenated bullet lists). Unsafe app-written content needs resolution or authorized acknowledgment, and completed exports are blocked while it is unresolved. Customer-provided fields are never modified, but relevant concerns are surfaced. Acknowledgments and any authorized neutralization are recorded | 11 §5.5 |
| D13 | **Three download kinds:** (1) original template, (2) working export, (3) completed export. A working export may leave questions unresolved but **never inserts unapproved responses**. It is marked incomplete in the application and in the download filename, without changing the template structure. Answers present in an imported template **never count as approved** through our workflow | 11 §5.1 |
| D14 | **Strict header matching.** Any header change requires mapping revalidation, with previously approved mappings offered as suggestions. An incompatible mapping is never applied silently. Recognition, reuse and failures are measured automatically (F2–F4) | 11 §4.3 |
| D15 | **Encodings:** UTF-8 (with or without BOM), **UTF-16 with BOM** (LE and BE), Windows-1252. Unsupported or ambiguous encodings, including BOM-less UTF-16, are surfaced. No lossy conversion. An approved answer that can't be represented in the original encoding is surfaced, never substituted, and the template encoding never changes | 11 §3.1, §5.3 |
| D16 | The original upload is **immutable**. Every export is computed from the original plus the current approved answers, never from a previous export | 11 §5.2 |
| D17 | No vendor-specific compatibility claims (OneTrust or any other platform) until verified with representative templates and authorized reimport testing | 11 §6 |
| D18 | **Evidence levels:** observed facts, inferred insights and validated findings are kept distinct everywhere. Optional AI-assisted friction classification is labeled *inferred (AI)*, is never presented as deterministic telemetry, and never adds mandatory work. Unknown is an acceptable result | 06 §4, 07 §1 |
| D19 | **Status vocabulary:** Planned · Implemented · Tested · Independently verified · Deferred · Known limitation | README, 09 |
| D20 | **Validator quality is evaluated per category** with explicit denominators (08 §6). Deterministic hard failures are separated from model-inferred advisory flags. Advisory flags never become mandatory review tasks. The earlier single "≤10% false flags" rule is withdrawn | 08 §6 |
| D21 | Compliance review of AI-drafted SME interpretations is **on by default**. A setting exists (admin-only, audited) | 03 §3 |
| D22 | **Email addresses get basic format validation only** (`local@domain.tld`, no deliverability checks). Approved after M1 | `api/schemas.py` |
| D23 | **Account self-service is role-independent but strictly scoped:** reading one's own session, changing one's own password and signing out need no role. Nothing else does; a person without roles can do nothing else. Approved after M1 | `core/authz.py` `SELF_SERVICE` |
| D24 | **Temporary authentication and idempotency records are pruned:** failed-login ledger rows after 1 day, revoked or expired sessions 30 days after they ended, idempotency records after 7 days. **Pruning never touches the events table**, so security audit history (`auth.*`, `authz.denied`, `person.*`, `role.*`, `settings.changed`) is kept under its own audit retention (§3.3). Test: `tests/test_maintenance.py`. Approved after M1 | `core/maintenance.py` |
| D25 | **Restore fails closed until deletion reconciliation exists.** A restore into a database where `deletion_log` exists stops with exit code 3. Approved after M1. **M9 requirement:** before any retention or deletion job ships, `ops/restore.sh` must replay `deletion_log` entries newer than the backup (blobs, source records, historical answer text, search vectors, caches) in one transaction, verify that no tombstoned content remains, and only then reopen; covered by an automated test that deletes after a backup, restores, and asserts the content stays deleted | `ops/restore.sh`, 09 M9 |
| D26 | **The append-only event store is compatible with authorized retention and deletion.** Events are protected against UPDATE only; row DELETE is allowed so a retention job can expire them (§3.3). Payloads carry IDs and computed values only (06 §7), and the events table has no foreign keys, so deleting content never requires rewriting events and deleting events never breaks other tables. Enforcing that *only* the retention job may delete (a separate database role, T13) is an M9 item, recorded as a known limitation | 06 §7, T13 |
| D27 | **External AI processing needs explicit authorization, through one boundary** (2026-12-07). Sensitivity, internal access, processing authorization and customer disclosure are separate. Three processing modes: `disabled` (default), `explicit_records`, `authorized_sources`. No mode lets the absence of a sensitivity flag authorize transmission. A credential authorizes nothing. Every item and every source it derives from must be eligible, re-checked before every attempt. Batch-level source authorization with more restrictive overrides. Known customer identifiers pseudonymized by default, not anonymized. Single-administrator operation by default with optional dual approval. No DLP, policy engine or local classifier | 12 |
| D28 | **Hands-on C1 acceptance is replaced by an agent-run assessment on synthetic data** (product owner, 2027-01-01). The implementing agent assesses whether AI drafting and AI population of the corpus do a good job on synthetic data and iterates where they do not. Such an assessment is evidence, not independent verification (D19 stands), and it does not open the production-readiness gate (§5). The C1 exit decision stays with the product owner (09 C1) |
| D29 | **Product experience initiative X1–X7** (product owner, 2027-01-01). The plan, acceptance criteria and the words shown on screen are in 15. Internal names do not change. AI may propose and classify; approval for accuracy and for sharing stay two separate human decisions | 15 |
| D30 | **AI is set up by purpose, and spending belongs to the provider's console** (from the product owner's brief, 2027-01-01). Turning a purpose on (*answer questionnaires*, *build the answer library*) pins one connection, authorizes one workload and records a **standing authorization** for the kinds of data that purpose reads, now and later, in one confirmed policy version. It fills in only where nothing narrower was decided: revocations, holds, restrictions, sensitivity and narrower authorizations still win, and only approved wording in force is covered. **Disclosure approval does not authorize AI** (changed after the final review, 2027-01-02): the policy states which classes of approved statements are left out (*internal* always by default, *under NDA* with one checkbox), restricted and undecided statements are never covered, and single statements can be stopped or allowed. No spending limit has to be set: the deployment's ceiling is the limit, and a workspace limit above it is refused instead of silently capped. This replaces the $0 default of M5; what makes a paid request possible is the confirmed purpose | 12 §2.1, 14 §4 |
| D31 | **A file can be left out of an import, reversibly** (from the product owner's brief, 2027-01-01). Only files that gave no answers; the reason is required, the original and the audit trail are kept, and bringing a file back reads it again. The same file in a later import is a duplicate of the one left out, so the decision is not asked for twice. A file the product cannot read (PDF, Word, Excel) is a limit, not a task, and never counts as needing a person. Customers are taken from file names only when a person accepts the suggestion | 03, 15 |
| D32 | **Past answers become decisions, one per question** (from the product owner's brief, 2027-01-01). One action builds the answer library with or without AI. Rules split, count and keep restricted wording back; a model then groups what is left into questions and the distinct claims made about them. It may merge, word and suggest; every result is checked against its sources and stays an open suggestion, so a model never approves, discards or picks between claims. Claims that differ in number, strength, subject, time or responsibility stay separate. What a person decided is matched by wording and not asked again. The results of reading are kept, so a rerun sends only what is new. Different answers to one question are one decision even where no rule can say that they disagree; nothing is picked, and the page says they may not all be true | 13, 15, evidence X4, X8 |

### 3.2 Recommended defaults still awaiting a policy owner

These have working defaults so that development can proceed. They are flagged because they are organizational policy, not product design.

| ID | Question | Working default |
|---|---|---|
| R1 | Who may give an *authorized acknowledgment* for potentially executable export content | `approver` or `admin` role, with a recorded reason |
| R2 | Commitment and sensitive-topic lexicons for risk flags | Generic linguistic markers only ("we will", "within N days", tool and version patterns). Organization-specific terms are added by the organization; this package invents none |

### 3.2a Decisions made without explicit guidance during the M1 review fixes

Reversible defaults chosen while fixing the independent review findings (docs/evidence/M1-review.md):

| ID | Decision | Why |
|---|---|---|
| G1 | A restore **suspends sign-in for everyone** (recorded per person as `person.login_suspended_by_restore`) and revokes all sessions. `python -m sqp reset-admin --email <admin>` restores one administrator with a temporary password; that administrator re-enables people after review | The backup cannot know about deactivations or password changes made after it; failing closed is the only safe default (F3) |
| G2 | `reset-admin` is an operator-only CLI. `--grant-admin` works only when no active administrator can sign in | Break-glass recovery without a standing backdoor (F9) |
| G3 | Granting a person additional roles signs them out (new session required); changing one's own password replaces the current session too | T12 session rotation (F7) |
| G4 | The OpenAPI schema is not served; only `APIRoute` may serve `/api` | Fail-closed authorization walk; no schema disclosure (F10) |
| G5 | The app refuses to start with `SQP_FORWARDED_ALLOW_IPS='*'` | Trusting every forwarder lets clients pick their source address (F4) |
| G6 | A job that stalls 3 times is marked failed instead of retried | Prevents endless retry of a job that kills its worker (F16) |

### 3.2b Decisions made without explicit guidance during M4

These are reversible defaults recorded for the product owner's review (`13-knowledge-lifecycle.md`; `docs/evidence/M4.md`).

| ID | Decision | Why |
|---|---|---|
| K1 | Accuracy approvals carry to a revision that changed only disclosure fields. Each carried row names its origin | D7 says material edits invalidate the *affected* approvals; a disclosure-only edit does not affect accuracy |
| K2 | Applicability has a fourth value, `customer_specific`, compared on a normalized customer key | A case answer is customer-specific until someone says otherwise; "scoped" does not express a customer |
| K3 | A never-verified item is not eligible and has its own freshness state | Missing freshness information never implies currency |
| K4 | A rejection by one approver does not cancel another person's approval. The item becomes `rejected` only when no revision is approved | An approved revision stays in force until replaced or suspended |
| K5 | A confirmed contradiction blocks **both** items wherever their approved scopes overlap. Unknown applicability overlaps everything | Neither statement can be trusted for that scope until a person resolves it |
| K6 | Reactivation restarts on a fresh copy of the latest revision, so no earlier approval counts | Approvals belong to revisions; retirement withdraws them |
| K7 | Only actual accuracy confirmation verifies. An approval of a pending revision or a carried approval does not, and nor do schedule changes on a stale item | Freshness must reflect a human check of the statement in force |
| K8 | `update_existing` refuses when the item changed since it was picked or already has a pending revision. It never inherits applicability or disclosure, and a restricted item stays restricted | One questionnaire's answer says nothing about where else it applies |
| K9 | Restricted material is consolidated only into a restricted item | Consolidation copies provenance |
| K10 | An item whose latest or approved revision is restricted is invisible without restricted access, including in retrieval | One rule for corpus and answering; existence is not disclosed |
| K11 | A citation stays on later answer versions only while its statement is still present word for word | The citation must describe the text actually sent |
| K12 | "Related items" is deterministic word overlap, labelled heuristic. Nothing merges automatically | No embeddings or AI in M4 |
| K13 | Separation of duties is off by default and can be turned on globally or per disclosure class | Small teams; the setting exists for organizations that need it |
| K14 | Reverification flags are opened by people only in M4 | Automatic triggers need M5/M6 signals (new answers, SME corrections); review expiry is derived staleness |

### 3.3 Retention defaults (D11)

| Data class | Default | Deletion behavior |
|---|---|---|
| Original historical questionnaire files | 24 months | Blob deleted. The `documents` row becomes a tombstone (display ID, SHA-256, size, deletion time and reason). The filename is cleared, because filenames often contain customer names |
| Extracted content of those files (source records, historical answer text, search vectors, embeddings) | Follows its source document | Deleted with the document, in the same job. Historical answers become tombstones (`HIST-n`, record hash, "source deleted") |
| Live questionnaire records (submitted questionnaires, approved answers, exports) | **Separately configurable**, with no default deletion | Contractual, legal and organizational requirements apply. An export blob follows its questionnaire |
| Approved knowledge and its revision history | **Separately configurable**, with no default deletion | Knowledge statements are independent content. When a source is deleted, provenance keeps the source's display ID, hash and deletion status; the deleted text is never copied into knowledge |
| SME communications (messages, interpretations) | 24 months | Message bodies deleted; tombstones keep IDs, timestamps and status, so SME latency and iteration metrics stay countable until event retention ends |
| Detailed operational events | 24 months | Deleted after the window. Metric snapshots computed earlier are kept as **aggregates without identifying payloads**, and are marked "underlying events expired" so drill-down states that the detail is gone |
| Security audit records (auth, authz denials, approvals, retention runs, integration changes) | **Separately configurable** (no default; organization decides) | Stored as events of an audit category with their own retention setting |
| Debug AI logs (prompt and completion text) | Disabled; 7 days when explicitly enabled | Purged by the retention job |
| Caches (evaluation response cache, demo only; computed search columns) | Follow their source | Deleted with the source row; the evaluation cache never exists in production |
| Backups | Rotation window documented in the backup procedure | Deleted content survives in backups until rotation. **Restoring a backup must re-apply the deletion log** (tombstones newer than the backup) before the system is reopened. The restore procedure covers this |

## 4. Remaining material inconsistencies

None of these needed organizational requirements to be invented.

| Topic | Tension | Resolution |
|---|---|---|
| Recurrence vs low-frequency, high-risk information | The threshold could hide rare but important statements | Recurrence only drives automatic recommendations. Other routes: explicit promotion (operator-selected; foundational, commercial, contractual, high-risk), live demand, and a bounded, filterable **Attention** lane for rare risk-flagged statements (commitments, conflicts with approved knowledge). The Attention lane is a list, not a task queue (02 §5 step 7) |
| Contradictions across all records vs reviewer load | Detecting conflicts among singletons could flood the review queue | Detection runs over everything. Only conflicts touching approved knowledge, an open proposal, a commitment flag or live demand enter the queue. The others appear as badges on history search results and in Health metric H4b |
| "Accept the existing response" vs "imported answers are not approved" | Operators need a fast way to keep a correct prefilled answer | Keeping it is an explicit approval in our workflow, creating an approved version with identical text. A value equal to the original is not rewritten, so its bytes stay identical (11 §4.6, §5.2) |
| Working exports vs safety | Working exports may reach customers | They follow the same safety, internal-metadata and approval checks as completed exports; only completeness is relaxed |
| Material edits vs low approval friction (D7) | Re-approval after every edit is friction | Only *material* changes invalidate approvals: statement text, assertion kind, scope, applicability, disclosure class, NDA authorization or limitations. Owner, maintenance, tags and review interval do not. For answers, any text or choice change creates a new version that needs approval, because answers are customer-facing text |
| Event retention (24 months) vs reproducible metrics | Recomputation needs the events | Snapshots store the computed numerator, denominator and watermark. After events expire, the snapshot stays valid but is marked non-recomputable and non-drillable |
| Retention defaults vs approval history | Approval records are audit evidence | Approval records are part of knowledge and questionnaire history, which have separately configurable retention (no default deletion) |

## 5. Production-readiness gate

Real organizational questionnaire data must not be introduced until **every** item below is Independently verified. Until then, a production-mode deployment using local authentication shows an admin-visible notice: "Local authentication — not approved for real organizational data".

| # | Requirement | Depends on |
|---|---|---|
| P1 | OIDC with organizational MFA; local password login disabled or limited to break-glass accounts | O1 |
| P2 | The authorization matrix and every security invariant (05 §6) passing; independent review of authorization | M9 |
| P3 | TLS everywhere; secure cookie settings verified behind the production proxy | O2 |
| P4 | Secrets management for `SECRET_KEY` and `ENCRYPTION_KEY`, with rotation | O2 |
| P5 | Tested backup and restore (including the deletion-log replay) and configured retention | O2 |
| P6 | Processing policy reviewed (mode, destinations, workloads, sources), or processing `disabled` (12) | O3 |
| P7 | Dependency and container vulnerability scanning; patch process | M9 |
| P8 | Audit-record retention set, and a review procedure | O6 |

### 5.1 Open items needing organizational input

| ID | Question | Needed by |
|---|---|---|
| O1 | Production identity provider and MFA approach | Gate P1 (not needed for synthetic development) |
| O2 | Production hosting, TLS termination, backup storage and secrets management | Gate P3–P5 |
| O3 | Which external AI destinations, if any, are authorized for production data, for which purposes, under which retention terms | Gate P6 |
| O4 | Slack workspace, app ownership, installing admin | M6 live connection (the adapter is built and tested with recorded fixtures) |
| O5 | ~~An acceptable local embedding model (licence, image size), if semantic retrieval passes evaluation.~~ **Decided 2027-01-01 by the product owner:** `BAAI/bge-small-en-v1.5` in the quantized ONNX export `Qdrant/bge-small-en-v1.5-onnx-Q` at a pinned revision (MIT licence, 384 dimensions, CPU; 66 MB model, about 210 MB of packages). Fetched at image build with SHA-256 checks; the application downloads nothing | Closed |
| O6 | Retention for security audit records, live questionnaire records and knowledge history | Gate P8 |

## 6. Preservation record

| Item | Value |
|---|---|
| M0 planning package | Commit `68dbcfa`, branch `claude/amazing-davinci-7j8tr9`, pushed to `github.com/blueskynoise/security-questionnaire-platform` and verified with `git ls-remote` |
| Decision reconciliation | Commit `eaaa23c` |
| M1 job queue spike and ADR 0001 | Commit `3af4985` |
| M1 backend foundation | Commit `6a9f577` |
| M1 frontend shell and design system | Commit `92a15dc` |
| M1 deployment, CI, backup/restore, evidence | Commit `f53cf47`, plus this record update. Every push is verified with `git ls-remote` |
| M1 independent review and fixes | See docs/evidence/M1-review.md and the commit that adds it |

## 7. Open risks

| Risk | Mitigation |
|---|---|
| Structure detection fails on unusual layouts, so mapping work is heavy | Mapping templates reused by fingerprint; mapping correction is fast and keyboard driven; measure template reuse (F3) and manual mapping (F4) |
| Normalization loses distinctions (scope, timing, coverage, enforcement, commitments) or fragments equivalent statements | Hard feature constraints; regression ladders; evaluation measures **both** false merges and unnecessary fragmentation (08 §4); merges are proposals only |
| Validators miss important problems, or create alert fatigue | Per-category evaluation (D20, 08 §6): detection rate, precision, false-positive rate, severity of misses, review items created. Only deterministic hard failures block; advisory flags never create tasks |
| SMEs ignore Slack requests | Native inbox; grouping reduces volume; S4 and S8 make friction visible |
| Synthetic evaluation flatters the design because the generator and the system share assumptions | Generator distortions are written independently of the normalizer lexicons; labels are human-reviewed; limitations stated |
