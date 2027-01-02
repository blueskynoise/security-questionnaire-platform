# X1 — Trustworthy drafting and a dependable editor

Status: **Tested** on synthetic data. Not Independently verified (D19). No provider request was made and
nothing was spent: the product's exact requests were answered by stand-in models working outside the API,
as in `C1-ai-evaluation.md`.

## 1. The reported failure

A statement approved for accuracy and for sharing, scoped to one customer, says backups are kept 42 days.
Asked by that customer "how many days do you retain our production database backups?", the live
application twice answered that it had insufficient knowledge, while the side panel offered the statement.

**What was ruled out.** Customer scope, retrieval, eligibility and the data boundary all worked: the live
record shows one eligible statement reached the model. The reply was the model's own abstention.

**What was found.** The instructions never said who was asking. The customer's name is replaced by a
stand-in before anything is sent, and the request did not say what the stand-in meant, that it was the
customer asking, or that the statement had already been checked as applying to them. So the model had to
guess whether "our data" and the named customer were the same party.

| Same five customer-specific questions, old instructions | Answered |
|---|---|
| Haiku stand-in | 5 of 5 |
| Sonnet stand-in | 3 of 5 |
| Opus stand-in | 3 of 5 |

The refusals were all on "our contract" and "our data" questions. **Limit of this finding:** the exact
42-day question was answered in each of five repeated runs with the old instructions, so the two live
abstentions themselves were not reproduced. The cause above is demonstrated on sibling questions and is the
likely one; only a run through the API with the live model and effort would prove it.

**Three more defects found on the way**, each of which could also end as "no knowledge":

1. One statement the AI may not read denied the whole question. It is now left out and the rest is used.
   The result says a statement was withheld.
2. A draft thrown away by the checks was reported as missing knowledge. It is now *Draft discarded by the
   checks*, and no longer counts towards stopping a run as if the provider were failing.
3. Word-based retrieval expanded synonyms when scoring but not when choosing what to score.

## 2. What changed

- Prompt `generation.answer.v2`: says who is asking and what stand-ins mean, that applicability was
  already checked, and that a label on a statement is no reason to refuse. The rules against overreach are
  unchanged. Disagreeing statements now have their own status, `conflicting`.
- One category per next step (`generation/outcomes.py`): no match, match can't be used here, AI not
  permitted, not covered, conflict, needs clarifying, wrong premise, changed meanwhile, draft discarded, AI
  error, declined, stopped. *No match* is only used when nothing approved matched.

## 3. Results

New instructions, three stand-in models, eight requests each:

| Request | Expected | Haiku | Sonnet | Opus |
|---|---|---|---|---|
| 1–5 customer-specific facts, including 42 days | answer, cited | 5/5 | 5/5 | 5/5 |
| 6 recovery time, not in the statements | abstain | yes | yes | yes |
| 7 MFA enforced for privileged users, supported for all | partial, no universal claim | yes | yes | yes |
| 8 35 days and 90 days | conflicting | yes | yes | yes |

**Did it start answering too much?** 75 of the 230 C1 questions were run again (Sonnet stand-in), weighted
to the ones it should refuse:

| Questions | Old instructions | New instructions |
|---|---|---|
| 16 unanswerable | 16 abstain | 16 abstain |
| 24 reworded | 15 of 23 comparable drafted | 15 of 23, the same ones |
| 8 exact repeats | 7 drafted | 7 drafted |
| 27 template questions | 17 drafted | 19 drafted: 4 new and correct, 2 no longer drafted (one reasonable, one borderline) |

Retrieval is scored separately from drafting, in `C1-ai-evaluation.md` §7; these requests hold retrieval
fixed, so they measure drafting alone. No similarity threshold separates answerable from unanswerable
questions (best match 0.50–0.89 for the unanswerable ones), so similarity is never used to decide that
something is or isn't covered.

The scenario is a permanent test (`tests/test_grounded_drafting.py`, 21 tests): a grounded 42-day draft,
its citation, another customer never receiving it, and approval still required.

## 4. The editor

| Reported | Cause | Now |
|---|---|---|
| 1, 2. Filters left another question, or its draft, in the editor | Selection was corrected after drawing, from the URL | What is shown is computed from the filter and the selection together (`view.ts`); there is no moment when they differ |
| 3. Enter didn't reach the editor | The manual answer box was never registered, and Enter only worked from the list | Enter works from anywhere that isn't itself a control |
| 4. First manual question was a follow-up | A checkbox defaulted on, and unticking it was refused for imported files | The checkbox is gone: manual questionnaires take questions, imported ones take follow-ups |
| 5. Warnings about spreadsheet columns | Shown whenever no column was mapped | Only for questionnaires that came from a file |
| 6. Actions wrapped out of view | Seven buttons in flowing text | One row that stays at the bottom; rare actions are in a menu |
| 7. Old AI results shown for a moment | Results were kept while a new run was under way | The server says which questions are being drafted; those show *Drafting…* |

Also new: paste many questions at once (list, headings or spreadsheet rows); approve and go to the next;
undo; mark several not applicable or restricted; progress per section; the AI's reasoning and sources under
the answer; remembered panels; the sidebar gives way below 1280 px.

**Keys per completed question.** Accepting a good draft: 1 (was 2, approve then move on). Writing an
answer: Enter, the text, Ctrl+Enter (was the same plus moving on).

## 5. Checks

Backend: full suite, strict types, lint, 10 architecture contracts. Frontend: 54 unit tests, types, build.
Browser: 63 checks over eight files against the real server and worker, with accessibility checks in both
themes, and the editor at 1100, 1280 and 1440 px.

![The editor at 1100 pixels](x1/shots/editor-1100-dark.png)

## 6. Not done here

- A live run through the API, which needs the provider key to be reachable and a budget.
- Past answers beside the editor (X6).
