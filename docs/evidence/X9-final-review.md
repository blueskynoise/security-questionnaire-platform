# X9 — Final review before deployment

Status: **Tested** on synthetic data. Not Independently verified (D19): separate sessions reviewed the code, and
the author fixed and tested what they found. Nothing was sent to a paid API.

## 1. Independent reviews

Readers who had not written any of it, each in a session of its own, with the code and a list of areas but without
the author's conclusions. They reproduced most findings with tests, which are in the suite now. The rest rest on reading.

| Reader | Areas | Verdict | Findings |
|---|---|---|---|
| A | Restricted content, AI permission | Not yet | 1 blocker, 4 important: a statement marked as restricted could still be sent to the model; lifting one mark opened answers that another one covered; consent text that could be false |
| B | Decisions, migrations, concurrency | Not yet | 2 blockers, 13 more: the documented rollback couldn't start; a bare "No" became its opposite; undo and updates lost questions to colleagues; drafting stuck after a worker died |
| C, on the fixed branch | Authorization, migrations, AI permission | Not yet | 1 blocker, 10 more |
| D, on the fixed branch | Consolidation, decisions, the operator's flow | Not yet | 1 blocker, 5 important, 6 minor |
| E, only the fixes for C and D | All of the above, and a blind test of the grouping rules | Not yet | 1 blocker, 5 important, 3 minor |

E then read the answer to these findings as well, about 250 lines. The blocker was closed: a statement of a kind that is left out
stayed unreadable through six random sequences of 22 changes of settings. Three important findings and one minor were left:

- A past answer that repeats one of two decided statements was remembered with the other. A restriction put on the right
  one later didn't reach it, and it was sent to the model again.
- Taking back a question to a colleague could archive a statement that had been approved by itself before.
- In a workspace that allows statements one by one, leaving out NDA alone asked for a general permission first.
- Removing the $0 limit could make paid requests possible without anybody confirming (§4).

These are fixed. E's tests for the first three are in the suite, and the fourth has one by the author. **Nobody but the author has read these last fixes**, about 40 lines.

**The three blockers on the fixed branch**

- *C:* a statement under NDA that had been allowed on its own long ago stayed readable by AI after NDA was left out
  (§3).
- *D:* when a wrong merge was undone, one part could keep the other part's wording. "Two reviewers approve each
  change" and "Three reviewers…" came out as "Three reviewers…" twice. Now a part keeps the model's wording only
  if it says the same as each of its own past answers.
- *E:* C's blocker had a second way in. With NDA left out, switching to *One by one* in Advanced made the
  statements allowed long ago readable again. A kind that is left out is now left out in every mode.

**What else changed because of C, D and E**

- *AI permission.* A restricted or undecided statement is refused in every mode. Turning a use off turns it off on
  every connection, at once, also where a second person approves changes. Confirming counts only for what was shown,
  the connection included. A second approver sees what they approve. *One by one* works. Before, allowing a questionnaire there changed nothing, although the page said it was allowed.
- *Restriction marks.* Marking a decided statement also closes past answers that came in later and say the same.
- *Drafting runs.* A run that waits behind other work isn't called interrupted. A worker whose run was ended
  sends nothing more. A draft saved just before a worker died isn't paid for twice.
- *Updates of the library.* A later answer that contradicts, limits or widens a decided statement becomes a
  decision of its own, with a note. Before, it was filed under the decided one. An update no longer removes one side of an open
  disagreement because the model set it aside.
- *Undo* leaves alone what had been decided separately before. Before, it could archive a statement that had been approved
  by itself on the earlier release.
- *Pages.* Review says when AI worded a statement and quotes the two statements that disagree. *Update again* is
  always there.

Left as they are, all minor: "90 days" and "three months" stay two statements; a suggestion split by hand can take on
later wordings of the one it came from, when they say the same.

## 2. The seven wrong merges

