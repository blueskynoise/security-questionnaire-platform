# X8 — Independent review and a walk through a new workspace

Status: **Tested** on synthetic data. Not Independently verified (D19): a separate session reviewed the
code of X1–X7 without the author's conclusions, and the author fixed and tested what it found.

## 1. What the review found

Twenty findings, each reproduced by the reviewer. All are changed. A test covers each unless the table says otherwise.

| | Finding | Now |
|---|---|---|
| 1 | *Add as drafts* could show restricted wording to people without that access, when a reviewer had put it in themselves | What a suggestion says counts as well as where it comes from |
| 2 | A question put to somebody was lost when the library was updated | Its number, note and person stay, also when decisions join |
| 3 | An approval confirmed late moved a person who had gone on, and their next letters acted as shortcuts on another question | Only the question that was approved moves on |
| 4 | A late reply pulled people back to a page they had left | A page that is gone no longer changes the address |
| 5 | Deciding during an update could deadlock and end the whole build | One locking order, and a job ended by the database runs again |
| 6 | A group action overwrote newer decisions | Each one is checked against what was on screen; the rest are named |
| 7 | A rules-only build stopped before it began stayed "stopping" for ever | It is over at once. So is one whose worker went away |
| 8 | *Undo* of *Start from this* did nothing once the text was saved | It works, and never removes what was written since or reaches into an approved answer |
| 9 | After an upgrade AI showed as on, and read nothing new | The page says so and offers to include what is added later, after the usual confirmation |
| 10 | One malformed model reply broke every later build | It is not used, and not kept |
| 11 | Parking 200 decisions took 53 s | 125 take 3.1 s. Measured by hand, no test |
| 12 | "All Falcon customers" was read as "everything", and a statement taken from a question about one product applied to all | Only a limit on nothing means everything. A product named in the question leaves it open |
| 13 | Long builds could hit the request timeout | Replies are read as they arrive; the timeout now means silence |
| 14 | A restriction set by hand could not be lifted | It can, and the decision moves with it |
| 15 | A reviewer could lock themselves out with their own wording | Refused, with the reason |
| 16 | *Undo* left behind drafts made by *Add as drafts* | It archives them, unless someone has built on them |
| 17 | A settled decision named a restricted statement | It is counted, not named |
| 18 | File names and free text went into the event log | Neither does |
| 19 | `u` after a group action undid an older single one | It undoes the group |
| 20 | Old words on four screens | Replaced |

**Done differently from the proposal.** For 12 the reviewer suggested that "where it applies" always starts
undecided. It starts as *Everything* when nothing suggests a limit, because almost every statement is about
the whole company and an extra choice on each costs more than it catches. The confirmation now reads
"Accurate today, **for everything**".

**Left as it is.** People without restricted access see *how many* decisions are restricted, so that nobody
believes the work is done. Listing a large library makes about a hundred small queries (80 ms).

## 2. Walking through a new workspace

58 files of the SynthCo set, rules only, 1280×800, by a script that uses the page as a person would. Times
are the product's own; reading and thinking come on top.

| | Actions so far | Time |
|---|---|---|
| Past answers imported: 4,727 from 50 questionnaires | 4 | 10 s |
| Library built: 185 decisions | 5 | 13 s |
| First statement ready for answers | 11 | 16 s |
| Each further decision that is ready to confirm | +4 | |

| Answering a question | Actions |
|---|---|
| The library answered this question before | 2 (*Insert*, *Approve*) |
| Only past answers did | 2, and one more to open them the first time |

### Found by walking, and fixed

- **The first import had no door.** A new administrator has no access to past answers yet, and *Import past
  answers* was simply missing. It is there, and the page asks for the access.
- **One question, several decisions.** 333 decisions covered 207 questions. Different answers to the same
  question are now one decision, *Several answers*, with nothing picked. 311 decisions became 185 for
  someone without restricted access.
- **A decision that couldn't be finished.** It rested on restricted answers and said so only on saving. It
  is now listed apart, with what is missing.
- **The right statement was third.** The library is ranked by meaning or by words, and neither knows that a
  statement came from answers to this very question. Those now come first and say *Answered this before*.
  Of 165 questions customers had asked word for word, the right statement came first for 95; now for all.
  Drafting with AI is offered statements in the same order.
- **Half an answer.** *Start from this* dropped "Partial." where the question has no field for it.
- **Nothing like it, shown as if there were.** "Do you operate a quantum-safe key escrow?" brought up
  operating system patches under *What was said before*. Hiding weak matches would have lost right answers to
  reworded questions (24 of 50 found, 15 after), so they stay, under *Nobody asked quite this before. The
  nearest answers*.
- Sentences cut from longer answers began in lower case, or with "because".

### How well "asked before" tells

| Questions | Said before | Nearest | Nothing |
|---|---|---|---|
| 137 asked in known words | 130, all right | 4, all right | 3 |
| 50 strongly reworded | 6, of which 4 right | 25, of which 21 right | 19 |
| 16 the set has no answer to | 4 | 8 | 4 |
| 12 nobody would ask | 0 | 8 | 4 |

The search is by words. The 19 reworded questions that bring up nothing are its limit: it does not know that
"a second authentication step" is MFA. The four unanswered questions under *Said before* share most of their
words with something else ("How long do you keep customer support tickets?" brings up who in support may see
data). Words alone can't tell, so that heading asks to check too.
