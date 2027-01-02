# 03 — Initial Data Model

Status: **Planning**. PostgreSQL is the canonical store.

Conventions used throughout:
- Primary keys are UUIDv7 (`id`).
- Human-readable display IDs come from per-type sequences: `KN-0001`, `HIST-0001`, `Q-0001`, `QN-0001`, `SR-0001`.
- `metadata JSONB` holds optional, extensible attributes.
- Every table has `created_at`.
- Mutable tables have `updated_at`. Optimistic concurrency uses version rows, not in-place updates.

## 1. Entity overview

```
workspace (singleton)
people ──< role grants
scope_entities (product | team | business_unit | service | other)  — progressive taxonomy

import_batches ──< documents ──< source_records          format_templates ──< template_mappings (versioned)
                       └── format_profile               exports ──< reimport_outcomes (optional)
                                      │
questionnaires (origin: live|historical) ──< questions ──< answer_versions ──< answer_approvals
                                                 │               │
                                                 │               └──< answer_citations >── knowledge_revisions
                                                 └──< sme_request_questions >── sme_requests ──< sme_messages
                                                                                     └──< interpretations
knowledge_items ──< knowledge_revisions ──< knowledge_approvals
       │                    └──< knowledge_sources (→ answer_versions | sme_messages | interpretations)
       ├──< knowledge_scopes >── scope_entities
       └──< reverification_flags

normalization_runs ──< clusters ──< cluster_members (→ answer_versions where origin=historical)
                          └──< proposals
recommendations
events                     (append-only)
metric_snapshots
integrations               (encrypted config)
idempotency_keys, jobs     (infrastructure)
```

**Historical answers** are `answer_versions` on questionnaires with `origin = historical`. One representation serves both live and historical work, and the `origin` column keeps them distinct everywhere, including in events. A historical answer's display ID (`HIST-0042`) is assigned at import.

## 2. Tables (key columns)

### Workspace, people and scopes
- `workspace`: `name`, `environment ∈ {production, demo}` (immutable), `settings JSONB` (freshness window, recurrence threshold, budgets, approval policy, retention), `branding JSONB` (colors per mode, logo and font references, typeface, corners, names; [branding guide](branding.md)).
- `brand_assets`: validated logos and fonts, keyed by `sha256`, with `kind ∈ {image, font}`, `media_type`, `filename`, `size_bytes`. Only assets the saved branding refers to are served.
- `answer_restrictions` (M3.1, migration 0006): one row per historical `answer_version_id`.
  - Columns: `flags text[]` (sticky), `cleared_flags text[]` (cleared by an authorized person), `manual` (null or `restricted`), `restricted bool` (effective), `classifier_version`, `content_digest`, `reason`, `log jsonb` (append-only marks and clears with reasons), `updated_by`, `updated_at`.
  - A missing row means restricted.
  - Proposals gain `cleared_flags text[]` and `classifier_version`.
