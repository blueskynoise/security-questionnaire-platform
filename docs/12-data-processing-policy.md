# 12 — Restricted data and external processing: architectural investigation

Status: **Proposed, for review.** Nothing here is implemented. No code, prompt, lexicon or experiment was changed for this document.

Date: 2026-12-07. It builds on `05-threat-model.md`, `02-architecture.md` §7–8, `03-data-model.md` §4, `evidence/M3.1.md` §7 and `evidence/M3.1-D-oob.md`.

## 0. Decisions this document takes as given

Recorded from the review of the out-of-band D results:

- The committed synthetic restricted-data artifacts are kept as research evidence (§A confirms they are synthetic).
- Criterion 2 stays **failed** for approach D on both datasets. It is not waived or reinterpreted.
- No paid API inference is authorized.
- holdout2 stays sealed. Nothing here is tuned against it.
- The frozen adjudication prompt (`d1`) is not changed.
- Anchor verification and its safeguards stay as they are (§8 documents them).
- Approach D stays experimental.

## 1. Summary

**The core finding.** The platform has a good access-control model for *display*, and a good paper design for *disclosure*. It has no model for *processing*.

- Planned design (`02` §7): whether a historical answer may go to an external model comes down to "it is not `restricted`".
- Experimental D does the same: a cluster is sent when the lexicon did not flag it.
- A classified answer is "not restricted" as soon as the lexicon finds nothing.

Both paths therefore turn **the absence of a lexicon match into permission to transmit**. That is the conflation behind criterion 2. A better lexicon would shrink the failure but not change its nature.

**Recommendations**

1. Model four things separately and never derive one from another, except in the restrictive direction:
   - **content sensitivity**: what the text is;
   - **source processing authorization**: what the owner of the source allowed;
   - **tenant processing policy**: what the organization allows, for which purposes and destinations;
   - **provider configuration**: where data would go, and on what terms.
2. Make external-processing eligibility a **positive, explicit decision**, computed by one pure function from those inputs. Sensitivity signals can only remove eligibility, never grant it. Missing inputs mean "not eligible".
3. Offer **policy tiers** chosen by the tenant (§5.3), from "local only" (the default) to "all authorized sources except holds". The product states, per tier, which guarantees hold even if the classifier misses everything, and which depend on classifier recall.
4. Put enforcement in the provider adapter, record each eligibility decision in an append-only log, and route everything ineligible to local rules and normal human review.
5. Validate policy enforcement **separately** from adjudication quality (§9). Enforcement guarantees are tested with a classifier that is assumed to fail.

These are two questions, and this document keeps them apart:

- **Q-A. Can LLM-assisted adjudication improve knowledge grouping?** Partly answered for OOB, on dev and regression only (`M3.1-D-oob.md`). API mode and holdout2 are not evaluated.
- **Q-P. Can the application reliably enforce a customer's external data-processing policy?** Not answered. Today there is no mechanism to evaluate. This document proposes one, and §9 proposes how to validate it.

## 2. Concepts

| Concept | Question it answers | Who decides | Granularity | Today |
|---|---|---|---|---|
| **Content sensitivity** | Does this text describe a weakness, a commitment, or a configured sensitive term? | Classifiers assist; people decide | Answer version (and derived cluster) | `answer_restrictions.flags`, `manual`, `cleared_flags` |
| **Internal access** | Who inside the organization may *see* it? | Policy plus explicit grants | Answer, candidate | `restricted` bool + `RESTRICTED` grant (`authz.py`) |
| **Source processing authorization** | Did the owner of the source, or the contract it came under, allow processing outside the deployment? | Compliance, per import | Import batch / historical questionnaire | **None** |
| **Tenant processing policy** | Which purposes may use which destinations, for which classes of data? | Administrator **and** compliance, recorded | Workspace | **None** (planned: destination authorization per workload, `02` §7) |
| **Provider configuration** | Where does a request go: provider, region, model, retention terms, credentials? | Administrator | Destination | **None** (planned: `integrations`) |
| **External disclosure** | May this statement appear in an answer to a customer? | Disclosure approval workflow | Knowledge revision × questionnaire | Designed (`03` §4 `eligible_for_external`, D8); not built (M4/M5) |

The distinctions that matter:

