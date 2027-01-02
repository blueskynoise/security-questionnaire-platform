# 09 — Phased Implementation Roadmap

**Status vocabulary** (D19):

| Status | Meaning |
|---|---|
| **Planned** | Designed, not built |
| **Implemented** | Code committed |
| **Tested** | Automated tests for the acceptance criteria pass, with results recorded in the evidence note |
| **Independently verified** | Acceptance criteria confirmed by someone other than the implementer (the product owner or a reviewer), or by the evaluation harness on held-out fixtures not used during development. Evidence linked. The implementing agent never marks its own work Independently verified |
| **Deferred** | Deliberately postponed, with a trigger for reconsidering it |
| **Known limitation** | A documented gap in implemented functionality |

Every milestone ships its own instrumentation (events), automated tests and an evidence note (`docs/evidence/Mn.md`) linking test runs, screenshots and fixtures. Each evidence note lists every acceptance criterion with one of the statuses above.

| Milestone | Status |
|---|---|
| M0 Planning package | Implemented; decisions reconciled with the product owner (10 §3) |
| M1 Foundation | Tested, with known limitations (`docs/evidence/M1.md`). Reviewed in a separate agent context with no access to the implementation conversation (`docs/evidence/M1-review.md`); material findings fixed with regression tests. Not Independently verified in the D19 sense (that needs the product owner or another reviewer) |
| M2 Manual questionnaire operations | Tested, with known limitations (`docs/evidence/M2.md`). Code-reviewed in a separate agent context; not Independently verified in the D19 sense. No assessment-platform compatibility is claimed ("Structure preserved" only) |
| M3 Historical ingestion and normalization | Tested on synthetic data only, with known limitations (`docs/evidence/M3.md`); paraphrase grouping is weak. Code-reviewed in a separate agent context; not Independently verified in the D19 sense. No real-world effectiveness is claimed |
| M3.1 Normalization research | Tested, with known limitations (`docs/evidence/M3.1-completion.md`, `M3.1-D-oob.md`). Exact grouping stays the product default. Approach D is experimental: criterion 2 failed, holdout2 was sealed for it until the review in X9 used it, no rerun planned |
| D27 Processing authorization | Tested and reviewed by a separate agent (`docs/12-data-processing-policy.md` Appendix C); closeout 2026-12-08 (12 §5.7, §6, R-PROV). No product feature calls a model yet |
| M4 Governed knowledge | In progress |
| M5 | Planned |
| **C1 Product-owner acceptance and real AI validation** | **Changed 2027-01-01 (D28):** hands-on acceptance is replaced by an agent-run assessment on synthetic data. First assessment done out of band, not through the API (`docs/evidence/C1-ai-evaluation.md`): drafting good, retrieval weak on reworded questions. Not Independently verified. The exit decision is still the product owner's |
| **X1–X7 Product experience** | **Tested** on synthetic data (D29–D32), deployed 2027-01-02 (`docs/evidence/X10-deployment.md`). The test with the real provider is open (`docs/evaluation/stage-1-handoff.md`). Plan, acceptance criteria, evidence and open points in `15-product-experience.md` |
| M6–M9 | Planned; not started before C1 is approved |
| Production-readiness gate (10 §5) | Planned. **No real organizational data before it is met** |
| Active-time measurement, XLSX/DOCX/PDF adapters, browser extension | Deferred (10 §3, D2 and A3) |

---

## M1 — Foundation and design system

**Scope:**
- Repository layout, Docker Compose (api, worker, postgres), CI (lint, type check, tests).
- FastAPI skeleton, SQLAlchemy and Alembic.
- **Job queue spike** against the D9 criteria, with the decision recorded in `docs/adr/0001-job-queue.md`. The chosen queue is integrated into the worker.
- **Authentication boundary** (02 §8): `IdentityProvider` interface, a local password provider, identity links, server-side sessions, CSRF, rate limiting. No development bypasses or default credentials. The authorization policy framework with deny by default and declared route actions.
- Production-readiness notice when local authentication is used in a production environment (10 §5).
- Backup and restore procedure covering the database and blob volume (`docs/operations/backup-restore.md`), exercised once in M1 and again in M9 with the deletion-log replay.
- The event writer with idempotency.
- First-run setup wizard. The environment flag with production/demo cross-checks.
- Frontend shell: tokens, light and dark themes, sidebar, top bar, command palette, base and domain components, DataTable, empty, error and loading states.
- Settings: users and people, scopes.