- `people`: `display_name`, `email?`, `slack_user_id?`, `login_enabled bool`, `roles text[]`, `restricted_access bool`, `curation_access bool` (M3.1: explicit grant for historical sources and unverified candidates; no role implies it), `status`. **SMEs don't need a login.**
- `identity_links`: `person_id`, `provider ∈ {local, oidc:<issuer>}`, `subject` (unique per provider), `email_at_link`, `created_at`. Local credentials live in `local_credentials(person_id, password_hash, password_changed_at, failed_attempts, locked_until?)`.
- `sessions`: `id` (random, hashed at rest), `person_id`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at?`, `csrf_secret`, `ip_hash?`.
- `scope_entities`: `kind`, `name`, `parent_id?`, `status`, `metadata`. Created progressively, including inline from any screen.

### Ingestion
- `import_batches` (M3, as built): `display_id` (HB-n), `kind` (historical), `label`, `status ∈ {open, processing, completed, completed_with_issues}`, `defaults JSONB` (operator-entered batch metadata, e.g. a customer for every file), `created_by`. Counts are not stored: the reconciliation report derives them from documents and source records each time, so they cannot drift.
- `documents`: `sha256` (indexed, **not unique**: the same bytes can arrive in several batches; a later copy is recorded with `ingest_state = duplicate` and `duplicate_of` pointing at the first, so every upload is accounted for), `filename`, `media_type`, `size_bytes`, `blob_key`, `parent_document_id?` (the archive a file came from), `entry_name?` (path inside the archive), `batch_id?`, `parse_status`, `parse_error?`, `detected_metadata JSONB` (each value has `{value, source ∈ {operator, batch_default, file_name}, precision?}`; unknown values are absent, never guessed), `ingest_state ∈ {queued, processing, extracted, awaiting_mapping, duplicate, expanded, unsupported, failed, rejected, excluded}` (historical only), `exclusion JSONB?` (X3: who left the file out of its import, when, why, and the state it was in; only files that gave no answers can be left out, and restoring one reads it again).
- `questionnaire_relations` (M3): `older_id`, `newer_id`, `kind ∈ {copy, revision}`, `overlap`; unique per pair. Rebuilt from (question, answer) digests when a batch settles and before each normalization run; this is the "questionnaire families" mechanism below.
- `documents` also store `format_profile JSONB` (adapter, encoding, BOM, delimiter, quote character, per-record terminator summary, trailing newline) and `template_mapping_id?`. Unsupported files have `parse_status = unsupported_format` and keep their bytes and hash.
- `source_records`: `document_id`, `ordinal`, `kind ∈ {preamble, header, question, section, blank, instruction, unknown}`, `status ∈ {extracted, failed, needs_mapping, n/a}`, `reason?`, `source_ref JSONB` (**opaque to the core**; CSV: record and field byte spans, quoted flags), `record_fingerprint`, `raw JSONB`, `question_id?`. Unique on `(document_id, ordinal)`. This is the stable mapping between questions and the original source (11 §3.4).
- `format_templates`: `adapter`, `fingerprint UNIQUE`, `label`, `platform_label?`, `compatibility ∈ {structural, platform_verified}`, `verification_evidence JSONB?`.
- `template_mappings`: `template_id`, `version`, `roles JSONB`, `write_authorized_fields`, `constraint_config JSONB`, `combine_rule?`, `neutralization?` (explicitly declared formula neutralization, if any), `status ∈ {draft, approved, superseded}`, `approved_by?`, `approved_at?`.
- `exports`: `questionnaire_id`, `kind ∈ {working, completed}` (original-template downloads are served from the immutable original and logged as events, not export records), `template_mapping_id`, `output_document_id`, `sha256`, `writes_count`, `byte_identical_to_original bool`, `validation_report JSONB` (internal only), `acknowledgments JSONB` (formula or override decisions with reasons), `created_by`.
- `reimport_outcomes`: `export_id`, `outcome ∈ {accepted, rejected, partial}`, `note?`, `recorded_by`. Optional; never required.

### Questionnaires
- `questionnaires`:
  - `origin ∈ {live, historical}`, `title`, `customer_name?`, `customer_ref?`
  - `received_at?`, `due_at?`, `completed_at?`, `status ∈ {open, completed, archived}`
  - `nda_in_place ∈ {yes, no, unknown}` (default `unknown`), `source_document_id?`, `scope_ids uuid[]`
- `questions`:
  - `questionnaire_id`, `ordinal`, `section?`, `text`, `source_record_id?`, `vendor_question_id?` (metadata, not assumed unique), `constraints JSONB?` (allowed values, required, max length — only from the template or explicit configuration)
  - `assignee_id?`, `status ∈ {open, drafted, in_review, approved, not_applicable, restricted}`
  - `disposition?` (derived; see PRD §5), `is_follow_up bool`, `current_answer_version_id?`
- `answer_versions` (append-only):
  - `question_id`, `version`, `parent_version_id?`, `choice?`, `text`
  - `origin ∈ {historical, prefilled, manual, ai_draft, ai_draft_edited, knowledge_insert, sme_derived}` (`prefilled` = a response already present in a live template; never approved knowledge)
  - `text` never contains citation markers; citations live in `answer_citations`
  - `author_id?`, `generation_run_id?`, `validation JSONB?`
  - `persistence_decision ∈ {archive_only, reuse_on_demand, promote, update_existing}?`
  - `display_id?` (HIST-n for historical)
- `answer_citations`: `answer_version_id`, `knowledge_revision_id | sme_message_id | interpretation_id`, `sentence_index?`.
- `answer_approvals`: `answer_version_id`, `approver_id`, `decision ∈ {approved, rejected, reopened}`, `reason_code?` (optional), `comment?`, `bulk bool`.

### Knowledge

> **As built in M4:** `13-knowledge-lifecycle.md` describes the implemented model and governs where it differs from this section.
> - Applicability has a fourth value, `customer_specific` (with `customer_refs`).
> - The approval kinds are `accuracy` and `disclosure`. Carried accuracy approvals record `carried_from_id`.
> - Sources hang off the item: `knowledge_sources.item_id`, plus an optional `revision_id` and `via_item_id` for consolidation.
> - Scopes are a `scope_ids` array on the revision.
> - Added tables: `knowledge_relations` (human-confirmed contradiction, overlap, scope difference, historical change, duplicate) and `answer_citations` (answer version → knowledge revision).
> - Flags are opened only by people in M4.

- `knowledge_items`:
  - `display_id`, `status ∈ {draft, approved, suspended, archived, rejected}`
  - `maintenance ∈ {on_demand, maintained}` (default `on_demand`)
  - `latest_revision_id`, `approved_revision_id?`, `owner_id?`
  - `last_verified_at?`, `review_interval_days?` (optional per-record override of the workspace freshness default; A9), `metadata JSONB`
- `knowledge_revisions` (append-only):
  - `item_id`, `rev`, `statement`, `assertion_kind?`
  - `applicability ∈ {general, scoped, unknown}` (default `unknown`)
  - `disclosure ∈ {unknown, external, nda, internal, restricted}` (default `unknown`)
  - `nda_authorization ∈ {unknown, any_customer_with_nda, listed_customers, case_by_case}` (only for `nda`; default `unknown`, which is treated as restricted; D8), `nda_customer_refs text[]?`, `disclosure_restrictions?` (free text; if present, the record needs a per-questionnaire grant)
  - `limitations?`, `metadata JSONB`, `change_reason?`, `author_id`, `parent_rev_id?`
- `knowledge_scopes`: `revision_id`, `scope_entity_id`.
- `knowledge_embeddings` (derived, optional): `revision_id` (PK, deleted with its revision), `model`, `text_hash`, `vector bytea` (384 float32). One row per approved revision once semantic retrieval has seen it. A row is used only if `model` and `text_hash` match what would be embedded now; otherwise it is rebuilt. Customer names are replaced before embedding (A10). Rebuildable at any time with `python -m sqp embeddings`; no `pgvector`.
- `knowledge_sources`: `revision_id`, `source_type ∈ {historical_answer, live_answer, sme_message, interpretation, note}`, `source_id?`, `note?`.
- `knowledge_approvals`: `revision_id`, `kind ∈ {technical_accuracy, disclosure}`, `decision ∈ {approved, rejected}`, `approver_id`, `comment?`. Approvals bind to an immutable revision, so a **material edit** (new revision) invalidates them by construction (D7). Material fields: statement, assertion kind, applicability, scope, disclosure, NDA authorization, restrictions, limitations. Owner, maintenance, review interval and tags are stored on the item and don't create revisions.
- `disclosure_grants`: `revision_id`, `questionnaire_id`, `granted_by`, `reason?`, `created_at`. A per-questionnaire authorization for `case_by_case` NDA records and records with restrictions. It never carries over to another customer or questionnaire.
- `reverification_flags`:
  - `item_id`
  - `trigger ∈ {review_expired, source_conflict, owner_correction, owner_changed, scope_changed, renewed_demand, manual}`
  - `opened_at`, `resolved_at?`, `resolution ∈ {verified, revised, suspended, dismissed}?`, `evidence JSONB`

### Normalization (M3, as built)
- Historical answers are ordinary `answer_versions` with `origin = historical` and display ids `HIST-n`, on questionnaires with `origin = historical`, `status = archived` (never listed in live work). Each keeps its original wording, source record and field location.
- `normalization_runs`: `display_id` (NR-n), `status ∈ {queued, running, completed, failed}`, `config JSONB` (grouping `mode ∈ {exact, scope_aware}`, thresholds), `mode` (deterministic; no model is called in M3), `engine_version`, `input_count`, `input_fingerprint`, `stats JSONB` (including `model_calls = 0`), `error?`, `requested_by`, timestamps. One run at a time (advisory lock).
- `clusters`: `run_id`, `ordinal`, `key` (stable hash of member wordings), `feature_vector JSONB` and `cues JSONB` (lexicon inferences, labelled as inferred), `member_count`, `distinct_wordings`, `occurrences`, `questionnaire_family_count` (copies and revisions counted once), `newest/oldest_source_date?`, `flags text[]`, `proposed`, `attention`, `attention_reasons text[]`, `leader_text`.
- `cluster_members`: `cluster_id`, `answer_version_id`, `sentence_index`, `claim_text`, `derived` (a choice-only answer restated from its question).
- `cluster_conflicts`: two clusters of one run, `kind ∈ {contradiction, value_conflict, overstatement, stronger_weaker, outdated, scope_variant}`, `detail`, `surfaced`, `stronger?`.
- `proposals` (shown as candidates, display id C-n): `run_id`, `cluster_id?`, `key` (unique per run), `kind ∈ {new_item, conflict}`, `route ∈ {recurrence, explicit, live_demand, attention}`, `explicit_reason?`, `proposed_statement`, `edited_statement?`, `wording_source_id?`, `notes JSONB` (limitations to confirm), `priority JSONB` (observable counts only), `flags`, `status ∈ {open, accepted, edited_accepted, rejected, deferred, history_only, superseded}`, `decision_reason?`, `derived_from` (split and merge lineage), `decided_by?`, `decided_at?`, `revision` (optimistic concurrency). Decisions carry over to the next run by `key`; open non-explicit proposals of an earlier run become `superseded`.
- `proposal_sources`: `proposal_id`, `answer_version_id`, `sentence_index`, `claim_text`, `representative`.
- M3 creates **no knowledge items** (INV-5): accepting a candidate records a decision only. `target_item_id`, `merge_into` and `revise_item` arrive with the knowledge tables in M4. The `live_demand` route exists in the engine but is not fed in M3 (no knowledge corpus to compare live questions against yet).

### SME collaboration
- `sme_requests`:
  - `display_id`, `owner_id?`, `status ∈ {draft, sent, answered, interpreting, awaiting_confirmation, closed, cancelled}`
  - `channel ∈ {native, slack}`, `prompt_text`, `created_by`, `due_at?`
  - `external_ref JSONB?` (Slack channel and thread ts), `correlation_token` (random, unique)
  - `rerouted_from_id?`
- `sme_request_questions`: `request_id`, `question_id` (many to many: one request can serve many questions, and one question can link to many requests).
- `sme_messages` (append-only; **the original wording is stored verbatim**):
  - `request_id`, `direction ∈ {to_sme, from_sme}`, `author_id?`, `body`
  - `channel`, `external_event_id UNIQUE?`, `received_at`
- `interpretations`:
  - `request_id`, `version`, `text`, `origin ∈ {ai, human}`, `based_on_message_ids uuid[]`
  - `compliance_status ∈ {pending, approved, rejected}`
  - `sme_status ∈ {not_sent, pending, confirmed, correction_requested, uncertain, wrong_owner}`
  - `sme_response_message_id?`, `change_class ∈ {substantive, stylistic, unknown}?`
  - `technical_approval_at?`, `disclosure_approval_at?`

### Insights and infrastructure
- `recommendations`:
  - `rule_id`, `rule_version`, `kind`, `subject_type`, `subject_id`, `evidence JSONB` (event and record IDs, computed values)
  - `status ∈ {open, accepted, dismissed, done, superseded}`, `decided_by?`, `decision_note?`
  - `fingerprint UNIQUE` (rule + subject + window, so a rule re-run cannot duplicate a recommendation)
- `metric_snapshots`: `metric_id`, `metric_version`, `window`, `value?`, `numerator?`, `denominator?`, `unavailable_reason?`, `input_watermark` (latest event ID included), `computed_at`.
- `events`: see `06-instrumentation.md` §2.
- `integrations`: `kind ∈ {ai_provider, embedding_provider, slack}`, `config_encrypted bytea`, `public_config JSONB` (destination, region, retention terms, no authorization: see below), `status`, `enabled_by`, `enabled_at`.

### External AI processing (D27, as built; `12-data-processing-policy.md`)
- `ai_destinations`: `name`, `provider`, `model`, `region?`, `retention_terms?`, `credential_ref?` (a reference, never the secret), `status ∈ {enabled, disabled}`, `config_digest` (provider, model, region, retention terms, credential reference). Configuration only: it authorizes nothing.
- `processing_policies` (append-only versions): `version`, `previous_version?`, `status ∈ {active, pending, rejected, stale}`, `mode ∈ {disabled, explicit_records, authorized_sources}` (no row = `disabled`), `sensitivity ∈ {withhold_flagged, not_applied}`, `identifiers ∈ {pseudonymize, original}`, `dual_approval`, `destinations JSONB` (`{destination_id: {workloads: [...], config_digest}}`), `change ∈ {initial, expansion, restriction, mixed, unchanged}`, `changes JSONB`, `created_by`, `approved_by?`, `created_at`, `effective_at?`, `note?`.
- `processing_source_authorizations` (append-only; latest row per subject wins): `subject_kind ∈ {import_batch, questionnaire}`, `subject_id`, `status ∈ {authorized, revoked}`, `workloads text[]?` (null = every workload the policy authorizes), `reason?`, `created_by`, `created_at`, `seq` (database identity; orders "latest").
- `processing_record_authorizations` (append-only; latest wins): `subject_kind ∈ {question, answer_version, questionnaire}`, `subject_id`, `content_digest`, `status ∈ {authorized, revoked}`, `created_by`, `created_at`, `seq` (database identity; orders "latest").
- `processing_holds` (append-only; latest wins): `subject_kind ∈ {import_batch, questionnaire, question, answer_version, proposal, cluster}`, `subject_id`, `active`, `reason?`, `created_by`, `created_at`, `seq` (database identity; orders "latest").
- `processing_decisions` (append-only): `workload`, `destination_id?`, `policy_version?`, `outcome ∈ {allowed, denied}`, `reasons text[]`, `items JSONB` (kind, id, keyed digest, reasons; never text), `caller_ref?`, `prompt_id?`, `prompt_digest?`, `attempt`, `decided_at`.
- Every table above refuses UPDATE, DELETE and TRUNCATE by trigger; a `processing_policies` row may change only while `pending`, and only its status and approval fields.
- `people.processing_access`, `people.processing_granted_at?`: explicit grant to administer processing policy, and when it was last granted (dual approval requires it to predate the proposal).

## 3. Lifecycle state machines

**Knowledge item.** Status transitions; maintenance and freshness are independent of these:

```
draft ──approve(both kinds per policy)──▶ approved ──suspend──▶ suspended ──reinstate(verify)──▶ approved
  │                                         │  ▲                    │
  └──reject──▶ rejected                     │  └──new revision approved (approved_revision_id moves)
                                            └──archive──▶ archived (excluded from retrieval; history kept)