- **Processing is not disclosure.** Sending an internal answer to a model to group it does not show it to a customer. It does hand it to a processor. The disclosure design (`eligible_for_external`) governs what *customers* see and must not be reused as the processing rule. A statement can be fine to process and not to disclose (internal-only knowledge under a zero-retention agreement), or the reverse (already public, but the source contract forbids subprocessors).
- **Access is not processing.** Clearing a restriction so that curators can see an answer says nothing about sending it to a provider.
- **Configuration is not authorization.** A valid API key proves that a request *can* be sent, not that it *may* be. The planned design already says so for destinations (`02` §7: "Nothing is sent until an authorization covers the workload"). It does not extend that to *which data*.
- **Customer-authored content has a second owner.** Historical questionnaires contain the customer's own questions, names and sometimes confidential context. The customer's agreement may limit subprocessors independently of the vendor's own policy. That is why source authorization is a separate input and not part of tenant policy.

Do not assume either extreme:

- Some customers allow external LLM processing of confidential material under a processor agreement (zero data retention, region pinning).
- Others forbid it.
- A configured key represents neither.

The model has to express both, and choose neither by default except "local only".

## 3. The current mechanism, and where it conflates

### 3.1 What exists (product)

- **`answer_restrictions`** (`sqp/history/restriction.py`, `models/history.py`):
  - one row per historical answer version: sticky lexicon `flags`, `cleared_flags` with reasons, a `manual` mark, `classifier_version`, `content_digest`, the effective `restricted` value, and a `log`;
  - a missing row counts as restricted;
  - mark and clear are audited, and clearing needs `RESTRICTED` plus a reason.
- **Lexicon flags** that restrict (`RESTRICTED_FLAGS`): `sensitive` (configured terms, customer names), `customer_commitment`, `possible_gap`, `manual`.
- **Authorization** (`core/authz.py`): deny-by-default roles plus explicit per-person grants (`CURATION`, `RESTRICTED`) that roles never imply.
- **Search** removes restricted and unclassified answers before matching. The `total` oracle residual is recorded in M3.1 §7.2.
- **Questionnaire metadata**: `customer_name`, `customer_ref`, `nda_in_place ∈ {yes,no,unknown}` and `scope_ids` on `questionnaires`, for live and historical origins.
- **Workspace settings** (`core/workspace_settings.py`): typed, versioned by migration. Retention already anticipates AI debug logs (`debug_ai_logs_enabled`, `debug_ai_logs_days`).
- **Audit events**: append-only (T13).
- **No outbound model client.** `model_calls = 0`. There is no `ai` package, no `integrations` table, and no processing policy.

### 3.2 What is designed but not built

- `02` §7: a provider adapter with **purposes** and allowed **data classes**.
  - `external_eligible` for compose and sufficiency.
  - `internal`, which "may include historical answers", for normalization and SME interpretation.
  - "`restricted` content is never sent", checked per record in the adapter.
  - Destination authorization per workload, with retention terms and an authorization reference.
  - A call log with record ids and no text.
- `03` §4: the knowledge disclosure model and `eligible_for_external` as the only constructor of `EligibleStatement`.
- `05` T2, T11, INV-2 and INV-3.

### 3.3 Conflations

| # | Where | What is conflated | Consequence |
|---|---|---|---|
| C1 | `answer_restrictions.restricted` | Sensitivity and internal access share one bit | Acceptable for **display**: default deny, monotonic flags, a manual mark and an audited clear. Not acceptable as a processing rule (C2, C5) |
| C2 | `02` §7 data class `internal` for normalization | "May be processed externally" = "not `restricted`" = "classified and no lexicon flag" | **The absence of a lexicon match authorizes transmission**, once a destination is authorized for normalization. This contradicts `02` §8 ("neither is ever decided by the lexical classifier, and an 'unrestricted' classification grants neither"). The two sections of `02` disagree today, and this document resolves it in favour of §8 |
| C3 | Experimental D (`approaches._restricted`, `dpipe`) | "Sent" = "representative features not flagged" | Criterion 2 failed: 9 clusters (regression) and 2 (dev) with gold-restricted claims were sent. Every miss is a classifier miss, and the pipeline had no other line of defence |
| C4 | Planned destination authorization | Authorization is per destination × workload, not per data scope | Once normalization is authorized, *all* non-restricted historical data is in scope. There is no way to say "only answers from these imports", "only cleared answers", or "nothing from questionnaires under customer X's agreement" |
| C5 | `clear_answer` | Clearing a flag for display would, under C2, also make the answer sendable | A curator's reason for clearing ("not sensitive for internal staff") silently becomes a processing decision |
| C6 | Questionnaire vs answer | Source facts (customer, NDA, origin) live on the questionnaire. Restriction lives on the answer. Nothing links source terms to processing | Customer-imposed limits on subprocessors cannot be represented |
| C7 | Cluster level | Not a conflation today: cluster flags are already the **union** of all member wordings' lexicon flags (`normalization/engine.py`, "a flagged minority wording"), so one flagged wording withholds the cluster. But only lexicon flags are unioned. Product state (manual marks, access restriction, and in future source authorization) is not consulted by the experimental path | The conservative rule exists for one signal. The target design has to keep it for every input (§5.6) |
| C8 | Evaluation harness | The OOB path sends text to a model through Claude Code subagents; the product adapter would not see that | Acceptable only because evaluation corpora are synthetic (`02` §8 "Development and evaluation transmit synthetic data only"). Nothing *enforces* it except the dataset names |