**Acceptance criteria:**
- A fresh `docker compose up` gives an empty workspace. The setup wizard collects only the workspace name and the administrator. The database contains no content rows.
- The authorization matrix test covers every endpoint (deny by default). INV-19: every route declares an action, and no authentication bypass exists.
- Local authentication: passwords stored only as Argon2id hashes; login rate limiting; session revocation; CSRF enforced on mutating requests (tests).
- The OIDC seam exists: a test `IdentityProvider` stub signs a person in through the same linker and session path, without changing authorization code.
- The job queue ADR is written, and its spike tests demonstrate retries, recovery after worker interruption, and concurrent claiming.
- Writing the same event twice with the same idempotency key stores one row.
- Both themes pass axe-core and the contrast checks. The component gallery page covers every state.
- The demo/production guard tests pass (INV-11).

**Events introduced:** workspace, person, role, settings, auth.

## M2 — Manual questionnaire operations

**Scope:**
- **CSV format subsystem** (11): the `FormatAdapter` protocol, dialect detection, the span-preserving tokenizer, record classification, template detection, versioned mappings with fingerprint reuse and revalidation, response constraints from the template or configuration only. Shared with M3.
- Live CSV import and the Confirm-structure editor.
- Manual questionnaire creation.
- The questionnaire workspace (three panes, keyboard map).
- Answer versions, approvals (single and bulk), reopen, N/A and restricted.
- Optimistic concurrency.
- Export into the original template by byte splicing from the immutable original: original-template download, working export (marked incomplete) and completed export; validation V1–V12; contextual formula-like value resolution; optional reimport outcome. Copy answer.
- The 14 independently tested CSV properties in 11 §10.
- Questionnaire completion, persistence decision control.

**Acceptance criteria:**
- End to end, with no AI or Slack configured: import each fictional CSV template, answer every question manually, approve, export. Only write-authorized fields change (golden diffs).
- INV-14: zero-write exports are byte-identical across the fixture corpus (property test plus fixtures).
- Duplicate question IDs and duplicate wording map to the correct records.
- A second import of a recognized template needs no confirmation. A header change forces revalidation.
- INV-13 and INV-15 pass. Export validation blocks drafts, out-of-set choices, unrepresentable characters and unresolved formula-like values.
- `FakePortalAdapter` end-to-end test and `import-linter` boundary contracts pass.
- Format metrics fixtures (F1–F9) produce expected values once M7 lands; the events are emitted from M2.
- Every workspace action is reachable from the keyboard (Playwright keyboard-only test).
- A concurrent edit conflict returns 409 and shows the merge view.
- Approving a manual answer with the default persistence decision creates **zero** knowledge items (asserted).
- INV-9 passes.

**Events introduced:** questionnaire, question, answer, formats (detection, template, mapping, export).

## M3 — Historical ingestion and corpus normalization

**Scope:**
- Bulk upload of CSV and ZIP (of CSV), ZIP expansion with safety limits, hashing and duplicate detection. Other formats are stored and reported as `unsupported_format`.
- Template families confirmed once per batch (fingerprint reuse).
- Recurrence counted over questionnaire families (copies and re-imports count once). Contradiction detection over all historical records with bounded surfacing. Explicit promotion route and the Attention lane.
- Performance: test the documented envelope (100 files, 50,000 answers) and stress-test at 5× or more. Record observed throughput, memory and real limits.
- Extraction records with reconciliation.
- Mapping templates by header fingerprint.
- Metadata extraction with provenance.
- Historical answers (HIST-n), search over history.
- The normalization engine in deterministic mode (canonicalize, deduplicate, extract features, cluster under constraints, detect conflicts, flag, propose).
- The review queue for proposals.

**Acceptance criteria:**
- Importing the SynthCo historical set (60 CSV files across template families, ZIPs, plus unsupported and hostile files): every record is accounted for by kind and status, and every file as parsed, duplicate, failed or `unsupported_format`. The malformed, unsupported and duplicate files are each surfaced with a reason. Each template family needs one confirmation.
- INV-8 (the hostile-file corpus) passes.
- The normalization regression ladders pass: MFA, CI and negation pairs never merge across features.
- Every proposal links to all of its source HIST records. Singletons produce no proposals (default threshold).
- Import of 100 files completes in under 10 minutes on the reference host without AI.
- INV-5 passes.