```

Editing an approved item creates a new *draft revision*. The previously approved revision stays in force for retrieval until the new one is approved, so editing never leaves a gap.

**Interpretation** (compliance review before SME by default):

```
created(ai|human) ─▶ compliance pending ─approve─▶ sent to SME ─▶ confirmed ─────────▶ usable as source
                          │                                  ├─▶ correction_requested ─▶ new version (human-edited) ─▶ compliance pending
                          └─reject─▶ (edit) new version      ├─▶ uncertain ─▶ compliance decides (re-ask / escalate / close)
                                                             └─▶ wrong_owner ─▶ request rerouted (new request, linked)
```

**Rule:** after an SME has requested a correction, a new version cannot be sent until a compliance user has edited or approved it. In particular, a fresh AI reinterpretation can't go straight back to the SME. The SME's verbatim correction is always shown next to the new version.

## 4. Eligibility for external composition

> **As built in M4:** `sqp/knowledge/eligibility.py` returns *every* failing reason. It adds `not_current_revision`, `separation_required`, `customer_unknown`/`customer_mismatch` and `contradiction_unresolved` to the checks below. A never-verified item is not eligible. See `13-knowledge-lifecycle.md` §4–§5.

This is a pure function with a single implementation and an exhaustive truth-table test:

```python
def eligible_for_external(rev, item, questionnaire, now, settings) -> Eligibility:
    if item.status != "approved" or item.approved_revision_id != rev.id: return No("not_approved")
    if not has_approval(rev, "technical_accuracy"):                  return No("accuracy_unapproved")
    if not has_approval(rev, "disclosure"):                          return No("disclosure_unapproved")
    if rev.disclosure == "unknown":                                  return No("disclosure_unknown")
    if rev.disclosure in ("internal", "restricted"):                 return No("not_external")
    if rev.disclosure == "nda":                                       # D8: an NDA alone is not authorization
        if questionnaire.nda_in_place != "yes":                      return No("nda_required")
        if rev.nda_authorization == "unknown":                       return No("nda_authorization_unknown")
        if rev.nda_authorization == "listed_customers" and questionnaire.customer_ref not in rev.nda_customer_refs \
           and not has_grant(rev, questionnaire):                    return No("nda_customer_not_authorized")
        if rev.nda_authorization == "case_by_case" and not has_grant(rev, questionnaire):
                                                                     return No("nda_grant_required")
    if rev.disclosure_restrictions and not has_grant(rev, questionnaire): return No("restriction_grant_required")
    if rev.applicability == "unknown":                               return No("applicability_unknown")
    if rev.applicability == "scoped":
        if not questionnaire.scope_ids:                              return No("questionnaire_scope_unknown")
        if not set(questionnaire.scope_ids) <= set(rev.scope_ids):   return No("scope_mismatch")
    if open_reverification_flags(item):                              return No("needs_reverification")
    if is_stale(item, now, settings):                                return No("stale")
    return Yes()
