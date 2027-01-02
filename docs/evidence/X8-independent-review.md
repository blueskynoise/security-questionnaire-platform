# X8 — Independent review and a walk through a new workspace

Status: **Tested** on synthetic data. Not Independently verified (D19): separate sessions reviewed the code of
X1–X7, and then the changes made in answer, and the author fixed and tested what they found. Nobody has
reviewed the changes that answer the second review.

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

### The second review: of those changes

Eleven findings, eight of them reproduced by the reviewer. All are changed.

| | Finding | Now |
|---|---|---|
| 1 | Marking one statement of a decision as restricted showed the note about it, and the question to settle, to people without that access | Both go with the restricted statement, and the decision is counted and named again from what is left |
| 2 | "We have a plan to encrypt all backups" was read as something that is done today | It is a plan. Only plans that exist are not: response plans, recovery plans, pricing plans |
| 3 | A statement marked and then cleared no longer stood beside what it disagrees with, so both could be approved | It goes back to the decision it came from. If that was decided meanwhile, the decision is shown beside it. A mark also lasts when the library is updated |
| 4 | A question to somebody was still lost when its decision divided into several | The part that keeps most of it keeps the question. When two join, both people are named |
| 5 | An error the provider reports in the middle of a reply was not tried again, and was booked as free | It is tried again, and its cost counts as unknown |
| 6 | A reply that stood still was never given up as long as the connection showed signs of life | It is given up after the same time as any other. Tested with a real connection |
| 7 | Marking, splitting and merging still locked in the other order, as did two group actions | One order everywhere. If the database still ends a request, the person is asked to try again |
| 8 | A build repeated after a deadlock paid again for replies it could not use | Only the step that failed is repeated |
| 9 | *Undo* of *Start from this* took out a choice picked afterwards | Only the choice that came with the text. No test in the browser; the rule has its own |
| 10 | A late *Undo* in Review pulled people back | They stay, and the message offers *Show* |
| 11 | A published migration had been changed | It is as it was, and a new one follows it |

The build server found two more in the app, because it is slower than the machine this was written on: the field for
whom to ask turned from a text field into a list while someone could be typing in it, and a selection in the
library was lost while the list was loading again. Single keys in the library also worked behind an open
dialog, where they changed what it was about. All three are fixed. One browser test took the filter *Approved* for
the button *Approve* and looked too early; that was the test.

Repeating the browser tests on a machine kept busy on purpose made one of them fail in 3 of 21 runs.
The app was right: the server had the request, and the test tool had missed it while it was still turning its
interception on. The test now waits for that. Looking for the cause showed a small gap in the app all the same:
keys were attached a moment after the screen was drawn, and "still saving" was read from the drawing before, so
a very quick press could be lost. Keys now always fit what is on screen, in Review, the library and the
questionnaire editor.

Trying the first and third of these in the browser showed more, all fixed:

- After a restriction was lifted, the page stood on a decision that no longer existed. It goes along with the
  statement, and an old link says that the decision was replaced.
- After a statement was marked, the list was ranked anew and the person found themselves in another decision.
  They stay.
- A decision took its question from a single past answer after a statement had left it. It keeps the question
  it had when what is left was said in answer to it too.
- Marking spreads to every statement that rests on the same past answer, but lifting brought back only one, so
  a mark made by mistake could not be undone. The others now come back with it. One that was marked itself
  stays restricted, and so does one whose mark can't be traced to this one.
- A decision of which everything was restricted came back to *To decide* when one statement was lifted, with a
  restricted one still in it. It is divided.

## 2. Upgrading a workspace that is in use

A copy of a workspace from before this work (4,959 past and current answers, 558 suggestions of which five were
dealt with, 23 statements) was upgraded and opened.

- The upgrade takes less than a second. Every count is the same before and after: suggestions by status,
  statements, revisions, approvals, answers, restrictions, events and people.
- **Found and fixed:** the 462 old suggestions came back as 462 decisions, one per sentence, and nothing said
  that one update of the library would group them. *Update* was offered only after an import. The Overview,
  Review and the analysis page now say so.
- After that update, 8 s without AI, 187 decisions are left. The five dealt with and the 23 statements are
  unchanged.
- **Found on the way:** with decisions still open, Review did not offer the update after an import either,
  although the Overview led there. It does now.

## 3. Walking through a new workspace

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
