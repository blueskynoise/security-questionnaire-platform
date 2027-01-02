# X2 — AI setup one person can finish

Status: **Tested** on synthetic data. Not Independently verified (D19). No provider request was made.

## 1. What it took before, and now

Counted on a workspace with one import, approved statements and one questionnaire, from no AI to a first
draft. The server's key is set in the hosting platform in both cases.

| | Before | Now |
|---|---|---|
| Separate saves | 6: provider, policy, questionnaires, imports, statements, spending limit | 1 |
| Confirmations | 4 | 1, which states everything that may be read |
| Again for each new questionnaire, import or approved wording | Yes | No |
| How missing pieces are found | One refused request at a time | One list, before anything is tried |
| Spending limit to set | Yes, $0 by default | None; the deployment's limit is shown |
| Asking for more than the deployment allows | Accepted, then silently capped | Refused, naming the limit that applies |
| Keeping one record from the AI | Find its UUID and place a hold | *Stop* beside its name |

## 2. Checks

| Check | Where | Result |
|---|---|---|
| An unconfirmed setup changes nothing, not even the connection | `test_ai_setup.py` | Pass |
| One confirmed step makes drafting ready, and covers questionnaires added later | same | Pass |
| Permission to build the library never authorizes drafting, and the reverse | same | Pass |
| Revocations, holds and narrower authorizations win over the standing permission | same | Pass |
| Only approved wording in force is covered; a new revision is not | same | Pass |
| Permission for AI is the policy's own decision: statements under NDA can be left out as a class, internal ones are by default, restricted and undecided ones are never covered | same | Pass |
| Single statements can be stopped, or allowed for one wording; a restricted one cannot be allowed | same | Pass |
| The confirmation describes the policy that will apply, including what was chosen in Advanced | same | Pass |
| Flagged answers stay withheld; one-by-one mode ignores the standing permission | same | Pass |
| Everything missing is listed at once, each with its fix | same | Pass |
| The connection test sends no workspace content and records only codes | same | Pass |
| Every new route declares its permission | `test_authz_matrix.py` | Pass |
| The boundary's own guarantees are unchanged | `test_processing_boundary.py` | Pass |
| The journey in a browser, with accessibility checks in light and dark | `e2e/m5.spec.ts` | Pass |

Viewed at 1100, 1280 and 1440 px. `x2/shots/` holds the page and the confirmation.

## 3. Limits

- *Test connection* has not been run against the real provider: this environment's key is restricted by
  network policy. Its handling of each provider error is tested with the SDK's own error types.
- *OK to share* no longer allows use by the AI provider, as it did in the first version of this page. The
  workspace's policy decides that (`12-data-processing-policy.md` §2.1, evidence X9 §3).