```

The composer's context builder accepts only `EligibleStatement` values. That type can be constructed only by this module, so code that bypasses the check fails type checking and review, and it is caught by the invariant test INV-2 (see 05 §6).

**Staleness (derived):**
- `maintained` items are stale when `now > last_verified_at + effective_interval` (workspace default for maintained items, 180 days unless configured).
- `on_demand` items are stale when `now > last_verified_at + effective_interval` (workspace fallback 365 days; A9).
- An item with `last_verified_at IS NULL` is stale. Missing freshness information never implies that a record is current.
- The effective interval is the per-record `review_interval_days` if set, otherwise the workspace default for its maintenance mode (A9).
- **Only** these events update `last_verified_at`: an approval of the technical-accuracy kind, an SME confirmation linked to the item, or an explicit "verified" resolution of a reverification flag. Retrieval and reuse never do.

## 5. Deletion and tombstones

Retention (10 §3.3) deletes content but keeps provenance:
- A deleted document keeps `display_id`, `sha256`, `size_bytes`, `deleted_at` and `deletion_reason`. `filename` and `blob_key` are cleared.
- Deleted historical answers keep `display_id`, the record hash and `deleted_at`. Their text, embeddings and search vectors are removed in the same transaction.
- `knowledge_sources` rows that point at deleted sources stay, and render as "HIST-0042 — source deleted 2028-01-03".
- A `deletion_log` table (id, class, target id, executed_at) records every deletion. It is replayed after a backup restore.

## 6. Missing vs negative

- Optional facts use explicit `unknown` (for example `nda_in_place`, `disclosure`, `applicability`), so "not recorded" is distinguishable from "no".
- A negative assertion is just a statement ("Customer data is not stored outside the EU") with `metadata.polarity = negative` set by the normalizer's lexicon. Absence of a statement is never treated as a negative.

## 7. YAML export format

```yaml
id: KN-0001
statement: >
  Automated testing is incorporated into our software development workflows.
status: approved
maintenance: on_demand
revision: 3
disclosure: external
applicability: general
assertion_kind: practice
owner: person:engineering-productivity   # display name or null
last_verified_at: 2026-10-14
sources: [HIST-0042, HIST-0081, SR-0007]
metadata: {}
```
