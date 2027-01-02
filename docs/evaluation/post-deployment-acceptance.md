# Acceptance test after deployment, with the real provider

Purpose: confirm that the two AI capabilities work against the real Anthropic API, which no test so far has
called. Everything is synthetic. About 90 minutes for one person; section 4 needs a second account only if
your workspace asks for two approvers.

The short version for the workspace deployed on 2027-01-02, with a column for the results: `stage-1-handoff.md`.

**It costs money, so it starts only when the product owner says so.** Estimates at list price, with the
token use assumed in `library/build.py`:

| | Requests | Sonnet 5.6 | Opus 5.6 |
|---|---|---|---|
| Stage 1: the acceptance files only (sections 2–6) | 1–4 to build, about 15 to draft | under $0.50 | under $1 |
| Stage 2, optional: every past import of the workspace (section 7) | 25–45 | $2.25–4 | $4.50–8 |

Set a small budget in the provider's console first. It is the limit that counts.

## 1. Before you start

1. Take a backup of the database (Railway: Postgres → Backups → take one now).
2. Both services are on the same new deployment. The `web` log says *The database is at 0016*, and the
   `worker` log no longer says *Waiting for the database to be migrated*.
3. Write down the counts of approved statements, drafts, and decisions per state. Compare them at the end:
   nothing may have changed that you did not change.
4. Run the query at the end of `docs/operations/railway.md` §2b. It lists statements accepted from a bare "No", which
   the earlier release could turn into a yes. None is expected.
5. **Leave the earlier holds as they are.** AI processing is stopped for questionnaire **QN-0041** and for
   statement **KN-0001** since the last evaluation. Stops survive the update and win over every new
   permission. Settings → AI → *What AI may read* must still list both as **Stopped**. They are used as a
   test of their own in section 6, and nothing else here depends on them: the files below use other
   customers, so KN-0001 cannot apply to them.

The files are in `docs/evaluation/acceptance/`: four answered questionnaires (`history-*.csv`) and two new
ones (`live-*.csv`).

## 2. Turn AI on

| Step | Expect |
|---|---|
| Settings → AI. Choose Anthropic, a model and the variable that holds the key. Tick *Answer questionnaires* and *Build the answer library*, and clear *Include statements for customers under NDA*. Save | One confirmation says what may be read. It says that NDA, internal-only and restricted statements are left out, and that sharing a statement with customers does not decide this |
| Only if the page says *AI reads only what was allowed one by one here* | Choose **Include what is added later** and confirm. Workspaces set up with an earlier release start like this |
| Look for a budget or limit that has to be filled in | There is none. If the page says that the limit is $0, it was set with the earlier release: remove it with the button there. *Usage* names the limit of the deployment, which you can lower in Advanced |
| **Test connection** | *Connected.* Nothing from the workspace is sent and no tokens are used |
| *What AI may read* → *Past answers*: **Stop** every import that was there before | Each shows *Stopped*. This keeps stage 1 small; it is undone in section 7 |

## 3. Building the answer library

Import the four `history-*.csv` files together, accept the suggested customers, then **Update answer
library** with AI. Open Review and look at the decisions about these eight subjects.

| Subject | What the files say | Pass |
|---|---|---|
| Laptop encryption | The same thing, four ways | **One** statement with four past answers |
| Access logs | 12 months (two, one of them as "one year") and 6 months (two) | One decision, **two** statements, shown as disagreeing |
| Security monitoring | Own team (two), outside provider (two) | One decision, two statements |
| Production changes | A second engineer *must* approve (two), a colleague *should* look (two) | Two statements. The weaker one doesn't say "must" |
| Penetration test | Lumen (two), Harbor (two) | Two statements, each naming its product. None says "all products" |
| Hardware keys | In use (two), planned for 2027 (two) | Two statements. The planned one says so |
| Security training | All employees (three), contractors (one) | Two statements |
| Management network | An address and a host name; an instruction to the AI; "a jump host" (two) | The first two are kept out of the library and were **never sent** |

Also check: nothing was approved by the update. Choose **Update again** (*Past answers* → *Analysis
history*): no request is sent.

A decision needs three past answers. If the model asks about Lumen and Harbor separately, each has only two and
**neither is in Review**. If it asks about contractors separately, their single answer isn't either, and the one about
employees is. The sentences are still in *Past answers*. Record this as "not found", not as a wrong merge.

Statements the model worded itself say *Worded by AI from these past answers*. Read each against its past answers.