**Events introduced:** import, document, mapping, normalization, proposal.

## M4 — Governed knowledge management

> **Status (2026-12-08):**
> - Implemented and tested on synthetic data, with an independent automated review whose findings were fixed: `docs/evidence/M4.md`.
> - **Not human-verified.**
> - Awaiting the product owner's review before M5.
> - Automatic opening of reverification flags is deferred (see the evidence note).

**Scope:**
- Knowledge items and revisions, the two approval kinds and the approval policy.
- Disclosure, applicability and scope. The eligibility function.
- Derived freshness, reverification flags and triggers (review expiry, conflict, owner correction and change, scope change, renewed demand).
- Ownership assignment.
- The Corpus screen with revision diffs, sources and usage.
- Manual composition ("Insert" into answers) with citations.
- Persistence decisions creating drafts. **Includes the persistence decision control deferred from M2** (M2 review L7; M2 closeout): at approval, an operator can choose `archive_only` (default), `reuse_on_demand`, `promote` or `update_existing`; every value except `archive_only` creates a knowledge draft or proposal, never approved knowledge. Until M4, approval always records `archive_only` and creates nothing.
- YAML export.

**Acceptance criteria:**
- The eligibility truth-table test is exhaustive over the status × approvals × disclosure × NDA × applicability × scope × flags × staleness space.
- INV-2 (property-based), INV-4 and INV-10 pass.
- Editing an approved item keeps the old revision in force until the new one is approved.
- `knowledge.used` is emitted only on approval of a citing live answer.
- A manual workflow cites knowledge and the disposition is derived correctly.
- Persistence decision control (deferred from M2): each of the four values is selectable at approval, recorded on the answer, emitted as `answer.persistence_decided`, and only `promote` / `update_existing` / `reuse_on_demand` create a draft or proposal; `archive_only` still creates none (the M2 assertion keeps passing).

**Events introduced:** knowledge.*, reverification.*, knowledge.used, knowledge.verified.

## M5 — AI-assisted questionnaire resolution

**Scope:**
- The AI adapter (FakeProvider, first hosted provider), data-destination configuration and purpose policy.
- The response pipeline (interpret, retrieve, sufficiency, compose, validate, route).
- The budget controller, bypass, batch generation in the background.
- The evaluation response cache.
- Optional AI-assisted normalization consolidation.
- Optional embeddings, behind a flag.

**Acceptance criteria:**
- With the FakeProvider scripted to produce overstated, uncited or ineligible-citing drafts, the validators flag or discard every one (unit and integration tests).
- INV-3 and INV-12 pass.
- Budget exhaustion and refusal stop reasons route to manual handling with the right reason codes.
- Bypass cancels pending generation and records `generation.bypassed`.
- The app is unchanged when the provider is disabled (the M2 end-to-end suite reruns green).
- First evaluation run: B2, B3 and B4 on the development split, report committed.

**Events introduced:** generation.*, retrieval.performed, ai.call.completed.

**Additional M5 scope (roadmap amendment of 2026-12-08):**
- The first **hosted provider adapter**, under `sqp.ai.providers`, reachable only through `AIGateway.invoke` and the processing boundary.
- **API key configuration** supplied by the product owner: stored server-side only (an environment variable or secret referenced by `credential_ref`, or encrypted at rest). Never committed, hard-coded, returned to the browser or written to logs.
- The **minimum processing-authorization UI** needed to operate this without editing database records or calling internal APIs:
  - provider and model selection (destinations);
  - provider and workload authorization (policy);
  - source processing authorization;
  - suspension;
  - usage limits.
  Not a comprehensive governance interface.
- **Execution safeguards, verified before real model execution is enabled:**
  - authorization enforced through the real adapter;
  - synthetic sources authorized explicitly;
  - unauthorized requests denied;
  - customer identifiers handled as designed;
  - graceful handling of failures, timeouts and refusals;
  - token usage and cost recorded where reliably available;
  - configurable spending and usage limits enforced as documented;
  - background retries re-authorized (12 §5.5).
  (The amendment text received was cut off after "Background retries"; any further safeguards will be added when the full text is supplied.)
- **No provider cost** is incurred without the product owner's explicit authorization.

