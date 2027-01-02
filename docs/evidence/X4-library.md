# X4 — Build answer library

Status: **Tested** on synthetic data. Not Independently verified (D19). No paid model was called: the
model's part was played by Sonnet sessions that received the exact requests the product makes, one file
per request, and nothing else. Quality with the real API, and its cost, are not measured.

## 1. What changed for the operator

Demonstration workspace: 40 questionnaires, 3,668 past answers. The figure for rules only was taken again
later (X8), on the 3,762 answers of the product owner's run.

| | Before (M3 engine) | Rules only, now | With AI |
|---|---|---|---|
| Steps after an import | Find *Runs and coverage*, run normalization, return to the queue | One button on the import | One button on the import |
| Things to decide | 501 in the product owner's run of 3,762 answers | 209 | **136** |
| What one decision is | One wording | One question, what was answered listed | One question, its claims side by side, duplicates merged |
| Restricted wordings | Mixed into the queue | 57, kept apart | 56, kept apart |
| Rerun with nothing new | Repeats the analysis | The same decisions, none repeated | Nothing is sent again |

The build took 25 requests and 11 seconds of the product's own time; a model's answering time comes on
top. The page estimated 43 requests. At list price and the token use assumed in `library/build.py`, 25
requests cost about $4.50 with Opus 5.6, $2.25 with Sonnet 5.6 and $0.11 with Haiku 5.5. **These are
estimates.**

## 2. Quality

Gold claims and their relations come from the evaluation sets, never from the product. The prompt
(`library.arrange.v1`), the grouping of wordings into requests and the checks on the reply were tuned on a
development set and fixed before the two held-out sets were answered. Scoring the stored replies with the
code as committed gives the same numbers.

| | SynthCo held out | Holdout 3 (a company nothing was tuned on) |
|---|---|---|
| Different wordings | 466 | 269 |
| Requests | 21 | 8 |
| Decisions: rules → AI | 193 → **133** | 93 → **50** |
| Contradictions shown side by side | 51 of 56 (rules: 19) | 25 of 27 (rules: 22) |
| Stronger and weaker claims side by side | 35 of 52 (rules: 25) | 13 of 13 (rules: 11) |
| Changes over time side by side | 7 of 12 (rules: 4) | 21 of 21 (rules: 15) |
| True of different products, side by side | 22 of 61 (rules: 16) | 8 of 15 (rules: **11**) |
| Claims found whole in one decision | 175 of 207 (rules: 119) | 83 of 97 (rules: 30) |
| Merged statements | 169 | 79 |
| … that mix different claims | **4** (2.4%) | **3** (3.8%) |

The rules were improved once after the AI run, on the development set only: different answers to the same
question became one decision (X8). Before that they needed 266 and 128 decisions and put 7 of 56 and 15 of 27
contradictions side by side. Rules merge no wordings, and can't tell which answers to a question disagree, so
the page says that they may not all be true.

No AI figures are given for the development set: its last full run was made with an earlier grouping of
wordings into requests.

**The scorer was corrected once after the first held-out score.** It counted a sentence that states two
facts ("Backups are kept for 35 days and security logs for 12 months") as an error wherever it was used for
its second fact. Holdout 3 went from 15 mixed merges to 3. The arrangement itself did not change. The raw
numbers are in `x4/`; the two sets, and how to repeat this, in `eval/x4` and `eval/holdout3`.

### The seven wrong merges

*As found in the first version. What caused them, and the check added since, is in X9 §2.*

- **Two hide a contradiction.** "We hold a SOC 2 Type II report." gathered sentences that it covers every
  product, two products, and one product only. "We have 24x7 security monitoring in place." gathered an
  in-house claim and an outside provider. Each merged statement is the weaker claim its sources share, so it
  does not overstate, but the disagreement is visible only in the list of wordings. This is why the review
  page (X5) shows the wordings behind a statement before its buttons.
- **Three lose a detail** some sources had: EU storage that includes every backup, logs archived after 90
  days, and the newest three months of logs being searchable.
- **One overstates.** "No user anywhere can log in without MFA" also took in a source that says only that
  logins need a second factor. The stronger wording was some sources' own, so the check for invented
  strength let it pass.
- **One is arguable**: a product without MFA of its own, and MFA being up to its customers' identity
  providers.

## 3. What keeps a model's mistake from becoming an answer

| Guarantee | How | Test |
|---|---|---|
| Nothing is approved | Results are open suggestions; no library statement is created | `test_building_approves_nothing` |
| No claim is invented | Wording with a number, product, scope, strength or negation that **no** source has is replaced by a source's own. Differences between the sources are kept apart or remarked on by a second check (X9 §2) | `test_topics.py` |
| Nothing is dropped | A sentence the model leaves out or sets aside without reason stays as its own statement; counts reconcile | `test_topics.py`, `test_library.py` |
| Nothing restricted or named leaves | Restricted answers and embedded instructions are never read; customers become stand-ins, and wording that names a stand-in is refused | `test_restricted_answers_and_customer_names_never_leave` |
| Each past answer needs permission | The processing boundary checks every item of every request (D27, D30) | `test_an_import_ai_may_not_read_is_arranged_by_rules` |
| No decision is asked twice | Decided wordings are remembered; a new wording of one is added to it, a new claim is asked beside it | `test_library.py` |
| An interruption keeps what was read | Each group is stored as it is read; stopping, a limit or a crash keeps them, and the next build continues | same |
| A reply that makes no sense is not kept | It is neither used nor remembered | same |

**Found while testing**, and fixed: "every quarter" and "every year" were not seen as different quantities,
and an unusable reply was stored and would have been reused for ever.

## 4. Limits

- Stand-in model sessions are not the API: effort, sampling and structured output differ. At least two of
  them also used shell commands, against their instructions: one counted its files, one looped over the
  answer files and printed only "ok".
- Claims that are true of different products are the weakest result. Most such pairs become separate
  decisions, each with its limit written in it, and on holdout 3 the rules alone did better.
- Subjects that came up fewer than three times, or in one questionnaire only, are not proposed unless they
  were flagged. They stay searchable past answers.