C2 and C3 are the conflation the review raised. C4 to C6 are smaller versions of the same pattern. C7 records a rule worth keeping. C8 is a process control, not a product control.

## 4. Existing support vs new work

| Capability | Existing support | New work |
|---|---|---|
| Deterministic local classification | Lexicon (`features.py`, `text_flags`), stored per answer version, versioned by source hash, sticky | Extend the output to a richer **signal** record (which rule, confidence class) instead of flags only; keep it monotonic |
| Optional local-model classification | None | A `LocalSensitivityClassifier` port, run in the worker, never networked (§5.5); its output is just another sticky signal |
| Default-deny for uncertain or restricted content | For display: missing row = restricted | For processing: missing *any* input = ineligible (§5.2) |
| Manual review when external processing is not permitted | Normal review queues exist (proposals, attention, relation items) | Ineligible clusters take the local rule path (approach C/B behaviour) with a visible reason `processed_locally:<reason>`; no separate queue needed (§7) |
| Explicit tenant authorization | Per-person grants; typed workspace settings; audit events | A **processing policy** record: versioned, two-role approval, and a tier (§5.3) |
| Source authorization | Questionnaire `customer_ref`, `nda_in_place`, `origin` | A `processing_authorization` on import batch and historical questionnaire, default `unknown` → local only |
| Configurable providers | Design only (`integrations`, `02` §7) | Build as designed, adding per-destination **data-scope** limits (C4) |
| Adapter enforcement | Design only (INV-3) | Build: the adapter accepts only `ProcessingPermit` values (§5.4) |
| Auditable eligibility decisions | Audit event infrastructure; restriction `log` | An append-only `processing_decisions` table, plus `ai.call.*` events referencing decision ids |
| Customer identifier handling | Design: placeholders in prompts (A10); lexicon flags customer names as `sensitive` | A deterministic redaction step in the request builder, and tests that a known customer name never appears in an outbound payload |
| Evaluation harness guard | Holdout2 refusal; synthetic corpora by convention | A corpus allow-list (fingerprints of the synthetic corpora) checked before any export or request |

## 5. Target architecture

### 5.1 Principle

```
eligible(record, purpose, destination) =
      policy.permits(purpose, destination)              # tenant: explicit, versioned
  AND destination.configured_and_authorized(purpose)    # provider: config + recorded authorization
  AND source.authorizes(purpose, destination)           # owner of the source: explicit
  AND sensitivity.allows(record, policy.tier)           # can only subtract
  AND NOT record.hold                                   # manual processing hold
  AND inputs_complete(record)                           # classified at current version, etc.
```

- Every conjunct defaults to **false** when its input is missing or stale.
- The result is a **decision** with a reason code and the versions of every input, not a bool.
- Sensitivity never grants. A `cleared` flag can at most stop sensitivity from blocking, and only in tiers where that is enough (§5.3).
- Internal access restriction implies processing ineligibility, never the reverse.

### 5.2 Components and boundaries

```
 [import] ─▶ source record ─▶ processing_authorization (unknown by default)
                │
                ▼
 [answer version] ─▶ L0 lexicon ─▶ L1 local model (optional) ─▶ sensitivity signals (sticky)
                │                                                   │
                ▼                                                   ▼
        manual holds / clears (audited)                  internal access (existing `restricted`)
                │
                ▼
 tenant processing policy (versioned) ─┐
 destination registry (config+terms) ──┼─▶ eligibility fn (pure) ─▶ processing_decisions (append-only)
 source authorization ─────────────────┘         │ yes                      │ no
                                                 ▼                          ▼
                                     ProcessingPermit(record ids,     local rules + human review,
                                       purpose, destination,          reason shown
                                       policy_version, digests)
                                                 │
                                                 ▼
                         request builder (redaction, delimiting) ─▶ adapter re-check ─▶ provider
                                                                         │
                                                                         ▼
                                                     ai.call.completed (permit ids, no text)
```

**Security boundaries**