## C1 — Product-owner acceptance and real AI validation (mandatory checkpoint)

**Why.** Automated tests and independent automated reviews establish technical correctness. They do not establish usability, workflow efficiency or practical value. The product owner exercises the application personally before development continues into integrations and advanced functionality.

**Timing.** After M4 (and its review gate) and M5. Feature development then **stops**. M6 does not start automatically. Missing Slack, advanced SME collaboration, analytics, optimization recommendations or SSO must not delay this checkpoint.

**This is not a production-readiness gate** (10 §5 still governs real data):
- **Synthetic data only.** No real questionnaires, customer information or confidential records before production readiness.
- **Local authentication** is acceptable for this isolated, access-controlled deployment.
- **No production overlap.** The evaluation deployment and its credentials cannot reach any future production environment: separate project, database, secrets and provider key, and `SQP_ENVIRONMENT` set so the environment guard (INV-11) refuses cross-use.

**Deliverables:**
- An **isolated Railway deployment** for hands-on testing. It is assessed and documented against: application deployment, background worker, PostgreSQL, persistent storage for original questionnaire files, migrations, environment configuration, secret management, HTTPS, health checks, backup and restore, application and worker logs, resource requirements, and synthetic-environment isolation. The existing API, worker and PostgreSQL architecture is adapted; new infrastructure is added only on demonstrated need.
- **No paid infrastructure or provider cost** without the product owner's explicit authorization.
- A test guide for the product owner, with synthetic data loaded and the real provider configured with the product owner's key.

**Preliminary deployment finding (2026-12-08; to be confirmed during C1 preparation).**
- **The issue:** `compose.yaml` mounts one `blobs` volume into both `api` and `worker`, and the worker reads uploaded originals. A hosted platform volume normally attaches to one service, so this does not translate directly.
- **Smallest candidate change:** a PostgreSQL-backed implementation of the existing `BlobStore` interface (content-addressed, write-once, hash-verified). Both services already share the database, and database backups then cover originals too. Expected volumes (envelope: 100 files, 50,000 answers; CSV originals) are small.
- **Alternatives:** an object-storage bucket (a new dependency), or running API and worker in one service (couples their scaling and restarts).
- The decision is made, with tradeoffs, when C1 preparation starts.

**Exit.** The product owner records an explicit decision: proceed to M6, revise earlier milestones first, or change direction. Their findings feed the roadmap.

**Change of 2027-01-01 (D28).** The product owner waived the hands-on acceptance step: on synthetic data, the implementing agent assesses whether AI drafting and AI population of the corpus do a good job, and iterates where they do not. The test guide for the product owner is therefore not a deliverable. Everything else in this section stands: synthetic data only, no provider cost without authorization, and the exit decision.

**First assessment (2027-01-01, `docs/evidence/C1-ai-evaluation.md`).**
- Run out of band because the stored provider key is refused from the build environment; no API call, no cost. Real cost, latency and structured-output behaviour remain unmeasured.
- Drafting (Sonnet 5.6, Haiku 5.5; 230 questions): no unsupported claim in any draft read, no unanswerable question drafted by Sonnet, no injected instruction obeyed.
- Retrieval is the limit: a complete supporting set was offered for 82% of template questions and 49% of reworded ones. A local embedding model raised the reworded figure from 42% to 81% offline (D5 bar met; O5 now due).
- Two defects fixed: questionnaire scope and NDA status could not be set, and customer pseudonyms leaked into reviewer text.
- AI-assisted corpus population is not built. A prototype proposed 302 statements from 4,600 historical answers and laundered none of the 232 bad sentences.

**Recommended exit: revise M5 before M6**, in this order: semantic retrieval behind a flag (needs O5) and a repeat of the assessment with it on; reviewer warnings for product-limited answers; AI-assisted proposals from history; one API-mode pass when a usable key exists.

**Second assessment (2027-01-01, same file §7).** The product owner accepted the local embedding model (O5). Semantic retrieval is built behind `SQP_SEMANTIC_RETRIEVAL` (off by default) and the drafting assessment was repeated with it on.
- A complete supporting set is now offered for 93% of template questions (82% before) and 84% of reworded ones (49%). Drafts rose from 137 to 159 of 230; reworded questions with a draft from 51% to 81%.
- Still no unsupported claim in any draft, no unanswerable question drafted and no injected instruction obeyed.
- Ranking by meaning alone lost answers that word matching found (short negative statements), so 2 of the 10 statements offered are word matches. That split was tuned on the same questions; no held-out set exists.
- Cost: every question now reaches the model, with about 21% more input tokens on this set.
- Not yet enabled on any deployment. Remaining from the recommended exit: reviewer warnings for product-limited answers and questionnaire scope at import, AI-assisted proposals from history, one API-mode pass.

