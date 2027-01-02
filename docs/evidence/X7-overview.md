# X7 — Overview, library and one vocabulary

Status: **Tested** on synthetic data. Not Independently verified (D19).

## 1. Overview

| The question | How it is answered |
|---|---|
| What needs me? | *Needs you*: only work that exists and that this person may do. Files an import couldn't read, a library to build, drafted answers, flagged or contradicted statements, statements waiting for approval, decisions, overdue reviews, a questionnaire that only has to be sent. Each line opens exactly that work |
| Where was I? | The question this person last worked on, or else the most urgent questionnaire |
| What is blocking? | Each line says what doesn't happen until it is done |
| What can I do next? | *Import past answers* and *New questionnaire* are always there |

Open questionnaires are overdue, coming up, or have no due date. A new workspace shows three ways to start.
A part that fails to load is named, and never reads as "nothing to do".

**The reported defect** (3,762 past answers and an unresolved import described as an empty workspace) came
from looking only at live questionnaires. The case is a test: answers and a waiting file with no live
questionnaire give two things to do.

![The Overview](x7/shots/overview.png)

## 2. Answer library

The statement comes first, then whether it can be used. The four counters became views of the work, with
amounts: waiting for approval, possibly wrong, contradicting, review overdue. Search, view and open statement
are in the address, so links lead to filtered work and *Back* returns to it.

Three dead ends were found while walking the pages, and closed:

- A statement shared *case by case* said it needed permission for the questionnaire, and nothing on screen
  could give it. It can now be allowed from the editor, by someone who may approve, for that questionnaire
  only. Offered only where nothing else is missing, so an absent NDA can't be waved through.
- Two statements that contradict each other are both kept out of answers, and only their own pages said so.
  They are now counted, listed, and shown with each other's wording.
- Suggestions accepted before X5 never became statements. They are counted and added as drafts in one step,
  and still need both approvals. Those with restricted sources are named only to people who may read them.

## 3. Words

The terms in `15-product-experience.md` §3 replace the old ones on every screen and in the server's messages.
Internal names, event names and error codes are unchanged.

## 4. Found by the tests and fixed

- Creating a statement left its dialog open: two changes to the address in the same moment undid each other.
  All four pages that keep their state in the address now share one way of changing it (`address.test.tsx`).
- At 1,100 px the arrows for the next and previous question slid under the side panel. They are now beside
  the question, and a browser test checks that no control of the answer leaves its column.

## 5. Checks

| Check | Where |
|---|---|
| What is listed, in which order, where each line leads, and that nobody is asked for what they may not do | `Overview.test.ts` |
| Each view lists exactly what it counts | `test_knowledge.py` |
| Permission for one questionnaire is offered only where it is all that is missing | `test_knowledge.py`, `e2e/m4.spec.ts` |
| Suggestions accepted earlier are added once, and restricted ones aren't revealed | `test_knowledge.py` |
| First run, and a workspace with imports, decisions and drafts, light and dark with accessibility checks | `e2e/m1.spec.ts`, `e2e/m3.spec.ts` |
| The library from the keyboard, light and dark with accessibility checks | `e2e/m4.spec.ts` |

Viewed at 390, 1024, 1100, 1280 and 1440 px, light and dark (`x7/shots/`).

## 6. Measures across X1–X7

| Measure | Value | From |
|---|---|---|
| Steps to a first import | 2 (drop, *Import*); 5.7 s for 46 files | X3 |
| Decisions per 1,000 past answers | 37 with AI, 56 with rules only, 133 in the reported run | X4, X8 |
| Actions per decision that is ready to confirm | 3, or 4 when the audience isn't known | X5 |
| Actions from a new workspace to the first usable statement | 11, in 16 s of the product's own time | X8 |
| Actions per question the library has answered before | 2 | X8 |
| Keys to accept a good draft | 1 | X1 |
| Merged statements that mix claims, held out | 4 of 169 and 3 of 79 | X4 |
| Contradictions side by side, held out | 51 of 56 and 25 of 27 | X4 |
| Unauthorized disclosures in tests | 0 | all suites |
| Spent on AI providers | $0 | |

Not measured: how long a person needs, and quality and cost with the real provider.
