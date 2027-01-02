# 13 — Knowledge lifecycle and authorization (M4, as built)

This document describes the governed knowledge corpus as implemented in M4. Where it differs from the earlier design in `03-data-model.md` §2–§4, this document describes the code. Source modules:
- `backend/sqp/knowledge/service.py`: lifecycle and writes;
- `eligibility.py`: the pure decision function;
- `retrieval.py`: the only way answering reads knowledge;
- `read.py`: the corpus browser, which answering may not import;
- `citations.py`: citations and the derived disposition.

On screen the corpus is the **Answer library**, an item is a **statement** and a revision a **version**; `15-product-experience.md` §3 has all the words.

All examples and tests use synthetic data. The production corpus starts empty (AC 16).

## 1. What a knowledge item is

A knowledge item is a reusable statement. It has two parts.

The **item** is stable and mutable:
- `display_id` (KN-0001…);
- `status`;
- `maintenance ∈ {on_demand, maintained}` (default `on_demand`);
- `owner_id?`, `review_interval_days?`, `topic?`;
- `last_verified_at?`;
- pointers to its `latest_revision_id` and its `approved_revision_id?`.

A **revision** is append-only. It holds every material field:
- `statement`, `assertion_kind`, `limitations`;
- `applicability ∈ {unknown, general, scoped, customer_specific}`, `scope_ids`, `customer_refs`;
- `disclosure ∈ {unknown, external, nda, internal, restricted}`, `nda_authorization`, `nda_customer_refs`, `disclosure_restrictions`.

A database trigger rejects UPDATE, DELETE and TRUNCATE on `knowledge_revisions`, `knowledge_approvals` and `knowledge_sources` (`sqp_processing_append_only`).

Owner, maintenance strategy, review interval and topic are item metadata. Changing them never creates a revision and never touches approvals.

**Unknown stays unknown.** New drafts start with `applicability = unknown` and `disclosure = unknown`, and unknown grants nothing (§4). No field is inferred from where a statement came from.

## 2. Lifecycle

```
            ┌──────────── revise (new revision; the approved one stays in force) ───────────┐
            ▼                                                                                │
 create ─▶ draft ──both approvals on the latest revision──▶ approved ──suspend──▶ suspended ─┤
            │  ▲                                              │  ▲                  │        │
            │  └── revise ── rejected ◀── a rejection,        │  └── reinstate ─────┘        │
            │                (only while nothing approved)    │      (a reconfirmation)      │
            └──────────────────────── archive ────────────────┴─────────▶ archived ──reactivate──▶ draft
                                                                         (consolidated items are archived
                                                                          with a pointer to their target)
```

- **Create.** Four routes create an item, and every one creates a *draft*. Nothing is approved automatically.
  - Manual creation.
  - From an *accepted* historical candidate. The candidate must be in an accepted state, and each candidate makes at most one draft.
  - From explicitly selected historical answers. The operator writes the statement themselves, because earlier wording is not authoritative.
  - From a completed live answer, through the persistence decision (§7).
- **Revise.** A revision is accepted only when `base_revision_id` is the current latest revision (optimistic concurrency, `revision_superseded`). Saving with no material change creates no revision. While a revision is pending, the previously approved revision stays in force for retrieval, so editing never leaves a gap.
- **Approve.** The latest revision is approved when it has both an **accuracy** approval and a **disclosure** approval (§3). The item then becomes `approved`, and `approved_revision_id` moves to that revision. Approving a new revision resolves the item's open reverification flags as `revised`.
- **Reject.** A rejection is recorded against the revision. The item moves to `rejected` only if no revision of it is approved. If one is, the approved revision stays in force. A rejected item can be revised, which returns it to `draft`, or reactivated.
- **Suspend.** This is allowed from `approved` only, with a reason. It removes the item from use immediately. Approvers can suspend because suspending only narrows use.
- **Reinstate.** This needs `KNOWLEDGE_APPROVE`. Reinstating counts as a reconfirmation, so it updates `last_verified_at`. If the approved revision lost its approvals, the item returns to `draft` instead. Reinstatement is refused while a confirmed contradiction applies (§6).
- **Archive and reactivate.**
  - Archiving retires an item and keeps its history.
  - Reactivating returns an archived or rejected item to `draft` on a **fresh copy of its latest revision**. Approvals recorded before reactivation therefore do not count, and earlier approvers can approve again (review finding 1).

## 3. Approvals

- An approval names one revision, one kind (`accuracy` or `disclosure`) and one decision (`approved` or `rejected`). Approvals are append-only.
- For each person and kind, that person's latest decision counts. A later rejection by the same person withdraws their approval. A rejection by someone else does not remove another person's approval.
- **Material edits invalidate approvals by construction** (D7): a new revision starts with none.
  - Exception: when only disclosure fields changed (disclosure, NDA authorization, NDA customers, restrictions), the accuracy approvals are **carried** to the new revision. Each carried row records the decision it came from (`carried_from_id`).
  - Accuracy fields are statement, assertion kind, limitations, applicability, scope and customers.
