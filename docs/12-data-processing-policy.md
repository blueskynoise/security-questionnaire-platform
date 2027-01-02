# 12 — External AI processing: authorization boundary

Status: **Decided 2026-12-07** (product decisions 1–10 on the investigation of the same date). §5–§9 describe the boundary as built. §11 separates what must exist before the first product model call from what is deferred.

Scope:
- the shared authorization foundation that every external AI call passes through;
- what this boundary is **not**: a data-governance platform, a DLP or PII detector, a policy language, or a classification programme.

Related documents:
- `02-architecture.md` §7–8 (AI adapter, authorization boundaries)
- `03-data-model.md` (tables)
- `05-threat-model.md` T11 and INV-20 to INV-27
- `10-scope-assumptions-decisions.md` D27
- `evidence/M3.1-D-oob.md` (the experiment that motivated this)

## 1. Principle: four separate authorizations

| Concept | Question | Decided by | Mechanism |
|---|---|---|---|
| **Information sensitivity** | What kind of text is this? | Classifiers assist, people decide | `answer_restrictions` flags, manual marks |
| **Internal access** | Who inside the organization may see it? | Roles + explicit grants | `authz.POLICY`, `RESTRICTED` and `CURATION` grants |
| **Processing authorization** | May it be sent to an external AI provider, for this workload? | Processing administrators | This document |
| **Customer disclosure** | May it appear in an answer to a customer? | The disclosure workflow (M4/M5) | `eligible_for_external` (`03` §4) |

Rules that follow from the separation:
- **No authorization is derived from another**, except in the restrictive direction (§5.4).
- **Sensitivity classification never grants anything.** It may withhold content or ask for review. The absence of a classification, or a classification that found nothing, never authorizes processing.
- **A provider credential authorizes nothing.** Configuring a destination (provider, model, credential) is separate from authorizing it to receive organizational information.
- **Processing is not leakage.** An authorized provider processing sensitive information is not a violation by itself. The question an evaluation must answer is whether processing **violated the configured organizational policy**.

## 2. Processing modes

A workspace has exactly one processing mode at a time, recorded in the current policy version.

| Mode | What may be sent | Typical use |
|---|---|---|
| `disabled` (**default**) | Nothing. Every call is refused | New deployments; organizations that do not use external AI |
| `explicit_records` | Only records a processing administrator individually authorized, at their current content | Trying AI on a small curated set |
| `authorized_sources` | Records from **explicitly authorized sources** (import batches, questionnaires), for approved workloads at approved providers, minus restrictions and holds | An organization that approved a provider for confidential questionnaire content |

In every mode except `disabled`, the destination must also be authorized for the workload by the policy, at its current configuration (§5.2).

**No mode exists in which "no sensitivity flag" is sufficient.** The investigation's Tier 2 was removed (decision 1).

**Sensitivity in `authorized_sources` mode.** The policy chooses how flags affect source-inherited authorization:
- `sensitivity = withhold_flagged` (**default**): records with an uncleared restricting flag, or records not yet classified, stay local. They are subtracted from what the source authorizes.
- `sensitivity = not_applied`: flags do not affect processing, because the organization authorized the provider for confidential content. Flags still drive internal access and review.

Either way, a flag only ever **subtracts**. In `explicit_records` mode, a person authorized the record knowingly, so flags do not withhold it.

### 2.1 Standing authorization (D30)

Authorizing every import, questionnaire and statement one by one made routine work depend on remembering
to authorize the newest one. In `authorized_sources` mode a policy version can therefore carry
`standing: {"knowledge" | "questionnaire" | "import_batch": [workloads]}`: every record of that kind, present
and future, is authorized for those workloads.

| Decision | Against a standing authorization |
|---|---|
| A source was revoked, or a record, source or statement is on hold | Wins. Nothing is sent, nor anything derived from it |
| A questionnaire inside an import was authorized for fewer workloads | Wins for that questionnaire |
| An answer is restricted, flagged or unclassified | Withheld as before (§2) |
| The wording is not the approved one in force | Not covered |
| The policy leaves out the statement's class (`knowledge_excluded`) | Not covered (`excluded_by_policy`). One statement can still be allowed on its own, for that wording only, and only since the class has been left out: an older permission for a single statement does not outlive that choice |
| A statement is restricted, or nobody decided who may see it | Never covered, and cannot be allowed on its own in AI settings |
| The connection's configuration changed | The destination's authorization lapses as before, so nothing is sent |
| `explicit_records` mode | Standing authorization is ignored |