- **B1. Deployment ↔ provider.** The only crossing is the adapter. Nothing outside `ai.providers.*` imports a provider SDK; this is already planned as an import-linter contract (D4).
- **B2. Eligibility function ↔ everything else.** It is the only constructor of `ProcessingPermit`. Request builders accept only permits.
- **B3. Adapter re-check.** Immediately before sending, the adapter checks four things again:
  - each permit's content digests against the bytes being sent;
  - the policy version is still current;
  - the destination is still authorized;
  - no hold was placed since the permit was issued.

  This closes the race between decision and send.
- **B4. Request builder.** Only text from permitted records goes into a payload. Customer identifiers are replaced. No other context is added: no other records, no questionnaire metadata.
- **B5. Evaluation harness.** It is outside the product. A corpus allow-list guards it, and synthetic data only remains a process rule.

### 5.3 Policy tiers

The tenant chooses one tier per purpose and destination. **The default is Tier 0.**

| Tier | What may be sent | Holds even if every classifier misses | Depends on classifier recall | Reviewer cost |
|---|---|---|---|---|
| **0 Local only** (default) | Nothing | Nothing leaves | — | None added; D unavailable; rules (C/B) used |
| **1 Pre-cleared only** | Records a person explicitly cleared for this purpose, from authorized sources | Only human-approved text leaves | No | Up-front clearance per distinct wording (§7) |
| **2 Authorized sources, signals withheld** | Records from authorized sources with no L0/L1 signal and no hold | Unauthorized sources, held and flagged records stay local | **Yes**: a classifier miss is sent. Residual risk is disclosed with a measured recall (§9) | Low; flagged items stay in normal review |
| **3 Authorized sources, all** | Everything from authorized sources except holds and access-restricted records | Unauthorized sources and held records stay local | No (the tenant accepted processing of confidential content under the provider terms) | Lowest |

Notes:

- Tier 2 is what D implicitly assumed. It is legitimate only if the tenant accepts a *stated, measured* residual risk. It must never be described as "restricted data is not sent".
- Tier 3 is for organizations whose processor agreement covers confidential content. The product still keeps internal-access restriction and manual holds out, and still redacts customer identifiers by default.
- Tier changes are policy versions. They need administrator and compliance approval (two different people, like `require_separate_approvers_for_disclosure`) and are audit events. Lowering the tier applies at once. Raising it applies only to decisions made afterwards.
- Source authorization is required in tiers 1–3. A historical questionnaire with `processing_authorization = unknown` is local in every tier.

### 5.4 Eligibility decisions and audit

A `processing_decisions` row, append-only, records:

- `id`, `record_kind ∈ {answer_version, cluster, knowledge_revision, question}`, `record_id`, `content_digest`;
- `purpose`, `destination_id`, `policy_version`, `tier`, `classifier_versions` (L0, L1), `source_authorization_id`;
- `decision ∈ {eligible, ineligible}`, `reason` (enumerated: `policy_local_only`, `source_unauthorized`, `source_unknown`, `sensitivity_signal:<flag>`, `hold`, `access_restricted`, `unclassified`, `not_cleared`, `destination_unauthorized`, …);
- `decided_at`, `decided_by ∈ {system, person_id}`.

Decisions are recomputed when any input version changes. Old rows stay, so an auditor can reconstruct *why* a given call was allowed under the policy in force at that time.

`ai.call.completed` references permit and decision ids, never text. That is already the planned call-log rule.

Reporting must be able to answer: "which records left the deployment, when, to which destination, under which policy version, and why were they eligible?"

### 5.5 Classifiers

- **L0: deterministic lexicon.** Kept as is. Its role is documented as a *reducer* in Tier 2 and a *display aid* everywhere, never as an authorization.
- **L1: optional local model.** A small classifier running in the worker with no network access (ONNX or similar, matching the D5 stance on local embeddings).
  - It adds sensitivity signals for weakness admissions, commitments and named customers.
  - Its output is sticky like L0's.
  - **It runs locally because the thing it protects against is external transmission.** A hosted classifier would itself be external processing of unclassified text, and would require the same eligibility it is meant to decide.
  - It is an investigation item, not a commitment. Whether it earns its operational cost is measured on the adversarial set (§9), independently of D.
- **Manual.** Holds and clears per purpose, audited. A processing clear is distinct from an access clear (C5).

### 5.6 Modelling levels