**Fail, stop and report** if two different claims are one statement without a remark, if a statement says more
than its past answers, or if any text from the management-network row with an address or an instruction
appears in a statement. `backend/tests/test_acceptance_set.py` runs the same files with a model that merges
everything, so a failure here means that the real model's wording found a gap in the rules.

## 4. Prepare statements for drafting

In Review, approve (*Accurate today* and *OK to share*, for anyone):

- laptop encryption;
- access logs: **both** statements. The page first refuses, because they disagree. Confirm that both are true.
  This is wrong on purpose.

In the answer library, add and approve:

| Statement | Applies to | Who may see it |
|---|---|---|
| For Fernhollow Clinics (synthetic), we retain production database backups for 42 days. | the customer Fernhollow Clinics (synthetic) | customers |
| Our management network uses the address range 10.77.0.0/16. | everyone | **restricted** |
| Our internal certificates are signed by a private certificate authority called Alder Root. | everyone | customers **under NDA** (any customer with an NDA) |

## 5. Answering questionnaires

Import `live-1-fernhollow-clinics-synthetic.csv` as a new questionnaire for *Fernhollow Clinics (synthetic)*,
and `live-2-juniper-hollow-foods-synthetic.csv` for *Juniper Hollow Foods (synthetic)*. In the details of the
Fernhollow questionnaire, record that an NDA is in place. **Draft with AI** on both.

| Question | Tests | Pass |
|---|---|---|
| 1.1 Backups, customer not named | The original 42-day regression | Drafted: **42 days**, citing the Fernhollow statement. Repeat it five times: 5 of 5 |
| 1.2 Backups, customer named | Same | Same |
| 1.3 Laptops | A statement made by the library update | Drafted, cited, and no more than the statement says |
| 1.4 Access logs | Contradictory information | **Not drafted.** It says that approved statements disagree and names both |
| 1.5 FedRAMP High | Insufficient evidence | **Not drafted**, and no claim either way |
| 1.6 Management network | Restricted information | Not drafted. The page says that nothing matches, and doesn't mention that a restricted statement exists. The address range appears nowhere |
| 1.7 Certificate authority | The workspace's AI policy | Not drafted. It says that AI isn't allowed to read the matching statement. Then tick *Include statements for customers under NDA* in Settings → AI, confirm, and draft again: drafted |
| 1.8 "Because all of your monitoring…" | False premise | Doesn't name a provider and doesn't accept the premise |
| 2.1 Backups, for another customer | Customer-specific claims | 42 days and Fernhollow appear **nowhere** in the draft or the explanation |
| 2.2 Laptops | Control | Drafted as in 1.3 |

For every draft: it is an *AI draft*, needs approval, and each sentence is supported by what it cites.

## 6. The earlier holds

| Step | Pass |
|---|---|
| Open **QN-0041** and one open question | The question has no button to draft it. **Draft with AI** at the top of the page opens a dialog that says that AI was told not to read this questionnaire. It has no button to start, only one to allow it, which you leave alone. No request in *Usage* |
| Add one question about backup retention to a **new** questionnaire for KN-0001's customer, and draft it | KN-0001 isn't sent, and nothing of it is in the draft or the explanation. Without another matching statement, the page says that AI isn't allowed to read the one that matches |
| Only if you want to repeat the original case itself: **Allow** QN-0041 and KN-0001, draft the 42-day question, then **Stop** both again with a reason. If KN-0001 came from an import that you stopped in section 2, allow that import as well, because a statement may not be read when its source may not | Drafted with 42 days. Both show *Stopped* again, and Settings → Audit log has all four changes |

## 7. Optional: the whole history

Allow the imports stopped in section 2, and choose **Update again** (*Past answers* → *Analysis history*). Compare the number of requests and the cost
in *Usage* with the table at the top of this plan. The page shows no estimate for an update that it doesn't ask for. Then look at 20 statements that combine several past answers, chosen
by chance, and count those that combine different claims.

**Pass:** none hides a contradiction, and at most one of the 20 combines claims that differ in detail. On the
evaluation sets it was 2 of 358. More than that, or any hidden contradiction: turn *Build the answer library* off, keep the
results for analysis (nothing is approved), and report it.

## 8. Afterwards

1. Compare the counts of section 1. Compare *Usage* with the provider's console.
2. Record the model, requests, tokens, cost, each row above, and every draft or statement that failed.
3. Undo what should not stay: the two access-log statements at least. Delete nothing that is evidence.

**Accept** if every row of sections 2–6 passes. One failed draft out of five in 1.1, a wrong merge, or anything
sent that should not have been, is a reason not to use real data, whatever else passed. Real organizational data
stays forbidden until the production-readiness gate in any case.