It works at the level a source belongs to: the import for past answers, the questionnaire for live ones.
It is part of the policy version, so it is classified as an expansion (`standing:<kind>:+<workload>`),
confirmed deliberately, subject to dual approval, audited, and ends at once when processing is suspended.
Purposes stay separate: permission to build the library never lets past questions be used for drafting.

**Sharing with customers and processing by AI are separate decisions.** *OK to share* says who outside the
organization may see a statement. It authorizes no processing. Whether AI may read approved statements is
decided once for the workspace, in the policy, by whoever may authorize processing:

| Approved statement | Usual setting | Can be changed |
|---|---|---|
| For customers | Included when *Answer questionnaires* is on | Stop it, one statement at a time |
| For customers under NDA | Included; one checkbox leaves the whole class out | Checkbox, and single statements either way |
| Internal only | Left out (drafts never use these either) | In the policy (Advanced) |
| Restricted, or undecided | Never | No |

- **Stop** is a hold on the statement. It stays when the wording changes, and wins over everything.
- **Allow** is an exception for one wording. A new wording is not covered by it.
- Widening what the policy covers (`knowledge:+nda`) is an expansion and is confirmed; narrowing applies at
  once (`knowledge:-nda`).
- The policy reads the class that the approver chose, because the classes are how an organization says how
  sensitive a statement is. Moving a statement from *internal* to *for customers* therefore brings it under
  a policy that covers statements for customers. The confirmation says that new statements are covered.
- Organizations that want to decide each one choose *One by one* in Advanced. That is this policy without the
  standing permission: every import, questionnaire and statement is allowed by itself. The older mode
  `explicit_records` goes further and wants an authorization for every single question and answer. It is
  left for the API, and the pages don't say that a whole questionnaire is allowed while it is on.
- A restricted or undecided statement is refused in every mode, also when a record authorization for it
  exists.
- A kind that is left out is left out in every mode, also for statements that were allowed one by one before
  it was left out.
- A confirmation counts only for what it described, connections included. If somebody changed any of it in
  between, the page asks again with what applies now. With two-person approval, the second person sees the
  same description, and is told if the change also ends the need for a second person.
- Turning one use off, or leaving statements under NDA out, takes effect at once, without a second person, and
  changes nothing about how the rest is allowed.

## 3. What every model input must satisfy (decision 2)

Every piece of information in a model request must be eligible: original questions, original answers, historical source excerpts, contextual metadata, derived statements, group members and anchor comparisons.

The boundary therefore accepts **content items, not text**:

| Item | Text comes from | Provenance (base sources checked) |
|---|---|---|
| `Ref(question, id)` | `questions.text` (loaded by the boundary) | the question → its questionnaire → its batch |
| `Ref(answer_version, id)` | `answer_versions.text` | the answer → question → questionnaire → batch |
| `Ref(proposal, id)` | the proposal's statement (edited text if any) | **every** current `proposal_sources` answer, its wording source, and, transitively, every candidate and answer in `derived_from` (split and merge parents); holds on the proposal, every ancestor and their clusters; uncleared flags of the proposal and its ancestors. An unresolvable ancestor fails closed |
| `Ref(cluster, id)` | `clusters.leader_text` | **every** `cluster_members` answer, plus holds on the cluster |
| `Metadata(questionnaire, field)` | an allow-listed questionnaire field (`title`, `customer_name`, `customer_ref`) | the questionnaire → batch |
| `Excerpt(of=Ref, text)` | caller-supplied, but **must be a verbatim substring** of the referenced record's text | as its `of` record |
| `Derived(text, sources=[Ref…])` | caller-supplied (model output, summaries) | **every** listed source |