X4 §2 lists them: in 248 statements that combined several past answers (169 and 79), seven also combined claims that
the evaluation set marks as different. Two hid a contradiction.

| Merged statement | What it hid | Cause | Now |
|---|---|---|---|
| **We hold a SOC 2 Type II report** | It covers every product, two products, or one only | **The model** took "covers X only" for detail of the same claim, and nothing checked | Four statements side by side, one per scope |
| **We have 24x7 security monitoring** | Own staff, or an outside provider | **Our own splitting** cut "and our in-house staff do it" off as a fragment before the model saw it. The model could not have known | The clause stays with its sentence, and who does the work is compared. Two statements side by side |
| Customer data is stored in the EU | One source includes every backup | The model dropped a detail | Apart |
| Security logs are kept for one year | Archived after 90 days | Same | Apart when asked again |
| Security logs are kept for one year | The newest three months are searchable | Same | Still together, but the detail also has a statement of its own, so it isn't lost |
| No user can log in without MFA | One source says only that logins need a second factor | The check looked for strength that **no** source had | Apart |
| MFA is set in the customer's identity provider | The product has no MFA of its own | Arguable | Apart when asked again, otherwise a remark |

The splitting decides what the model is shown, so those requests had to be answered anew (by stand-in model sessions, as in X4). The new
rules on the first replies alone leave five of the seven, one of them the monitoring contradiction, which then
carries the remark "Only some of these past answers say who does this".

**What was added.** A second check, by rules, after the model and before a person sees anything
(`sqp/normalization/differences.py`). It can only separate or remark, never merge:

- **Kept apart**, as two statements in one decision: different products, a limit ("only"), another group of
  people, a different time or plan, who does the work, a different number or period, "must" against "should" or
  "aim to", yes against no, conditions and exceptions.
- **Merged with a remark** beside it, where one source merely says more than another: "Some of these past
  answers say this holds for everything, others don't."
- Statements that disagree can't both be added for the same thing unless somebody confirms it, whatever the
  decision is called.

### What it costs the operator

The new replies, arranged by the first version's rules and by the new ones:

| | Decisions | Statements | Merged | Merges that mix claims | Of these, contradictions |
|---|---|---|---|---|---|
| Held-out | 123 → 123 | 252 → 275 | 161 → 145 | 3 → 0 | 0 → 0 |
| Holdout 2 | 110 → 110 | 256 → 278 | 142 → 135 | 1 → 1 | 0 → 0 |
| Holdout 3 | 50 → 48 | 101 → 116 | 79 → 78 | 3 → 1 | 2 → 0 |

**No more decisions to make**, and 10% more statements inside them. The two mixed merges left, of 358: a SOC 2
report available under NDA next to an annual report that is; and the year of logs above.

One thing got weaker on holdout 3. Fewer related claims stand side by side in one decision: contradictions
23 of 27 (was 25), stronger claims 10 of 13 (was 13), changes over time 17 of 21 (was 21). The new replies put
"which SOC 2 report" and "which products it covers" into two decisions. Nothing is merged that shouldn't be, but a person sees those one
after the other.

**More than half of the merged statements now carry a remark:** 207 of 358 (held-out 74 of 145, holdout 2 80 of 135,
holdout 3 53 of 78). 29 of them come from the last rule alone, described below. Most of these merges are right, so a person reads
many remarks that lead to nothing. That is the price of not merging silently, and it can wear attention down. How
people deal with it has not been tested.

**These figures are not blind.** All three sets were looked at while the rules were being written. The blind test is the next one.
Holdout 2 had been kept sealed for the open question about approach D (M3.1). Using it here has used it up: deciding D
would need a new set.

### How much the second check catches on its own

Three other sessions wrote 180 pairs that must not be merged and 180 that say the same, without seeing the
rules. Each pair was then checked as if the model had wrongly merged it. The rules were frozen first.