- A **disclosure approval** is refused while any of these is unknown: disclosure, NDA authorization (for `nda`), or applicability.
- **Separation of duties** is off by default. It can be turned on for every item (`approvals.require_separate_approvers`) or for chosen disclosure classes (`require_separate_approvers_for_disclosure`). When it applies, the same person cannot give both approvals (`separation_required`).
- If the approval that would complete the pair meets a confirmed contradiction in an overlapping scope, it is refused (`contradiction_unresolved`).
- Decision and revise both lock the item row.

## 4. Eligibility

`eligibility.evaluate(revision, item, questionnaire, now, freshness_policy, approval_policy)` is pure: no database, no clock and no I/O. An import-linter contract enforces this. It returns **every** failing reason, not only the first. In checking order:

| Reason | Meaning |
|---|---|
| `not_approved` | The item is not `approved` (draft, suspended, archived, rejected) |
| `not_current_revision` | This revision is not the item's approved revision |
| `accuracy_unapproved` / `disclosure_unapproved` | A required approval is missing |
| `separation_required` | Separation applies and one person gave both approvals |
| `disclosure_unknown` | Disclosure was never classified |
| `not_external` | `internal` or `restricted` |
| `nda_required` | `nda` and the questionnaire has no NDA in place (`nda_in_place ≠ yes`; unknown counts as no) |
| `nda_authorization_unknown` | `nda` and nobody said who may receive it (D8: an NDA alone is not authorization) |
| `nda_customer_not_authorized` | `listed_customers` and this customer is not listed, with no grant for this questionnaire |
| `nda_grant_required` | `case_by_case` with no grant for this questionnaire |
| `restriction_grant_required` | Free-text restrictions with no grant for this questionnaire |
| `applicability_unknown` | Where the statement applies was never said |
| `customer_unknown` / `customer_mismatch` | Customer-specific, and the questionnaire's customer is unknown or different (compared case-insensitively on a normalized key) |
| `questionnaire_scope_unknown` / `scope_mismatch` | Scoped, and the questionnaire has no scope or a scope the statement does not cover |
| `needs_reverification` | An open reverification flag |
| `contradiction_unresolved` | A confirmed contradiction with another approved item in an overlapping scope |
| `stale` | Past its review date (§5) |

Disclosure grants are per questionnaire, given by an approver with a reason. They never carry over to another questionnaire or customer. The editor offers *Allow here…* beside a statement only when a missing grant is all that keeps it out: an unknown NDA, a missing approval or an overdue review is settled where it belongs.

The tests cover the full truth table:
- the baseline and each condition on its own;
- NDA and separation tables;
- a Hypothesis property: unknown grants nothing, and eligibility implies every condition.

## 5. Freshness

Freshness is **derived**, never stored as a flag:
- `review_due_at = last_verified_at + effective_interval`. The effective interval is the item's `review_interval_days` if set; otherwise the workspace default for its maintenance strategy (on demand 365 days, maintained 180).
- `stale` means `now > review_due_at`. An item that was never verified is reported as `never_verified` and is not eligible.
- **What verifies:**
  - an accuracy approval of the revision **already in force**;
  - the approval of a new revision, when someone actually confirmed its accuracy;
  - an explicit reconfirmation;
  - reinstatement;
  - resolving a flag as `verified`.
- **What does not verify:**
  - an accuracy approval of a pending revision: the old revision stays in force and stays as fresh as it was (review finding 2);
  - a revision approved on a carried accuracy approval only;
  - retrieval, insertion or reuse (INV-10, AC 13);
  - metadata changes.
- Changing the maintenance strategy or review interval of a **stale** item so that it would become current is refused (`reconfirm_first`). Shortening an interval is always allowed (review finding 9).

## 6. Relations, flags and consolidation

- **Relations.** These are human-confirmed links between two items: `contradiction`, `overlap`, `scope_difference`, `historical_change` or `duplicate`. The "related items" list is a deterministic word-overlap heuristic. It is labelled heuristic in the API and the UI and never merges anything. A confirmed contradiction blocks both items wherever their approved scopes overlap. Unknown applicability overlaps everything.
- **Reverification flags.**
  - A person opens a flag and names the trigger: `source_conflict`, `owner_correction`, `scope_changed`, `renewed_demand` or `manual`.
  - **No flag is opened automatically in M4.** Review expiry is handled by derived staleness (§5), not by a flag. Opening flags automatically on owner change, scope change, conflicting new answers or renewed demand is deferred (see the M4 evidence note).
  - An open flag makes the item ineligible.
  - Resolutions: `verified` (a reconfirmation), `revised`, `suspended`, `dismissed`.