Rules:
- **Conjunction.** An item is eligible only if every base source is eligible. A request is eligible only if every item is.
- **Derived artifacts never gain rights.** A derived item carries the intersection of its sources' rights, never more.
- **Eligible subsets.** When only part of a cluster is eligible, the caller may send the eligible members individually (`Ref(answer_version)`). It may not send the cluster's leader text, which is derived from all members. `filter_eligible` returns the eligible subset with its provenance.
- **Edited text in `explicit_records` mode.** A reviewer-edited statement is text that no record authorization covers, so it is refused (`text_not_authorized`). In `authorized_sources` mode it is eligible through its sources, like any derived statement.
- **Model output inherits its provenance automatically (requirement R-PROV, 2026-12-08).** Every result the gateway returns carries the exact items the request was authorized for (`ProviderResult.provenance`), and `result.derived(text)` turns model output into a `Derived` item with those sources. Features must use it rather than declare sources by hand, so no feature reconstructs model-input lineage itself:
  - **cached** output carries the provenance of the request authorized now, never of the request that first produced it, and the cache stores none of its own;
  - a **summary or transformation** of derived content is `Derived` again and rests on every original input (nesting is resolved recursively);
  - **pseudonymization** changes the text sent, not the provenance;
  - when M5 **persists** model-derived artifacts (drafts, interpretations), it must store the processing decision id and the item references with them, so a later request re-derives the same sources from the record rather than from feature code.
  No further provenance infrastructure is built until a feature persists model output.
- **Hand-declared `Derived` provenance remains possible.** The boundary cannot verify derivation. Declaring incomplete sources is a code defect, reviewed like any other authorization code (§10, limitation L2).

## 4. Customer identifiers (decision 3)

By default, known customer identifiers are replaced with **stable pseudonyms** before transmission.

- **Known identifiers:**
  - `customer_name` and `customer_ref` of every questionnaire. Nothing else is treated as a known identifier.
- **Pseudonym:** `Customer-` followed by 8 hex characters of an HMAC over the normalized identifier (case-folded, whitespace collapsed, zero-width characters removed). The HMAC key is derived from the deployment's `ENCRYPTION_KEY` for this purpose only.
  - The same customer gets the same pseudonym in every request, so relationships and customer-specific scope survive sanitization.
  - A provider without the key cannot reverse the pseudonym by guessing names.
- **Substitution:** case-insensitive whole-word replacement, longest identifier first, tolerant of varying whitespace; zero-width characters are removed from the text first.
  - Identifiers shorter than 3 characters are **not** replaced (they would match ordinary words).
  - An identifier that is also a common word (a customer called "Delta" or "Apex") is replaced wherever that word occurs. That over-replaces; it never under-replaces.
- **What this preserves:**
  - customer-specific representations stay visibly customer-specific (`Customer-1a2b3c4d`);
  - contractual commitments keep their wording;
  - product names and general organizational statements are untouched.
- **Exception:** `identifiers = original` in the policy sends original identifiers, for organizations that authorized processing of the original context. Changing to `original` is an expansion (§6).

This is substitution of known metadata, **not anonymization**:
- names that are not in questionnaire metadata, other personal data and indirect identifiers are not detected;
- no DLP, PII or named-entity detection is built.

## 5. The boundary

### 5.1 Components (`backend/sqp/processing/`, `backend/sqp/ai/`)

| Component | Responsibility |
|---|---|
| `processing.eligibility` | **Pure** function: snapshot of policy, destination, sources, restrictions and items → decision with reason codes. No database, no network |
| `processing.boundary` | Loads the snapshot from the database, calls the pure function, writes a `processing_decisions` row, and returns a `Permit` (only this module can construct one) or raises `ProcessingDenied` |
| `processing.identifiers` | Pseudonymization (§4) |
| `ai.gateway.AIGateway.invoke` | **The only way to call a provider.** Per attempt: re-authorize, build the payload from the permit, verify digests, call the provider, log |
| `ai.providers` | Provider adapters. They accept only an `OutboundRequest`, which only the gateway can construct from a permit. `RecordingProvider` records requests for tests; no hosted adapter exists yet |

### 5.2 Eligibility, in order (first failure wins; all failures are recorded)