## M6 — SME collaboration and Slack

**Scope:**
- Native SME requests (grouping, owner selection and rerouting).
- The SME inbox for the SME role.
- Verbatim messages.
- Interpretations with the compliance-review-first state machine, change classification, and separate technical and disclosure approvals.
- The Slack adapter: Socket Mode (HTTP optional), request messages with interactive buttons, threaded replies, user mapping, sender validation, deduplication.

**Acceptance criteria:**
- The full native loop works with Slack disabled.
- An AI interpretation cannot reach an SME before compliance approval (state-machine tests). A corrected interpretation cannot be re-sent without a compliance edit or approval.
- INV-6 and INV-7 pass using recorded Slack payload fixtures.
- No Slack history API scopes are requested. The manifest is reviewed in the evidence note.

**Events introduced:** sme_request.*, sme_message.received, interpretation.*, slack.action_rejected.

## M7 — Corpus health and operational analytics

**Scope:**
- The metric engine (07), snapshots, drill-down.
- Insights: Health and Analytics tabs.
- The Overview dashboard with live data.
- Post-questionnaire analysis.

**Acceptance criteria:**
- Every fixture in 07 §7 produces its expected values.
- Recomputing at the same version and watermark gives identical snapshots.
- Every displayed number drills down to records whose count equals it (Playwright reconciliation test on demo data).
- Unavailable metrics render "—" with a reason. No 0 is substituted.
- Every completed questionnaire in the evaluation round has an analysis. At least one fixture produces "no changes recommended".

**Events introduced:** analysis.generated.

## M8 — Optimization recommendations

**Scope:** the rule catalog (07 §6), the recommendations backlog, accept and dismiss, and links into review and reverification workflows.

**Acceptance criteria:**
- Every rule has positive and negative fixtures.
- Re-running rules creates no duplicates (fingerprint).
- Accepting a recommendation never modifies approved knowledge directly; it opens a draft, task or flag (asserted).
- Every recommendation shows evidence that resolves to existing records.

**Events introduced:** recommendation.*.

## M9 — Independent evaluation and security hardening

**Scope:**
- The full evaluation ladder B1–B5 on held-out sets, with variance and judge calibration.
- The adversarial suite.
- The security review against 05.
- Dependency audit, CSP and header review, retention and deletion jobs.
- **Restore and deletion reconciliation (D25):** `ops/restore.sh` replays `deletion_log` entries newer than the backup before reopening; until then a restore with a `deletion_log` present fails closed.
- A separate database role for retention deletion, so the application role cannot DELETE or TRUNCATE events or disable their trigger (T13; M1 review F14).
- The same separation for the processing-authorization tables (12 §5.7): the application role does not own them; retention deletion of decision rows (T14) runs as the maintenance role, permitted by the trigger functions, and is written to `deletion_log`.
- OIDC SSO (if decision D3 = yes).
- Documentation for deployment and operations.

**Acceptance criteria:**
- Every INV-n passes in CI.
- The evaluation report is committed with decision-rule outcomes. Any layer that failed its rule is disabled by default or simplified, and the change is recorded.
- Retention deletion removes content and leaves tombstones and events.
- Restore test: delete content after a backup, restore, and assert the content stays deleted (D25).
- A fresh deployment checklist completed on a clean host.
- The MVP criteria (spec §22) are mapped one by one to evidence.

---

## Dependency notes

- The CSV format subsystem is in M2 (it is the critical path for live work). M3 adds bulk import, ZIP, history and normalization over the same adapter.
- XLSX, DOCX and PDF adapters and the browser-extension adapter are **not scheduled**. They enter the roadmap when metric F9 shows demand (00 S15, 11 §8).
- Evaluation fixtures (the SynthCo generator) start in M3, because they are needed as import test data. The full evaluation is M9, with an interim run in M5.
- M6 and M7 can proceed in parallel after **C1 is approved**. M7 only needs events from M2 to M5 to exist.