- **Consolidation.** Folding items into a target archives each folded item with a pointer to the target. Its sources are copied to the target and marked as coming through it, so provenance is never lost. The target's statement does not change. Restricted material (a restricted revision or restricted historical sources) can be folded only into a restricted target (review finding 4).
  - Known gap: processing holds on a folded item do not follow it to the target.

## 7. Answering with knowledge

- **Retrieval is the only path.**
  - `retrieval.for_questionnaire` and `retrieval.recheck` evaluate eligibility for one **live** questionnaire.
  - They return `EligibleStatement` values, which only that module can construct (issuer token).
  - An import-linter contract forbids `sqp.questionnaires`, `sqp.ai` and `sqp.processing` from importing the corpus browser.
  - Only the approved revision of an approved item is ever a candidate.
  - Ranking only orders. What rests on answers to this same question, word for word, comes first; then meaning or shared words (D5). Restricted answers don't count for this, whoever asks, so the order reveals none.
  - An item whose latest or approved revision is restricted is not offered to a reader without restricted access (review finding 8).
- **Insert.** Inserting re-checks eligibility immediately before use. It appends the statement to the draft and records a citation (`answer_citations`) on the new answer version.
- **Citations.**
  - A citation is carried to later versions only while its statement is still in the answer word for word.
  - Approving an answer re-checks every citation. A citation whose revision is no longer approved, or no longer eligible for this questionnaire, blocks approval.
  - `knowledge.used` is emitted once per item, when the citing answer is **approved**, never on retrieval or insertion.
- **Disposition** is derived, never a required field:
  - one cited statement that covers every sentence: `answered_from_knowledge`;
  - several cited statements, or one plus the operator's own wording: `answered_by_composition`;
  - no citation: the question's own status (manual, N/A or restricted).
- **Persistence decision at approval** (deferred from M2):
  - `archive_only` is the default. It creates nothing and no maintenance obligation.
  - `reuse_on_demand` and `promote` create a draft, on demand or maintained respectively. The applicability is `unknown`, and the questionnaire's customer is shown only as a *suggestion*.
  - `update_existing` proposes a new revision of a chosen item:
    - It is refused when the item changed since it was picked (`target_base_revision_id`), or when the item already has a pending revision.
    - The proposal never inherits applicability or disclosure. A restricted item stays restricted (review finding 6).
  - Keeping an answer as knowledge needs `KNOWLEDGE_EDIT`.

## 8. Who can do what

| Action | Roles (default) |
|---|---|
| Read the corpus | all staff roles (`KNOWLEDGE_READ`); SMEs have no corpus access |
| Create, revise, metadata, relations, flags, consolidate | admin, compliance (`KNOWLEDGE_EDIT`) |
| Approve (either kind), reconfirm, reinstate, grants | admin, compliance, approver (`KNOWLEDGE_APPROVE`) |
| Suspend | admin, compliance, approver (`KNOWLEDGE_SUSPEND`) |
| Archive, reactivate | admin, compliance (`KNOWLEDGE_RETIRE`) |

Two grants are layered on top of the roles:
- **Restricted access** is required to see any item whose latest or approved revision is `restricted`. Without it the item does not exist for the reader (404, not 403). For an item that is visible, the reader still does not see:
  - restricted intermediate revisions, their decisions and their grants (only a count is returned);
  - the identity or notes of restricted neighbours in relations;
  - consolidation pointers;
  - contradiction details;
  - "already drafted" details (review findings 3, 5).
- **Curation access** is required to see historical sources and candidates. Restricted historical sources additionally need restricted access.

The authorization matrix test (`tests/test_authz_matrix.py`) covers every knowledge route.

**External AI processing is independent of disclosure** (AC 9). A knowledge revision sent to a provider needs a digest-pinned record authorization (`Ref("knowledge_revision", id)`) under the D27 boundary. An `external` disclosure class authorizes nothing for processing, and a processing authorization authorizes nothing for disclosure.

## 9. Events

The events record ids, counts, kinds and reason codes, and **never statement text** (tested):
- `knowledge.item_created`, `knowledge.revision_created` (changed field names), `knowledge.approval_recorded` (kind, decision, carried), `knowledge.revision_approved`;
- `knowledge.status_changed` (from, to, reason_code), `knowledge.verified` (basis), `knowledge.reactivated`;
- `knowledge.owner_changed`, `knowledge.maintenance_changed`, `knowledge.review_interval_changed`, `knowledge.topic_changed`;
- `knowledge.consolidated`, `knowledge.relation_recorded`, `knowledge.relation_withdrawn`, `knowledge.disclosure_granted`, `knowledge.disclosure_grant_revoked`, `knowledge.update_proposed`;
- `reverification.opened`, `reverification.resolved`, `knowledge.used`, `answer.persistence_decided`.

Metrics K3, K6, K7, K8 and H6 (`07-metric-definitions.md`) are computed from these events.