1. **Environment:** the configured environment matches the workspace (synthetic and production never mix, T15). Otherwise `environment_mismatch`.
2. **Policy:** a current policy version exists and its mode is not `disabled`. Otherwise `policy_missing` or `processing_disabled`.
3. **Destination:**
   - it exists and is `enabled` (otherwise `destination_unknown` or `destination_disabled`);
   - the policy authorizes it (otherwise `destination_unauthorized`);
   - its current configuration digest equals the digest the policy authorized (otherwise `destination_config_changed`). The digest covers provider, model, region, retention terms, credential reference and status, plus a fresh revision nonce for every saved change. Returning to earlier values, including re-enabling a disabled destination, is therefore a new revision that needs re-authorization.
4. **Workload:** the policy authorizes this workload at this destination. Otherwise `workload_unauthorized`.
4a. **Item-level restrictions** (derived candidates): a manual mark on the candidate or an ancestor gives `access_restricted`; under `authorized_sources` + `withhold_flagged`, an uncleared sensitivity flag gives `sensitivity_withheld`.
5. **Each base source of each item:**
   - **Restrictions:** no active hold on the record or any ancestor (answer, question, questionnaire, batch; proposal or cluster for derived items). Otherwise `held`.
   - **Access restriction:** a manual `restricted` mark on an answer blocks processing in every mode. Otherwise `access_restricted`.
   - **Authorization by mode:**
     - `explicit_records`: an active record authorization at the current content digest. Otherwise `record_unauthorized` or `record_changed`.
     - `authorized_sources`: authorization on the questionnaire or its batch, and no revocation at either level. Otherwise `source_unauthorized` or `source_revoked`. **Every level present must cover the workload** (`source_workload` otherwise): a narrower questionnaire authorization limits a broader batch authorization, never the reverse.
     - **Revocations restrict in every mode:** a source revocation also denies in `explicit_records` (`source_revoked`), and a revoked record authorization also denies in `authorized_sources` (`record_revoked`).
   - **Sensitivity** (`authorized_sources` + `withhold_flagged` only): no uncleared restricting flag, and classified. Otherwise `sensitivity_withheld` or `unclassified`. An answer counts as classified only when its restriction row records a classifier version.
6. **Item integrity:**
   - an `Excerpt` must occur in its source (otherwise `excerpt_mismatch`);
   - a `Derived` item must list at least one source (otherwise `provenance_missing`), and every nested source is checked as if sent directly (a non-allow-listed `Metadata` field inside a `Derived` item is `metadata_field`);
   - a missing record is `record_missing`.

Missing or unknown inputs always fail closed.

### 5.3 Inheritance (decision 4)

- **Authorization is granted at the batch or questionnaire level** and inherited by the questions and answers below it. No per-record approval is needed in `authorized_sources` mode.
- **Restrictions can be set at any level** (batch, questionnaire, question, answer, proposal, cluster) and always win: an inherited authorization never overrides an explicit restriction.
- **A revocation at either level wins** over an authorization at the other.
- **Live questionnaires** have no batch and are authorized at the questionnaire level.
- **Import needs no new metadata.** Authorization is a separate, later action, and an unauthorized source simply stays local.

### 5.4 Relation to the other authorizations

- **A manual `restricted` mark** (an explicit human restriction of internal access) **blocks processing.**
  It spreads to every suggestion that rests on a marked answer. Lifting it takes restricted access and a
  reason, and takes the spread marks along only where no other mark on their answers stands. A suggestion that
  was marked itself, or whose mark can't be traced, stays blocked until someone lifts it there.
- **Clearing a lexicon flag** removes one subtraction (`withhold_flagged`). It never authorizes processing: authorization still comes only from the source or record authorization.
- **Processing authorization grants no internal access and no disclosure.**

### 5.5 Transmission-time enforcement

- **Every attempt re-authorizes** immediately before the provider call. That includes retries, queued jobs and background tasks, with a fresh database session per attempt. A policy suspension, hold, revocation or destination change between enqueue and execution, or between two retries, stops the call.
- **The payload is built from the permit only.** The gateway re-reads each item's text and verifies it against the permit's digests.
- **Registered prompts only.** The system prompt and output schema are content too. Callers name a prompt registered with the gateway (`Prompt(id, workload, text, schema)`, fixed text in code); there is no free-text system parameter. The permit binds the prompt, a prompt registered for another workload is refused, and the decision log records the prompt id and digest.
- **Permits cannot be forged.** Only `authorize` issues permits, and the gateway accepts only issued ones. A copy made with `dataclasses.replace` is not issued.
- **Cache reads happen after authorization.** A cached result is served only to a call that would itself be authorized.
- **Single path.** Providers are reachable only through `AIGateway.invoke`. Import-linter contracts forbid importing `sqp.ai.providers` or any HTTP client (`httpx`) or provider SDK outside `sqp.ai.providers`. Constructing an `OutboundRequest` without the gateway's private token raises.

