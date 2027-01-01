# 06 — Instrumentation Strategy

Status: **Planning**. Instrumentation ships *with* each workflow (see roadmap). It is never a retrofit.

## 1. Principles

1. **Events are side effects of normal work.** Users never classify, time or report anything.
2. **Same transaction.** A state change and its event commit together or not at all.
3. **IDs, not content.** Payloads reference records by ID and carry computed values, not customer text. This keeps events safe to retain after content is deleted (T14).
4. **Origin is always explicit:** `live`, `historical_import` or `system`. Synthetic data lives in a different deployment, so it never appears here (00 S3).
5. **Unknown is a valid value.** When a reason can't be derived it is recorded as `unknown`, never guessed.
6. **Versioned schemas.** Each event type has a `schema_version`. Consumers handle every version they know about, so old events remain interpretable.

## 2. Envelope

```
events
  id               uuid v7 (time-ordered)
  type             text      e.g. "answer.approved"
  schema_version   int
  occurred_at      timestamptz   (when it happened; for imports, source date if known else null in payload)
  recorded_at      timestamptz   (server clock at commit)
  origin           enum(live, historical_import, system)
  actor_type       enum(user, sme, system, ai, slack)
  actor_id         uuid null
  subject_type     text      e.g. "question"
  subject_id       uuid
  correlation_id   uuid null  (questionnaire_id, sme_request_id, import_batch_id or normalization_run_id)
  causation_id     uuid null  (event that caused this one, e.g. a job completion caused by a request)
  idempotency_key  text unique
  payload          jsonb
```

**Idempotency keys** are derived deterministically, for example `answer.approved:{answer_version_id}:{approval_id}` or `slack.action:{action_ts}:{user}`. Replays fail the unique constraint and are dropped silently. INV-7 tests this.

## 3. Event catalog (initial)

Payload fields are abbreviated.