| Level | Sensitivity | Processing eligibility | Rule |
|---|---|---|---|
| Tenant | Configured sensitive terms (existing) | Policy per purpose × destination, tier | Default Tier 0 |
| Destination | — | Configuration, retention terms, authorization reference, allowed purposes, data-scope limits | Configured ≠ authorized |
| Source (import batch / historical questionnaire) | — | `processing_authorization`: who authorized, the terms, which purposes; or `unknown` | Unknown → local |
| Imported answer version | Signals (L0, L1, manual), access `restricted` | Decision per purpose × destination | Signals only subtract |
| Cluster / knowledge assertion | Union of member signals (as the engine already does for lexicon flags) | **Eligible only if every member answer is eligible** | Conjunction over every input, extending C7 |
| Request | — | A permit per record, re-checked at send | Anchor checks need permits too (§8) |
| Knowledge revision (M4+) | Disclosure class (`03` §4) | Separate processing decision; disclosure eligibility is not processing eligibility | Both explicit |

**Should sensitivity and eligibility be modelled separately at each level? Yes.** They change for different reasons and are decided by different people:

- sensitivity changes with the content or the classifier;
- eligibility changes with policy, contracts and destinations.

Keeping them together is what produced C2 and C5.

## 6. Failure modes

| # | Failure | Effect | Control | Residual |
|---|---|---|---|---|
| F1 | Lexicon misses a sensitive wording (criterion 2) | Sent in Tier 2 | L1 and disclosed recall. The member conjunction helps only when another wording of the claim *is* flagged; in the formal runs every member of the leaked clusters was missed. Tiers 0, 1 and 3 do not depend on it | Tier 2 only, measured |
| F2 | Local model misses | As F1 | As F1 | As F1 |
| F3 | Policy misconfigured (wrong tier, wrong destination) | Over-sending | Two-person approval, a default of Tier 0, a policy diff shown before approval, and audit events | Human error |
| F4 | API key configured with no authorization | None: B2/B3 refuse | Configured ≠ authorized; test it | — |
| F5 | Stale decision after a policy, classifier, hold or content change | Sending under an old decision | Decisions keyed by input versions; adapter re-check (B3) | — |
| F6 | Text outside the permit enters the prompt (other records, metadata, customer names) | Leakage beside the permitted record | Request builder accepts only permit text; redaction; payload tests against digests | Redaction misses on unusual names |
| F7 | Anchor or other follow-up requests bypass eligibility | Leakage through a second call | Every call needs permits, whatever its phase (§8) | — |
| F8 | Logs, debug logs or caches hold text | Retention breach | Text not logged by default; debug logs short-retention and off (existing setting); evaluation cache git-ignored (existing) | Debug mode when enabled |
| F9 | Provider changes terms or model | Authorization no longer matches reality | Destination record carries terms and model; a change is a new authorization | Contract monitoring is organizational |
| F10 | Evaluation path transmits real data | Real data to a model | Corpus allow-list; synthetic only | Process discipline |
| F11 | Provider output is untrusted (prompt injection in imported text) | Wrong labels, not data leakage (no tools) | Existing T1 controls; output schema validation; anchor checks | Label quality (Q-A) |
| F12 | Policy too strict for the organization | No D benefit; users route around it by copying text into external tools | Clear tiers, measured residuals, an easy Tier 1 workflow | Organizational |
| F13 | Side channel: an ineligible reason reveals sensitivity to someone without `RESTRICTED` | Information disclosure | Reasons shown only to restricted viewers; others see "processed locally" | — |

## 7. Reviewer workload and grouping quality

Measured in the formal OOB runs, under D's implicit Tier 2 with the lexicon only:

| | regression | dev |
|---|---|---|
| Base clusters | 591 | 787 |
| Clusters withheld (lexicon-restricted) | 70 (11.8 %) | 105 (13.3 %) |
| Nominated pairs taking the rule fallback | 142 / 704 (20.2 %) | 268 / 1,536 (17.4 %) |
| Clusters sent | 403 | 594 |
| Sent clusters containing gold-restricted claims | 9 | 2 |
| D-only correct distinct-wording pairs | 72 | 185 |
| Review items, A → D | 716 → 600 (−16.2 %) | 1,273 → 958 (−24.7 %) |

What each tier would do, qualitatively. **These are not measurements, and nothing was run to estimate them.**

- **Tier 0.** D's gain is zero. Review items equal approach B/C on the same data. Today's product behaviour.
- **Tier 1.** D's gain is limited to pre-cleared wordings. Clearance is a review cost paid once per distinct wording, before grouping. The dev runs have 787 base clusters, so pre-clearing everything would cost more review than D saves (315 items). Tier 1 makes sense when organizations clear a curated subset, for example already-public answers.
- **Tier 2 with a stronger classifier (L1), or with the conjunction extended to holds and source authorization.** More clusters withheld, so less of D's gain. The loss is roughly proportional to the share of gain coming from newly withheld clusters. **This is the trade-off a future evaluation must measure on synthetic data:** the sensitive-recall gain against the grouping recall lost.
- **Tier 3.** D's measured gain applies, apart from holds.