### 5.6 Decision log

Each authorization writes one append-only `processing_decisions` row:
- id, time, workload, destination, policy version, outcome, reason codes;
- for each item: kind, id, content digest and reasons;
- caller reference (job id; restricted to identifier characters), attempt number;
- the registered prompt id and its digest.

It contains **no text**: no record contents, no prompts, no identifiers in clear. Content digests in the log are **keyed** (HMAC with a key derived from `ENCRYPTION_KEY`), so a short value cannot be confirmed by hashing guesses.

All authorization tables (`processing_decisions`, `processing_holds`, `processing_source_authorizations`, `processing_record_authorizations`) refuse UPDATE, DELETE and TRUNCATE by database trigger. Policy versions refuse DELETE and TRUNCATE; only a `pending` row may change, and only its status and approval fields. "Latest row wins" is ordered by a database identity column, never by application clocks. Provider errors are logged as error class and code only.

Each provider call also records an `ai.call.completed` or `ai.call.failed` event that references the decision id.

### 5.7 Immutability, maintenance and retention (closeout 2026-12-08)

Database-level immutability is aimed at **ordinary application mutation**. It does not, and should not, prevent authorized maintenance.

| Operation | Today | Who may do it |
|---|---|---|
| Application writes (authorize, revoke, hold, decide) | INSERT only | The application, through the service layer |
| Application UPDATE, DELETE or TRUNCATE of authorization history | Refused by trigger | Nobody through the application |
| Backup (`ops/backup.sh`, `pg_dump`) | Works: reads only | Operator |
| Restore (`ops/restore.sh`, `pg_restore`) | Works: data arrives by COPY, which the triggers do not intercept (exercised by the CI operations tests) | Operator |
| Schema migrations | Work: migrations run as the table owner and may replace trigger functions or alter tables within the migration | Deployment |
| Retention deletion (T14 decision-log retention class) | **Not built** | M9: a dedicated maintenance role |
| Test-database reset | `session_replication_role = replica` (superuser only) | Test fixtures only |

**Current enforcement level.** The deployment uses one database role, which owns the tables. A table owner can disable triggers, so today immutability protects against application code, not against someone holding the database owner's credentials. This is the same position as the `events` table (threat model T13).

**Required in M9** (recorded in `09-roadmap.md` M9). None of this needs a schema change now:
1. The application connects as a role that does not own the tables, so it cannot disable triggers. Migrations run as the owner.
2. Retention deletion runs as a separate maintenance role. A migration lets the trigger functions permit DELETE for members of that role only, and each deletion writes a `deletion_log` entry.
3. Decision rows get a retention class (T14), so old decisions can be deleted while their counts survive in metrics.
4. The restore replay of `deletion_log` (D25) covers these tables too.

## 6. Administration (decision 5)

**The processing grant.** `people.processing_access` is an explicit per-person grant, never implied by a role. With an admin or compliance role, it allows the processing administration actions.

| Action | Roles | Grant | Effect |
|---|---|---|---|
| `processing.read` | admin, compliance | processing | View policy, destinations, sources, decisions |
| `processing.manage` | admin, compliance | processing | Change policy, authorize sources and records, release holds, approve pending changes |
| `processing.restrict` | admin, compliance | — | Suspend processing, revoke source authorizations. Restricting is always allowed without the grant, so anyone responsible can stop processing at once |
| `processing.hold` | admin, compliance, approver | curation | Place a hold on a record they can see |
| `processing.destination_manage` | admin | — | Configure destinations (provider, model, region, retention terms, credential reference). **Configuration never authorizes**: changing it invalidates the policy's authorization of that destination |

**Policy versions.** Policy versions are append-only rows. Each records:
- previous and new version, actor, created and effective timestamps;
- the change classification `expansion`, `restriction`, `mixed` or `unchanged`, with the list of expanding and restricting changes.