| Workflow | Events |
|---|---|
| Workspace and users | `workspace.created`, `person.created`, `role.granted`, `integration.enabled` (kind, purposes, destination), `integration.disabled`, `settings.changed` (keys), `branding.changed` (paths: which parts changed, not their values) |
| Formats | `format.detected` (adapter, profile, confidence), `document.unsupported_format` (detected type, origin), `template.recognized` (template_id, mapping_version) or `template.unrecognized`, `template.revalidation_required` (header diff summary), `mapping.confirmed` (version, roles auto-accepted vs corrected), `export.validated` (kind, checks run, failures by check id), `export.generated` (kind, writes, structural extensions, byte_identical, duration_ms), `export.reimport_outcome_recorded` (outcome, export kind, template; optional — F8 counts completed exports only) |
| Ingestion | `import.batch_created`, `document.uploaded` (sha256, size, duplicate_of?), `document.parsed` (adapter, records by status), `document.failed` (reason_code), `mapping.applied` (template_id, reused), `import.batch_completed` (reconciled counts) |
| Historical import and normalization (M3, as built; origin `historical_import`; job steps have actor type `system`) | `history.batch_created`; `document.uploaded` (sha256, size_bytes, duplicate_of, from_archive); `history.document_processed` (state, duration_ms, detected_type); `history.document_retried`; `document.parsed` (adapter, records_by_kind, records_by_status, questions, answers, warnings, mapping_reused); `questionnaire.created` (origin historical, source historical_import, document_id, question_count, answer_count); `history.batch_settled` (status, file_states); `normalization.run_requested` (config); `normalization.run_completed` (records, claims, clusters, proposals_created, attention_created, conflicts_recorded, engine_ms, …); `normalization.run_failed` (error_type); audit category: `candidate.decided` (decision, previous, route, bulk, edited, sources, flags), `candidate.split` (into, moved, remaining), `candidate.merged` (from, differences, sources), `candidate.promoted` (category, hist_id); M3.1, audit category: `history.restriction_marked` (candidates_restricted), `history.restriction_cleared` (cleared_flags), `candidate.restriction_marked` (reason_given, answers_restricted), `candidate.restriction_cleared` (cleared_flags, answers_cleared, answers_still_unclassified); reasons are stored in the restriction row's append-only `log`, not in event payloads, because they may describe restricted content; `normalization.run_completed` adds `answers_classified` (answers whose content or classifier version changed). Historical events never count toward live workflow metrics. |
| Questionnaire | `questionnaire.created` (origin, source), `question.added` (is_follow_up), `question.assigned`, `questionnaire.completed`, `questionnaire.reopened`, `questionnaire.exported` (format) |
| Answering | `answer.version_created` (origin, parent, citation_ids, edit_distance_from_parent, from_ai_draft_version?), `answer.approved` (bulk, first_pass: bool), `answer.rejected` (reason_code?), `answer.reopened`, `question.marked_na`, `question.marked_restricted`, `answer.persistence_decided` (decision) |
| Generation | `generation.requested` (scope: question or batch), `generation.stage_completed` (stage, latency_ms, model_calls), `retrieval.performed` (candidate ids+scores, eligible ids, ineligible ids+reasons, reformulated: bool), `generation.completed` (sufficiency, validator_flags, disposition_suggested, reason_codes), `generation.discarded` (hard_failure codes), `generation.bypassed`, `generation.budget_exhausted` |
| AI calls | `ai.call.completed` (purpose, provider, model, prompt_version, latency_ms, tokens_in/out, record_ids, outcome: ok, refusal, max_tokens or error) |
| Knowledge | `knowledge.item_created` (from: proposal, answer or manual), `knowledge.revision_created`, `knowledge.approval_recorded` (kind, decision), `knowledge.status_changed`, `knowledge.maintenance_changed`, `knowledge.owner_changed`, `knowledge.used` (answer_version_id, question_id: emitted when a live answer citing it is **approved**, not on retrieval) |
| Knowledge (M4, as built) | Adds `knowledge.revision_approved` (revision, previous revision), `knowledge.verified` (basis: approval, reconfirmation, reinstatement or flag resolution), `knowledge.reactivated`, `knowledge.review_interval_changed`, `knowledge.topic_changed`, `knowledge.consolidated` (folded ids, count), `knowledge.relation_recorded` and `knowledge.relation_withdrawn` (kind), `knowledge.disclosure_granted` and `knowledge.disclosure_grant_revoked`, `knowledge.update_proposed` (answer version, revision created). `knowledge.approval_recorded` carries `carried`. `answer.approved` carries the derived `disposition`. No knowledge event contains statement text (tested). See `13-knowledge-lifecycle.md` §9. |
| Freshness | `reverification.opened` (trigger), `reverification.resolved` (resolution), `knowledge.verified` (basis: approval, SME confirmation or flag resolution) |
| Normalization | `normalization.run_completed` (mode, counts), `proposal.decided` (decision, edited: bool) |
| SME | `sme_request.created` (question_ids, channel), `sme_request.sent`, `sme_message.received` (channel), `sme_request.rerouted` (from, to), `interpretation.created` (origin), `interpretation.compliance_reviewed` (decision), `interpretation.sent`, `interpretation.sme_responded` (status), `interpretation.change_classified` (class, by: auto or user), `sme_request.closed` |
| Insights | `analysis.generated` (questionnaire_id), `recommendation.created` (rule_id, version, fingerprint), `recommendation.decided` (decision) |
| Security | `auth.login_succeeded` and `auth.login_failed` (no password data), `authz.denied`, `slack.action_rejected` (reason), `retention.run_completed` (counts) |

## 4. Evidence levels and automatically derived classifications

Every metric, analysis line and recommendation carries an **evidence level** (D18):

| Level | Meaning | Examples |
|---|---|---|
| **Observed** | A fact recorded directly by the system | An answer was edited; an SME responded after 2 days; a draft cited KN-0007 |
| **Inferred** | A conclusion derived by rules or models, not confirmed by a person. AI-derived ones are labeled **inferred (AI)** | "The edit corrected an overstatement"; "this was a retrieval failure"; an interpretation change auto-classified as substantive |
| **Validated** | Confirmed by an authorized person, or by the evaluation harness against ground truth | A reviewer selected "factual correction" on a rejection; an SME marked an interpretation inaccurate |

Inferred results are never presented as deterministic telemetry. Optional AI classification of operational friction may be added later; it is labeled *inferred (AI)*, it never blocks anything, and it never asks anyone for confirmation as a required step. **No mandatory intervention classification exists.** Unknown is an acceptable value.

The classifications below are computed automatically:

| Classification | Derivation | Evidence level | When it can't be derived |
|---|---|---|---|
| Disposition | From citations, choice and SME links (PRD §5) | Observed | `unresolved` until approval |
| First-pass acceptance | The approved version is the first AI draft version, unedited (normalized text equality) | Observed | — |
| Edit magnitude | Normalized token-level edit distance between the AI draft and the approved text, bucketed: none, minor (<10%), moderate, replaced (>60%) | Observed (the *meaning* of an edit is not inferred from its size) | — |
| Retrieval miss | The approved answer cites a revision that was eligible at generation time but absent from `retrieval.performed` candidates | Observed | No generation ran → not applicable |
| Interpretation change class | `stylistic` if the token edit distance is below the threshold and the extracted assertion features (modality, quantifier, commitment, numbers) are unchanged; otherwise `substantive`. The user can override with one click | Inferred; validated when overridden or confirmed by a user | Ambiguous → `unknown` (no prompt to the user) |
| Owner routing error | Request rerouted, or the SME responded `wrong_owner` | Observed | — |
| Failure type in analysis | See `07-metric-definitions.md` §5 | Inferred | `unknown` |

## 5. Time measurements (elapsed only)

Every duration is computed from event timestamps and **labeled as elapsed time**. None represents labor.

| Measurement | Start event | End event |
|---|---|---|
| Questionnaire turnaround | `questionnaire.created`, or `received_at` if provided (labeled) | `questionnaire.completed` (the first one; reopen and complete again reported separately) |
| AI execution time | `generation.requested` | `generation.completed` or `generation.discarded` |
| Queue duration | Job enqueue | Job start (from the job table) |
| SME initial response latency | `sme_request.sent` | First `sme_message.received` from the addressee |
| Interpretation approval latency | `interpretation.sent` | `interpretation.sme_responded` |
| Consultation turnaround | `sme_request.created` | `sme_request.closed` |
| Knowledge review latency | `knowledge.revision_created` (or `proposal` creation) | Final approval or decision |
| Import processing duration (system) | `document.uploaded` | `document.parsed` or `document.failed` (excludes time waiting for mapping confirmation, reported separately) |
| Export processing duration (system) | Export requested | `export.generated` |

Medians and p90 are reported, not means. Calendar time is not adjusted for business hours, and the UI says so.

## 6. Active-time measurement: excluded from the MVP

Decision D2: **not built, not reported, and no implementation effort allocated.** The protocol below is kept only as a deferred consideration. If it is ever reconsidered with new evidence, it must pass before any figure is shown.

- **Signals** (bounded): page visibility, window focus, idle state (no input events for 60 s; only the *presence* of input is recorded, never its content), current workflow context (route and entity ID), and a heartbeat every 30 s.
- **Never captured:** keystrokes, text, clipboard, screenshots, other applications or tabs outside the app.
- **Cross-tab deduplication:** one attribution lease per user, held by the focused tab through a BroadcastChannel, and verified server-side by a lease with a monotonic sequence.
- **Crashes and disconnects:** credit at most one heartbeat interval after the last heartbeat. No back-filling.
- **Validation:** 20 or more controlled sessions with a scripted mix of activities and an independent observer's timing.
  - Acceptance: median absolute error ≤10% per session and ≤15% at p90, with no systematic bias above 5%.
  - If it fails, the metric stays omitted.
- **Display:** always labeled "approximate active time in this application". It never feeds time-saved calculations.

## 7. Retention and minimization of telemetry

- Event payloads carry IDs and computed values only. Customer names, question text, answer text and SME text never appear in payloads (A10).
- Detailed events are retained for 24 months by default (D11). Audit-category events (authentication, authorization denials, approvals, integration and authorization changes, retention runs) have their own configurable retention.
- After detailed events expire, previously computed snapshots remain as aggregates marked **"underlying events expired"**. They can't be recomputed or drilled into, and the UI says so.

## 8. Aggregation and reproducibility

- Metrics are **pure functions over event sequences**, plus a snapshot of state where needed (07 §1).
- Each snapshot stores `metric_version` and `input_watermark` (the highest event ID included). Recomputing with the same version and watermark must give the same result; CI tests this.
- Drill-down returns the exact event and record IDs behind each numerator and denominator, so totals reconcile by construction.