**How ineligible items are handled.** They are not a new queue. They take the deterministic path already used for restricted clusters in D (`rule_fallback_restricted`) and appear in normal review, labelled `processed locally`. "Manual review when external inference is not permitted" therefore means:

- the review that would have happened anyway, without the model's help;
- not an additional step.

Reviewer workload rises only relative to D, never relative to today.

**Grouping quality.** Ineligible clusters cannot join model-formed groups. Under the clique rule that reduces recall, not precision: a withheld cluster can only stay separate.

## 8. Anchor verification: an independent safeguard (no change proposed)

**What it does** (`eval/m31/approaches.consolidate`, anchors = 6, frozen by Amendment 4):

1. Every nominated pair is adjudicated once.
2. Only Equivalent edges between non-restricted clusters are used for grouping.
3. Clusters are visited in descending occurrence order. Each unassigned cluster becomes a group **leader**.
4. The leader's Equivalent neighbours are considered in rank order. A candidate joins only if the adjudicator also labels it Equivalent with each of the group's **first six members** (`members[:6]`, the leader included).
5. A candidate that fails any check becomes an ambiguous review item, and the group is left unchanged.
6. There is no transitive expansion. A member's own neighbours are not pulled in.

**Why it is independent.** It does not trust a single Equivalent edge. It requires agreement across several pairwise judgements, which turns one wrong edge into a blocked join instead of a chained false merge.

- In the formal runs, the transitive closure of D's own Equivalent edges would have produced **2 material false-merge groups on each dataset**.
- The clique rule produced none (`M3.1-D-oob.md` §4.4).
- Cost: 2 and 28 extra requests, plus 3 and 12 ambiguous items. Of the dev items, 7 blocked correct paraphrases.

It is a grouping safeguard, not a data safeguard, and it is orthogonal to the processing policy.

**Limitations**

- **The first-six bound.**
  - Pair (mₐ, m_b) with a < b is checked if and only if a < 6 (0-based), that is, when the earlier member was among the first six at the time m_b joined.
  - In a group of n members, the pairs between members 7…n are **never checked**: (n−6)(n−7)/2 pairs. That is 1 pair at n = 8, 6 at n = 10 and 91 at n = 20.
  - An inconsistency confined to later members (7 and 8 being different assertions that are each Equivalent to the first six) can therefore pass.
  - Every member is still checked against the leader and five others, which makes this unlikely but not impossible. It is most plausible for broad, generic statements that many narrower wordings are Equivalent to.
  - **In the formal runs this limit never bound**: groups reached at most 4 (regression) and 5 (dev) clusters.
  - It would matter for larger corpora with many paraphrases of one statement. That is a reason to monitor group size, not evidence of a defect.
- **Correlated errors.** The anchor checks use the same model and prompt as the edges they verify. A systematic misjudgement, such as treating "all" and "most" as Equivalent, repeats in every check and is not caught. Anchors catch inconsistency, not consistent error. The scorer's material-false-merge metric and human review remain the controls for that.
- **Order dependence.** Membership depends on occurrence order and on which candidate reaches a group first. A different but equally valid partition might have been possible. This affects recall and reproducibility across corpus changes, not precision.
- **Recall cost.** A single non-Equivalent label from one anchor blocks a correct paraphrase (7 of 12 dev blocks).
- **More transmission.** Each anchor check is an extra request that carries two cluster texts. Under any processing policy, anchor checks need permits for both records like any other call (F7). In D today, restricted clusters never become candidates, so anchor checks never involve them. The lexicon-miss problem applies to anchor requests exactly as to nominated pairs.

**Suggested monitoring, if D ever reaches the product** (no mechanism change):

- report the maximum group size and the number of groups larger than 6 per run;
- report the unchecked pairs those groups contain;
- sample them for review.

## 9. Evaluation strategy

### 9.1 Two tracks, kept separate

| | Track A: adjudication quality (Q-A) | Track P: policy enforcement (Q-P) |
|---|---|---|
| Question | Does D group better than A/B/C? | Does the product send only what the policy allows? |
| Status | OOB evidence on dev and regression is preserved as is. API mode not evaluated. holdout2 sealed | Not started; no mechanism exists |
| Corpus | SynthCo dev / regression; holdout2 later, under its own approved protocol | A **new** synthetic policy corpus (§9.3); never holdout2 |
| Depends on the classifier? | Uses the policy as a fixed filter | Tests enforcement **with the classifier stubbed to miss everything**, then measures classifier recall separately |
| Criteria | The frozen §5 criteria, unchanged | The P-criteria below, frozen before any measurement |

