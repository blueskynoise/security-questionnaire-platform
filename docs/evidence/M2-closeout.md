# M2 closeout

- **Date:** 2026-12-05
- **Scope:** the five closeout items the product owner raised after the M2 report, a review of the 20 M2 decisions against previously approved requirements, and M2 status by verification category.
- **Preserved:** `M2.md`, its screenshots (`m2/`) and the review record are unchanged except where this note says a decision was superseded.

## 1. Closeout items

| # | Item | Outcome | Evidence |
|---|---|---|---|
| C1 | An approved answer with no valid destination must not silently disappear from a **completed** export | **Changed.** A non-empty approved response or explanation that has no authorized column, or belongs to a question with none (including follow-ups added in the app), now **blocks a completed export** (`no_destination`) until either the mapping gives it a column, or an approver or administrator records a decision to leave it out (`not_exported` acknowledgment with a reason, bound to that answer version, audit event `export.value_acknowledged`). A working copy only warns. A new approved version voids the decision. The export dialog offers "Leave out of the file" with a reason field. This supersedes M2 decision 19 | `tests/test_m2_closeout.py`: `test_completed_export_needs_a_destination_or_a_recorded_exclusion`, `test_follow_up_questions_also_need_an_exclusion_decision`; migration `0004_m2_closeout` |
| C2 | Browser Back with a failed or unsaved edit | **Resolved.** The app now uses a data router (one catch-all route; the existing route tree is unchanged), so `useBlocker` holds every in-app navigation away from the workspace, **including Back and Forward**, while an edit has failed to save or conflicts. A dialog offers "Stay on this page" or "Leave and discard". Selection changes (search string only) are never blocked. Dirty edits are still saved on the way out; closing or reloading the tab still triggers the browser's own prompt. The click-capture workaround from the review fix is removed | e2e "a concurrent edit is caught…": a nav link and `history.back()` both open the dialog; staying keeps the page; axe passes on the dialog |
| C3 | Formula acknowledgments must not bypass unrelated authorization or approval requirements | **Verified; no defect found.** An acknowledgment needs an approved question (409 otherwise), covers exactly one check for one slot of one answer version, and leaves every other check in force. Tested: an acknowledged formula is still not written while it is only a draft; V2 (unresolved questions) still blocks a completed export; V8 still blocks the same text; reopening and re-approving identical text needs a new acknowledgment; `internal_reference` and `not_exported` acknowledgments don't clear V7; an exclusion decision for a slot that has a column doesn't stop it being written. Write authorization (V5) is enforced at plan time from the mapping alone and no acknowledgment kind is consulted there | `test_formula_acknowledgment_cannot_bypass_other_requirements`, `test_acknowledgment_kinds_are_not_interchangeable`; existing `test_formula_like_answer_blocks_until_an_approver_acknowledges` (compliance gets 403) |
| C4 | Completed exports cannot be generated from a version other than the approved one | **Verified, and hardened.** Values are read only from `approved_answer_version_id`, and V1 blocks when it differs from the current version. Two changes: (a) generating now holds the questionnaire's question rows `FOR SHARE` until the export is stored, so a concurrent reopen or save (which take them `FOR UPDATE`) waits instead of interleaving; (b) the export record stores the exact version written for every question (`validation_report.approved_versions`), so the guarantee is auditable after the fact | `test_export_records_the_approved_version_of_every_question`; `test_a_version_other_than_the_approved_one_blocks_the_export` (state forced in the database, since the API can't produce it); `test_generating_holds_the_questions_against_a_concurrent_reopen` |
| C5 | Track the deferred persistence decision for M4 | **Tracked.** `09-roadmap.md` M4 scope and acceptance criteria now name the persistence decision control explicitly (four values, events, which values create drafts, `archive_only` still creates nothing) | `docs/09-roadmap.md` M4 |

## 2. The 20 M2 decisions against approved requirements

Checked against the approved decision register (10 §3.1), the product requirements (01), the format subsystem specification (11) and the data model (03).

| # | Decision (short) | Conflict? | Note |
|---|---|---|---|
| 1 | Raw request body upload | No | |
| 2 | Re-uploading the same file is allowed (sha256 not unique) | **Deviates from 03** (`documents.sha256 UNIQUE`); no approved decision conflicts | Duplicates are detected and reported (`duplicate_of`). M3 counts them once for recurrence (D6). 03 is updated in M3 to say duplicates are linked, not rejected |
| 3 | Prefilled values become an unapproved `prefilled` version; approving one creates a manual copy | No | D13 ("answers present in an imported template never count as approved") holds: nothing is approved without an explicit approval, and the approval binds to a version the organization authored |
| 4 | An empty slot never erases customer content silently (block or explicit clear) | No | Consistent with D16 and INV-15 |
| 5 | Editing a resolved question needs an explicit reopen | No | |
| 6 | Adapter chosen by confidence; doubts stored generically | No | |
| 7 | Formula and internal-reference values need an approver or admin acknowledgment | No | Matches D12 and the R1 working default (R1 still awaits a policy owner) |
| 8 | Source records keep spans and hashes, not a raw copy of each row | **Deviates from 03** (`source_records.raw JSONB`); no approved decision conflicts | Keeps one copy of customer content (the immutable original), which makes retention (D11) and deletion simpler. Question and answer wording is stored on questions and answer versions |
| 9 | Turnaround from `received_at` if given | No | Matches 07 Q6 |
| 10 | Autosave; leaving sends pending saves | No | Leave protection extended (C2) |
| 11 | Hand-assigned answer columns start unauthorized | No | |
| 12 | Detection doubts need an explicit tick | No | Matches D15 |
| 13 | Follow-up questions are never written into the file | **Adjusted** | Still never written, but under C1 a completed export now needs a recorded exclusion decision for each approved follow-up answer |
| 14 | Sticky selection under filters | No | |
| 15 | Keyboard map | No | |
| 16 | Compose smoke covers M2 | No | |
| 17 | A response is required when the template lists allowed values | No | Implements 11 §5.4 V2 |
| 18 | Dates need a time-zone offset | No | |
| 19 | Approved content with nowhere to go is a warning, not a block | **Yes: conflicts with the product owner's closeout requirement** | **Superseded by C1** (block for completed exports unless excluded by a recorded decision) |
| 20 | F8 counts completed exports only | No | Matches 07 F8 (coverage over completed exports) |

## 3. M2 status by verification category

The categories are distinct and none implies the next. An independent automated review is a separate form of review, not human verification.

| Category | M2 status | Evidence |
|---|---|---|
| Implemented | **Yes** | Commits listed in `M2.md`, plus this closeout |
| Automated tests passed | **Yes** | Backend (pytest), frontend unit tests, Playwright e2e with axe; CI runs on every push (see Commits) |
| Deployed integration tests passed | **Yes** | Compose smoke test in CI: import, approve and export in the deployed image; backup and restore with byte-identical originals and exports (`docs/operations/compose-smoke-test.md`) |
| Independent automated review completed | **Yes** | A reviewer agent in a separate context reviewed the M2 range; findings and fixes in `M2.md` "Code review in a separate context" |
| Human acceptance review completed | **No** | Awaiting the product owner. Nothing in this repository is marked "Independently verified" in the D19 sense |
| Real-world compatibility established | **No** | No reimport into any customer platform has been tested; exports are labelled "Structure preserved" only (D17) |