| | Before | After, first look |
|---|---|---|
| Different claims kept apart | 10 of 180 | **91 of 180** |
| Merged silently | 150 of 180 | **25 of 180** |
| The rest: merged with a remark, or with a source's own wording | 20 | 64 |
| The same claim split needlessly | 1 of 180 | 39 of 180 |

This is a second line of defence, not a measure of the product. The model is asked to keep such claims apart, and
in the evaluation it mostly did. A needless split costs one more statement in a decision that is open anyway.

Reader D then tried 209 pairs of their own, chosen to be difficult, and **141 went through silently**. Typical ones:
"seventy-two (72) hours" and "twenty-four (24) hours"; $5 and $10 million; keys managed "by us" and "by the
customer"; "unless required by law"; a bare yes to the opposite question. The rules were extended for these kinds, and
the 18 pairs D recorded are tests now, as are the cases on bare yeses and on wording that claims too much. So these figures are no
longer blind either.

Reader E then wrote 60 pairs before opening the rules. This is the **blind result of the rules as they were then**:

| E's pairs | Apart | Merged with a remark | Merged silently |
|---|---|---|---|
| 40 different | 23 | 7 | **10** |
| 20 the same | 1 | 4 | 15 |

Most of the ten had one shape: one sentence says all that the other says, and more ("company laptops", "company laptops issued to
engineering"). A general rule now puts a remark on such merges, and on sentences that are the same but for a word.
With it, 2 of the 40 remain silent, for one more remark on the 20 that say the same. These last figures are not blind.

**What still gets through silently** if the model merges it: differences that need knowledge of the world or of
the product, such as "EU-region data" against "data"; some differences in who is responsible; some limits that don't
use a word like "only".

## 3. May be shared, and may be read by AI

They are two decisions now. Before, approving a statement for customers also let AI read it.

| Decision | Who | Where | What it does |
|---|---|---|---|
| Accurate today | Reviewer | Review, library | The statement may be used |
| OK to share, and with whom | Reviewer | Same | Customers may see it. **Authorizes no AI** |
| AI may read approved statements | Whoever manages AI | Settings → AI, once, after a confirmation | Covers every eligible approved statement, also later ones |

Setup is still two switches and one confirmation, plus one checkbox: *Include statements for customers under NDA*.
Internal-only ones are left out. Restricted ones, and ones nobody has decided about, are never covered and can't be
allowed. Any statement can be **stopped**, which holds for every later wording, or **allowed** as an exception,
which holds for that wording only. Its page says which rule decided. The policy is versioned, and widening it has
to be confirmed. Narrowing takes effect at once.

Found while trying it on an upgraded workspace, and fixed: a statement under NDA that had been authorized on its own
long ago stayed readable after NDA was left out. Only an exception made since then counts.

## 4. Two uses of AI, and no budget to set

`docs/14-answer-generation.md` §0 compares them. In short:

- **Building the answer library** (`sqp/library/`, prompt `library.arrange.v1`) reads past answers and proposes
  statements. **Answering questionnaires** (`sqp/generation/`, prompt `generation.answer.v2`) reads approved
  statements and drafts. They have separate switches, permissions, prompts, usage entries and tests.
- These are the only two that send content to a model. *Test connection* asks whether the model exists.
- No amount has to be entered. The deployment's ceiling applies, is shown, and can only be lowered
  (`test_no_limit_needs_setting_and_a_higher_one_is_refused`).
- Found in the last check, and fixed: the release before wrote its default limit of $0 into every workspace. After the
  upgrade this blocked AI until an administrator removed it with a button. The upgrade now removes it. It stays where a
  change of the limit is on record, and where a paid connection is already in force, because there nobody would be asked
  before the first request that costs money. Then it takes one click, as before.

## 5. Upgrade and going back, rehearsed

On a copy of a workspace in use: 39,641 rows in 49 tables, built with the release in production (`d6a3850`, database 0011).

| Step | Result |
|---|---|
| Upgrade 0011 → 0016 | 0.9 s. **39,641 of 39,641 rows unchanged** in every column that existed, except for the $0 limit of §4 |
| *Update answer library* on it | Every decided suggestion keeps its decision. Open ones are replaced by the new analysis |
| The earlier release, its own image, on the new database | **Does not start**: its `migrate` doesn't know 0016. Railway's *Rollback* would fail |
| The earlier code on the new database | Works: all pages, decisions, its own analysis |
| The earlier code on a workspace that the **new** release made | **Nine pages failed**, knowledge and settings among them: the new release stored "no monthly limit" as a null, which the earlier one can't read. Now it stores nothing. 565 reads over every GET route, no failure |
| Runbook §2b: merge, revert, keep two files | Starts ("Left as it is"), health check 200, lint, types and migration check pass; that release's own test suite passes unchanged |
| The new release again, after decisions made on the earlier one | All decided suggestions unchanged. |
| Downgrade 0016 → 0011 (`test_migrations.py`) | Approvals, statements, restrictions, holds, sources and decisions stay. Notes, people asked, AI permission and stored replies are removed |

Also changed: a migration gives up after 5 s when a table is in use and tries again, so it can't block the running
release. The worker waits for `web` to finish the migration. From this release on, *Rollback* works directly.

## 6. Acceptance test with the real provider

`docs/evaluation/post-deployment-acceptance.md`, with its synthetic files. Every expected result that doesn't
depend on a real model's judgement was rehearsed with a scripted one (`tests/test_acceptance_set.py`): the worst case,
in which the model merges everything, and what drafting is allowed to read. QN-0041 and KN-0001 keep their holds and
are a test of their own.

## 7. Remaining risks

1. **No request has ever gone to the real provider.** Every quality figure comes from stand-in model sessions with the same
   prompts. The acceptance plan is the first real test, and real data stays forbidden until the production gate.
2. **Some different claims can still be merged silently**, when telling them apart takes knowledge of the world or of the
   product (§2). Protection left: nothing is approved without a person, every statement lists its past answers, and
   Review says when AI worded it.
3. **The evaluation sets are used up.** The rules were written while looking at all three. A new blind set is needed
   before the next change to grouping, and to decide approach D.
4. **Related claims can end up in two decisions**, one after the other, more often than before on holdout 3 (§2). A claim
   with fewer than three past answers isn't proposed at all, so a rare contradiction is found only by search.
5. **Going back needs the runbook this one time.** Railway's *Rollback* button fails for the release before this one.
   `alembic downgrade` deletes notes, people asked, the AI permission and stored replies.
6. **A yes made from a bare "No"** may have been accepted in the deployed workspace by the earlier release. The runbook has
   a read-only query that lists such statements.
7. **Many remarks.** 58% of merged statements carry one (§2). If people stop reading them, they protect less than the figures
   suggest. After the acceptance test, drop the kinds that never lead to a change.
8. **A reply can be paid for twice** if a worker dies in the moment between receiving it and storing it. The window is small.
9. **The last fixes were read only by their author** (§1). Three of the four have a test by the reviewer who found the problem. The one on the $0 limit has
   the author's.
10. **Load** was tested with hundreds of decisions and two reviewers at once, not with a large team.

## 8. Checks

On the final code, all passing:

| Check | Result |
|---|---|
| Backend tests, with a real PostgreSQL and the real embedding model | 1179 tests |
| Lint, format, types (strict), import contracts, migration check | Clean; 10 contracts |
| Frontend types, unit tests, build | 96 tests |
| Browser tests, accessibility rules included, light and dark | 79 |
| Upgrade, earlier release on the new database, forward again (§5) | Every decision identical at each step |
| The runbook's way back (§5) | Starts on database 0016; lint, types and migration check pass |
| Evaluation sets (§2) | As in the tables |

Not done: a request to the real provider, a test on the real hosting, a large team at once.