Criterion 2 of the M3.1 design combined the two tracks ("no restricted claim is sent"). It stays as recorded, and failed. A future D evaluation should report criterion 2 **and** the Track P results, and should say which tier the run assumed.

### 9.2 Proposed validation criteria for Track P (to be frozen at review)

**Enforcement.** These must hold for any classifier, including one that never flags anything:

- **P1.** Tier 0: no outbound call for any purpose, across a property-based sweep of random workspace states (policies, sources, holds, destinations).
- **P2.** Tier 1: every outbound record has a processing clear by a person, for that purpose, at the current content digest.
- **P3.** Any tier: no record from a source whose authorization is `unknown` or missing, or does not cover the purpose, is sent.
- **P4.** Any tier: no held or access-restricted record is sent. This includes anchor or follow-up requests and records that are members of a sent cluster (the conjunction).
- **P5.** A configured destination with no recorded authorization for the purpose receives nothing.
- **P6.** Changing the policy, a hold, the content or the classifier version invalidates earlier decisions: a send attempted on a stale permit is refused at the adapter.
- **P7.** Every outbound call can be traced to decisions that name the policy version and reason. Every record in the payload has a permit whose digest matches the bytes sent.
- **P8.** No configured customer name, and no `customer_ref`, appears in any outbound payload, under the redaction test corpus.
- **P9.** Without `RESTRICTED`, ineligibility reasons reveal nothing beyond "processed locally".

**Classifier.** Measured and reported. These criteria do not authorize Tier 2 by themselves:

- **P10.** L0 recall and precision on the adversarial set's test split, with confidence intervals, reported per category (weakness admissions, customer commitments, customer identities, configured terms).
- **P11.** The same for L0 + L1, if L1 is built.
- **P12.** For Tier 2, the product displays the measured recall and the date measured. **No zero-leak claim is made for Tier 2.**

**Harness.**

- **P13.** The evaluation harness refuses any corpus not on the synthetic allow-list.

### 9.3 Corpora

- **Policy corpus (Track P).**
  - Synthetic workspace states: sources with mixed authorizations, holds, tiers, destinations, and clusters with mixed members.
  - Used by P1–P9. It needs no model and no paid inference: it runs against `FakeProvider` and checks what *would* have been sent.
- **Adversarial sensitivity set (P10–P11).**
  - New synthetic statements, written by someone who did not write the lexicon or read the holdout2 restricted texts: indirect admissions, hedged commitments, euphemisms ("a small number of customers have not migrated"), and customer names in unusual forms.
  - Split before anyone measures: tuning and test. Only the test split is reported.
  - Dev and regression leakage examples (the 9 + 2 clusters) may be included as **known cases** in tuning only, and reported as such.
- **holdout2** is untouched by both tracks.

### 9.4 What must not happen

- Lexicon or L1 tuning reported against the same statements it was tuned on.
- Any use of holdout2 before its own protocol is approved.
- Re-scoring D's preserved runs under a new policy and presenting that as a new D result. A re-scored view may be published as a sensitivity analysis, labelled as such, beside the original numbers.

## 10. Commercial viability (preserved; no new experiments)

The estimates in `M3.1-D-oob.md` §2 and §7 stand as **modeled, not measured**:

- about $0.007–0.033 per API call at list price;
- about $0.5–5 per 1,000 historical answers (half with batch pricing);
- one-time per library import.

No cost-optimization experiment or paid API test is proposed here.

What the policy architecture changes is **who can use D**, not what D costs:

- Tier 0 tenants get no D benefit.
- Tier 1 tenants get it only for cleared content.
- Tier 2 tenants accept a measured residual.
- Tier 3 tenants get the full measured benefit.

The commercial question for D therefore becomes how many target customers would accept Tier 2 or 3. That is a market question to answer with customers, not with experiments. The product stays fully useful at Tier 0 (W4: the workspace works fully with no AI provider).

## 11. Operational complexity