**Deliberate confirmation.** Every expansion must be submitted with `confirm_expansion = true`. Otherwise it is refused with a description of the expanding changes. The same applies to source authorizations, record authorizations and hold releases.

**Restrictions take effect immediately.** That covers suspension, removing a workload, a destination or a source, and adding a hold.

**Who may restrict (clarified 2026-12-08).** "Needs no grant" means no **processing-specific** grant. It does not mean any authenticated user:

| Restriction | Requires | Not allowed for |
|---|---|---|
| Suspend processing, reject a pending expansion, revoke a source or record authorization | `admin` or `compliance` role | approvers, viewers, SMEs, people without roles |
| Place a hold | `admin`, `compliance` or `approver` role **and** the curation grant (records the person can see) | viewers, SMEs, approvers without the curation grant |
| **Reverse** any of these: release a hold, re-authorize a source or record, lift a suspension (a new policy version) | `processing.manage`: `admin` or `compliance` **and** the processing grant, with deliberate confirmation (and a second approver when dual approval is on) | everyone else |

Emergency restriction is therefore easier than expansion but still administrative. Every restriction records an audit event naming the actor, and a processing manager can reverse a mistaken or abusive one. The authorization-matrix test (`backend/tests/test_authz_matrix.py`) asserts these role sets for every route.

**By name (D30).** Settings → AI lists imports, questionnaires and stopped statements by title, each with
*Stop* or *Allow*. `POST /api/processing/access/stop` revokes a source or places a hold on a statement;
`/access/allow` releases the hold and authorizes again, with the same confirmation as any expansion. Nobody
looks up or types an identifier. The same control sits beside a questionnaire.

**Optional dual approval.** `dual_approval = true` in the policy turns it on:
- expansions become `pending` until a different person with the grant approves;
- the approver's grant must predate the proposal (`approver_grant_too_recent` otherwise), so an approver cannot be created or granted for the occasion;
- a pending change goes stale (it cannot be approved) once another version takes effect;
- turning dual approval **off** is itself an expansion, so it needs a second approver while it is on.

Dual approval is off by default, because the target deployment may have a single compliance engineer.

**What dual approval does not do.** An administrator who controls user management can create a second account, grant it, wait, and approve with it. The grant-predates check and audited grant values (`person.created` and `person.updated` events record grants) make this slower and visible, but do not prevent it. Dual approval guards against mistakes and against a single compromised processing account, not against a malicious administrator.

Every change records an audit event.

## 7. Anchor comparisons and normalization (decision 9)

- **Not complete pairwise verification.** The first-six-anchor rule (`eval/m31/approaches.consolidate`) checks each joining cluster against at most the first six members. Pairs among the 7th and later members are never checked (`evidence/M3.1-D-oob.md` §4.4, investigation §8 of 2026-12-07).
- **Not independent factual verification.** Repeated judgements from the same model and prompt share its errors. Anchors detect inconsistency, not consistent error.
- **Accounting.** Every anchor comparison is a model call and is counted as one. The OOB runs did so: 2 and 28 anchor requests.
- **Authorization.** In the product, every anchor comparison is an ordinary `AIGateway.invoke` call. Both clusters (and through them every member answer) must be eligible.
- **Simplest defensible bound** (recommendation for any future D protocol; not applied to the frozen experiment):
  - **cap a group at the anchor count (6)**, so that every pair in every group has been checked;
  - this costs at most 15 comparisons per group;
  - a candidate that would make a group larger stays separate, which keeps grouping conservative when full consistency cannot be established;
  - in both formal OOB runs the largest group had 5 clusters, so the cap would have changed nothing there.

**Three findings that must not be confused:**

| Finding | Meaning | Example |
|---|---|---|
| Classifier miss on synthetic data | The lexicon did not flag a synthetic sensitive statement | Criterion 2 in `M3.1-D-oob.md`: 9 + 2 clusters |
| Policy violation | A request was sent that the configured policy did not authorize | None possible before this boundary existed: no policy was configured. The boundary's tests (§9) target this |
| Exposure of real organizational information | Real data reached a party not authorized to receive it | None: every evaluation corpus is synthetic (`M3.1-D-oob.md` Appendix, investigation Appendix A) |

