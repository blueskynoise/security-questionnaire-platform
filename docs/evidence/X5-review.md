# X5 — Guided review

Status: **Tested** on synthetic data. Not Independently verified (D19).

One decision is one subject: what past answers said about it, on one page, with the evidence first.

## 1. Before and now

| | Before | Now |
|---|---|---|
| Reachable suggestions | The first 100 | All; the list loads as it scrolls, and a test walks to the last one |
| What is on top | The newest or most frequent wording, by id | What matters most: conflicts, expert input, outdated, scope, several answers, ready; then how many questionnaires asked |
| Evidence and disagreement | Below the buttons | Above them. Each wording with its customers and dates, and the differing words marked |
| From a suggestion to a usable statement | Three screens: accept it, draft it, approve it twice | One screen. Wording, *Accurate today* and *OK to share* are still three separate records |
| Conflicting answers | A list of related items | Side by side, nothing chosen in advance. Two that disagree can't both be added for the same thing |
| Mistakes | Permanent | *Undo*, until someone has built on the result |
| Not now | "Defer" | *Later*, or *Ask someone*: the question, whom it was put to, and a *Waiting* list |
| Several at once | Accept in bulk | Put aside or keep in past answers in bulk. Never approve in bulk |

![Conflicting answers](x5/shots/conflict-dark.png)

## 2. Keys

`j`/`k` move, `1`–`9` pick a statement, `e` edit the wording, `a` accurate, `s` OK to share, `⌘⏎` save and go
on, `l` later, `q` ask someone, `u` undo, `x` select.

A decision that is ready to confirm takes four actions when nobody has said yet who may see the statement
(audience, `a`, `s`, `⌘⏎`), and three when the audience is known. Nothing is ticked in advance, whatever a
model suggested, and a sharing approval is refused until somebody says with whom and where it applies.

## 3. Checks

| Check | Where |
|---|---|
| Using a statement alone makes a draft and nothing more; accuracy and sharing are recorded separately | `test_review.py` |
| Two-person approval still needs two people | same |
| Conflicting statements can't both apply to the same thing unless a person says both are true | same |
| Undo opens the decision again and refuses to discard later work | same |
| An old page can't overwrite a newer decision | same |
| Bulk never adds, skips disagreement, and skips what somebody decided since | same |
| Restricted wording stays hidden and undecided without access; the audit trail holds no wording | same |
| The evidence is above the confirmations; neither is ticked; the whole queue from the keyboard | `e2e/m3.spec.ts` |
| Order, categories, suggested choices | `review.test.ts` |

## 4. Limits

- *Ask someone* records the question and waits. Nothing is sent: asking experts inside the product is M6.
- How long a person takes per decision has not been measured with people.