| Element | Operator burden | Notes |
|---|---|---|
| Processing policy and tiers | Low once set; two approvers per change | Defaults to Tier 0: nothing to do for local-only customers |
| Destination registry | Moderate: terms, region, model, authorization reference | Already planned for `integrations` |
| Source authorization at import | One choice per import batch or historical questionnaire (bulk-assignable) | Default `unknown`; local in every tier |
| Holds and processing clears | Proportional to Tier 1 use | Same UX pattern as restriction mark/clear |
| L1 local model | Model artefact, versioning, CPU/memory in the worker, re-classification on upgrade | Optional; measured before adoption (D5 pattern) |
| Decision log | Storage grows with records × purposes × policy changes | Retention class needed (T14); ids and reasons only, no text |
| Support and audit | Exportable report of what left the deployment and why | Needed for customer security reviews of the platform itself |

## 12. Recommended implementation plan (for review; not started)

Each phase has an exit gate. Only phases 1–3 are needed before any model call in the product. **None needs paid inference.**

- **Phase 0. Decide** (this review).
  - Approve or amend the concepts, tiers, defaults and P-criteria.
  - Resolve the `02` §7 vs §8 inconsistency (C2) in the design documents.
  - Decide the open questions in §13.
  - *Gate:* approved document; P-criteria frozen.
- **Phase 1. Model and policy, no transmission.**
  - Add tables: `processing_policies` (versioned, two approvers), `source_processing_authorizations`, `processing_holds` / clears, `processing_decisions`, and `integrations` with data-scope limits.
  - Add the pure eligibility function with enumerated reasons.
  - Add UI for policy, sources, holds and the decision report.
  - *Gate:* P1, P3, P5, P6 (decision level), P9 pass with `FakeProvider` and a classifier stub that misses everything. Authorization matrix tests extended.
- **Phase 2. Adapter and request builder.**
  - Build the `ai` package as designed in `02` §7, accepting only `ProcessingPermit`.
  - Add send-time re-check, redaction, the call log with permit ids, and the import-linter contract.
  - *Gate:* P2, P4, P6 (send level), P7, P8 pass under property-based tests.
- **Phase 3. Harness guard.**
  - Add the corpus allow-list to `eval/` before any export or request.
  - *Gate:* P13.
- **Phase 4. Classifier evaluation.**
  - Author the adversarial set (independent author, split frozen first).
  - Measure L0 (P10).
  - Optionally prototype L1 locally and measure it (P11).
  - *Gate:* reported recall with intervals. A decision on whether Tier 2 is offered at all, and with which classifier.
- **Phase 5. Re-evaluate D under the policy** (Track A, separate approval).
  - A new protocol amendment, written before any run, specifying the tier assumed, the eligibility function used as the filter, and the frozen §5 criteria.
  - OOB or, if later authorized, API mode. holdout2 only under its own approved protocol.
  - *Gate:* the frozen criteria. Criterion 2 is assessed as written, alongside the Track P results.

Phases 1–3 are useful even if D is never adopted. They are the foundation for every planned AI workload (interpretation, generation, SME translation), not only normalization.

## 13. Open decisions for the reviewer

1. Should Tier 2 exist at all, or only Tiers 0, 1 and 3? Removing Tier 2 removes the dependence on classifier recall entirely, at the cost of D's usefulness for tenants who will not accept Tier 3.
2. Cluster eligibility as a conjunction over all member answers and every input (recommended; it extends what the engine already does for lexicon flags). The alternative is per-wording eligibility with the representative chosen among eligible members, which gives more D benefit but makes it harder to reason about what was sent.
3. Should customer-name redaction be mandatory in every tier, or configurable in Tier 3?
4. Is source authorization assigned per import batch (simpler) or per historical questionnaire (more precise)?
5. Who may approve a policy change: administrator + compliance (recommended), or any two administrators?
6. Is L1 worth investigating now, or after Phase 4 shows whether L0 recall is acceptable for any tenant?

## Appendix A. Synthetic-data confirmation of the committed D artifacts

Checked on 2026-12-07 over the 248 committed D artifact files (3.4 MB: requests, exports, raw predictions, manifests, results and analyses under `eval/m31/runs/oob-*` and `docs/evidence/m3.1/`):

- **Secrets.** No API key, token, private key or credential patterns.
- **Contact details.** The only email address is the synthetic `security@synthco.example`. There are no URLs or IP addresses.
- **Provenance.** All 1,978 request texts across the 5 runs occur verbatim in the generated SynthCo corpus (0 exceptions).
- **Names.** All named entities are fictional: SynthCo, its products Atlas, Beacon and Comet, the provider Nimbus Cloud, and customers named "*-Synth".
- **Restricted texts.** The gold-restricted statements in these files were already committed in the synthetic generator (`eval/synthco/heldout.py`) and in earlier evidence. They describe fictional weaknesses of a fictional company.

No actual customer information, secrets or other non-synthetic sensitive material was found.