## 8. What this deliberately does not include (decision 10)

- A policy language or policy engine.
- DLP, PII detection, NER, or comprehensive anonymization.
- A local sensitivity model (decision 6; revisit only on demonstrated need).
- An enterprise classification programme or security ontology.
- Continuous compliance monitoring or evidence integrations.
- Per-record approval for authorized bulk sources.
- Mandatory separation of duties.
- New infrastructure services.

## 9. Validation (decision 8)

Policy correctness is tested separately from classification quality, with deterministic tests and synthetic fixtures. No model and no paid inference is involved.

- **Recorder.** `RecordingProvider` records every outbound request. Tests assert exactly what was, and was not, sent.
- **Null classifier.** A null classifier (all answers classified, no flags) is used to show that missing classifications and empty classifications never authorize.
- **Test file:** `backend/tests/test_processing_boundary.py`. It covers:
  - missing provider, workload and source authorization;
  - explicit restrictions at every level;
  - mixed-eligibility clusters and eligible subsets;
  - derived statements with restricted provenance;
  - changes while a job is queued and before a retry;
  - destination configuration changes;
  - alternative invocation paths (import contracts, constructing requests directly);
  - logging and error handling (no text in decisions or events);
  - synthetic/production isolation;
  - the pure function property-tested over random states (no `disabled` call ever succeeds; nothing ineligible is ever sent);
  - administration: confirmation, dual approval, staleness, immediate restriction, API authorization.
- **No holdout2.** holdout2 is not used for tuning the classifier or the policy.
- **Classification evaluation stays separate.** Any future classification evaluation is a separate track, with its own corpus.
- **Evaluation harness.** The harness keeps its synthetic-only corpus guard (`eval/m31`, holdout2 refusal), and stays outside the product boundary (§10, L4).

## 10. Known limitations

- **L1.** Pseudonymization covers only identifiers present in questionnaire metadata (§4).
- **L2.** Hand-declared provenance of `Derived` items cannot be verified by the boundary; `Excerpt` items are verified. Model output avoids this by inheriting provenance from the gateway (R-PROV, §3). Accepted as an application-level limitation for any remaining hand-declared derivation.
- **L3.** Decision rows record digests of what was authorized. Verifying after the fact that a provider received exactly that is outside the deployment's control.
- **L4.** The offline evaluation harness (`eval/m31`, out-of-band subagents) does not go through the product boundary. It is limited to synthetic corpora by process and by its dataset guard, not by this mechanism.
- **L5.** No hosted provider adapter exists yet. Any future adapter must be added under `sqp.ai.providers` and is then reachable only through the gateway.
- **L6.** Dual approval covers policy versions only. Source authorizations, record authorizations and hold releases need deliberate confirmation but not a second approver. It does not stop a malicious administrator who controls user management (§6).
- **L7.** A restriction (suspension, hold, revocation) stops every later attempt but cannot recall a provider call already in flight.
- **L8.** Pseudonymization does not replace identifiers shorter than 3 characters and over-replaces identifiers that are common words (§4).
- **L11.** Immutability holds against application code, not against the database owner, until M9 separates roles (§5.7).
- **L9.** `authorize` commits the session it is given, so it must be called with a dedicated session. The gateway does this per attempt.
- **L10.** No product feature calls the gateway yet. The boundary is in place before the first call, not exercised by one.

## 11. Before the first product model call vs deferred

**Required before any product model call** (built in this change):
- **Policy and modes:** versioned policy with the three modes, default `disabled`.
- **Destinations:** a registry whose configuration is separate from authorization, with digest pinning.
- **Authorizations and restrictions:**
  - workload authorization per destination;
  - source authorization (batch and questionnaire) with inherited restrictions;
  - record authorization;
  - holds at every level.
- **The boundary:** the pure eligibility function, decision log, permit, single gateway path with re-authorization per attempt, payload digest checks and pseudonymization.
- **Administration:** the processing grant and actions, confirmation of expansions, immediate restriction, optional dual approval, audit events.
- **Controls and tests:** import-linter contracts and the test suite of §9.

**Required before the first model call, owned by the feature that makes it:**
- a hosted provider adapter under `sqp.ai.providers`;
- the feature's own prompt, registered with the gateway (`Prompt`);
- integration through `AIGateway.invoke`.

