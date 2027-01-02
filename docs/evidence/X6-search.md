# X6 — Search that finds answers

Status: **Tested** on synthetic data. Not Independently verified (D19).

## 1. Before and now

| | Before | Now |
|---|---|---|
| `⌘K` | Finds screens, and lists some that aren't built | Approved statements, open decisions, past answers, questions being answered, questionnaires, and actions. Unbuilt areas are gone |
| "backup retention", demonstration workspace | Nothing | 1 open decision and 91 past answers in 29 wordings |
| The same sentence given 30 times | 30 results | One, with how often, to how many customers and when |
| "pentest", "MFA", "SOC2" | Literal matches only | Also their usual equivalents |
| No exact match | An empty page | The closest answers, labelled as closest |
| While answering | Open another page | *Past answers* beside the editor; *Start from this* puts the wording in a draft |
| Coming back | The search is gone | Words, filters and place are in the address |

Each result says what it may be used for: *Approved*, *Approved, under NDA*, *Internal only*, *Review
overdue*, *Suspended*, *Flagged*, *Draft*, *Restricted*, or a past answer, which is never an approved one.

![One search for everything](x6/shots/search-everything.png)

## 2. What people may find

Every section checks its own right and is absent without it: past answers and decisions need access to past
answers, and restricted wording needs restricted access. Without it, restricted answers leave no trace, not
even in a count. Marking a result restricted applies to every answer it stands for.

Found by the full test run and fixed: a person who still had a temporary password could search. They now
have to change it first, as on every other page.

## 3. Checks

| Check | Where |
|---|---|
| Equivalents; an unfinished last word; nothing typed can change the query | `test_search.py` |
| Equal wordings once, with their counts; closest answers only when nothing matches, and named so | same |
| One search over all five kinds; a section without the right to it is absent | same |
| Restricted answers leave no trace; restricting a result restricts all it stands for | same |
| A temporary password opens nothing | `test_review_regressions.py` |
| From the palette to the grouped results and back; from a past answer to a draft, never an approved answer | `e2e/m3.spec.ts` |

## 4. Limits

- Search works on words and a fixed list of equivalents. It doesn't understand a paraphrase. Search by
  meaning is used for drafting and for the statements beside the editor, where it is turned on.
- *Recent* places are remembered in the browser, as ids only, so they don't follow a person to another one.