**Deferred** (optional improvements):
- UI screens (the API exists);
- dual approval for source and record authorizations;
- a response cache (the hook is in place);
- customer-identifier lists beyond questionnaire metadata;
- decision-log retention class (T14) beyond the default;
- a local sensitivity model (decision 6);
- the group-size cap for D (§7), which applies only when a new D protocol is approved.

## Appendix A. Synthetic-data confirmation of the committed D artifacts

Checked 2026-12-07 over the 248 committed D artifact files (3.4 MB: requests, exports, raw predictions, manifests, results and analyses under `eval/m31/runs/oob-*` and `docs/evidence/m3.1/`):

- **Secrets:** no API key, token, private-key or credential patterns.
- **Contact details:** the only email address is the synthetic `security@synthco.example`. No URLs or IP addresses.
- **Provenance:** all 1,978 request texts across the 5 runs occur verbatim in the generated SynthCo corpus.
- **Names:** all named entities are fictional: SynthCo, Atlas, Beacon, Comet, Nimbus Cloud, and customers named "*-Synth".
- **Restricted texts:** gold-restricted statements were already committed in the generator (`eval/synthco/heldout.py`) and earlier evidence.

This supports the conclusion that the committed experimental artifacts contain synthetic rather than real customer data. It does **not** establish real-world authorization correctness. That is what §9 tests.

## Appendix B. Investigation history

The investigation of 2026-12-07 found that the planned design (`02` §7, data class `internal` for normalization) and experimental D both treated "no lexicon match" as permission to transmit. It also found that `02` §7 and §8 contradicted each other.

Resolved:
- `02` §7 now follows this document;
- the investigation's Tier 2 was removed;
- "pre-cleared only" became `explicit_records`;
- "all authorized sources" became `authorized_sources`, with flag withholding as a policy option;
- dual approval became optional;
- the local model was deferred.

The previous text of this document is in git history (commit `c1119b4`).

## Appendix C. Independent security review of the boundary (2026-12-07)

An automated review, run by a separate agent that was given the code and not this document's conclusions, examined the boundary as first committed (`6eecaae`). Each finding below has a regression test in `backend/tests/test_processing_boundary.py` (section "Regressions from the independent security review").

| # | Finding | Resolution |
|---|---|---|
| H1 | The free-text `system` and `schema` parameters bypassed eligibility | Prompt registry; no free-text parameter; prompt bound to permit and logged (§5.5) |
| H2 | A split candidate kept a statement worded from sources moved away | Lineage includes wording source and `derived_from` ancestors (§3) |
| H3 | Holds on a parent candidate did not reach split or merged children | Ancestor and ancestor-cluster holds apply (§3) |
| H4 | A broader batch authorization widened a narrower questionnaire one | Every level present must cover the workload (§5.2) |
| M5 | Revocations in the inactive mode were ignored; switching mode was not an expansion | Revocations restrict in every mode; any mode change except to `disabled` is an expansion |
| M6 | Candidate flags, manual marks and edited text were not considered | Item-level restrictions; `text_not_authorized` (§3, §5.2) |
| M7 | DELETE and TRUNCATE were not guarded | Triggers (§5.6) |
| M8 | One administrator could satisfy dual approval with a second account | **Partly resolved:** grant must predate the proposal; grants audited. Residual documented (§6, L6) |
| M9 | Destination status was outside the pinned digest | Status in digest, plus revision nonce (§5.2) |
| L10 | Nested `Derived` sources were not checked for integrity | Checked recursively |
| L11 | Permits could be copied with `dataclasses.replace`; `httpx` not contract-guarded | Issued-permit registry; import contract |
| L12 | Pseudonymization was defeated by whitespace and zero-width characters | Normalization and derived key. **Residual:** short and common-word identifiers (L8) |
| L13 | Unkeyed log digests; free-form caller reference | Keyed digests; caller reference format check |
| — | "Latest row" ordered by application clock | Database identity column |
| — | A restriction row without a classifier version counted as classified | Requires a classifier version |

Testing the fixes surfaced one more defect: once status was in the digest, re-enabling a disabled destination restored its old digest and silently restored authorization. This is now fixed by the revision nonce (§5.2).

