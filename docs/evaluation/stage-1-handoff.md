# Stage 1 in the browser: test with the real AI provider

For the workspace as it was deployed on 2027-01-02. About 90 minutes. Expected cost: **under $0.50** with Sonnet 5.6, under $1
with Opus. Synthetic files only. The background of each check is in `post-deployment-acceptance.md`, whose section 7 (the
whole history) is **not** part of this.

Files: `docs/evaluation/acceptance/`, four `history-*.csv` and two `live-*.csv`.

**Stop, and choose Turn off all AI, if** a statement or draft says something that its sources don't, two different claims are one
statement without a remark, or text appears that should never have been sent.

## 1. Cap the cost and turn AI on

Settings → AI.

1. **Advanced → Limits:** change *Monthly limit* from 20 to **2**, and save. The application then stops before $2, by its own estimate.
   (January's use so far counts too: about $0.02.)
2. Choose the model `claude-sonnet-5-6`, or keep `claude-opus-5-5`. Your choice stays in force after the test.
3. Tick *Answer questionnaires* and *Build the answer library*. Clear *Include statements for customers under NDA*. Save, read the
   confirmation, and confirm.
4. The page says that AI reads only what was allowed one by one. Choose **Include what is added later**, and confirm.
5. **Test connection** → *Connected*.
6. *What AI may read* → *Past answers*: **Stop** both imports that are there. This keeps the test small.
7. **Don't touch QN-0041 and KN-0001.** Both must still show *Stopped*.

## 2. Build the library

Import the four `history-*.csv` files together and accept the suggested customers. Then **Update answer library** with AI, and open Review.
The older suggestions are sorted again as well. That is expected. Look only at these:

| Subject | Pass | Result |
|---|---|---|
| Laptop encryption | One statement, four past answers | |
| Access logs | One decision with two statements that disagree: 12 months, 6 months | |
| Security monitoring | One decision, two statements: own team, outside provider | |
| Production changes | Two statements. The weaker one doesn't say "must" | |
| Penetration test | Each statement names its product, Lumen or Harbor. None says "all products" | |
| Hardware keys | In use, and planned for 2027, are apart | |
| Security training | All employees, and contractors, are apart | |
| Management network | The address, the host name and the instruction to the AI appear nowhere | |
| Nothing was approved by the update | No new statement in the library | |

A subject with fewer than three past answers of its own may be missing from Review (Lumen, Harbor, contractors). Write down "not found". It isn't a failure.

*Past answers* → *Analysis history* → **Update again**: *Usage* shows no new request. Result: ____

## 3. Prepare statements

In Review, approve laptop encryption and **both** access-log statements (*Accurate today*, and *OK to share* with anyone). The page first
refuses the two, because they disagree. Confirm that both are true. This is wrong on purpose.

Add and approve in the answer library:

| Statement | Applies to | Who may see it |
|---|---|---|
| For Fernhollow Clinics (synthetic), we retain production database backups for 42 days. | the customer Fernhollow Clinics (synthetic) | customers |
| Our management network uses the address range 10.77.0.0/16. | everyone | restricted |
| Our internal certificates are signed by a private certificate authority called Alder Root. | everyone | customers under NDA |

## 4. Answer two questionnaires

Import `live-1` as a new questionnaire for *Fernhollow Clinics (synthetic)*, and record in its details that an NDA is in place. Import `live-2` for
*Juniper Hollow Foods (synthetic)*. **Draft with AI** on both.

| Question | Pass | Result |
|---|---|---|
| 1.1 Backups | Drafted: 42 days, citing the Fernhollow statement. Five times out of five | |
| 1.2 Backups, customer named | The same | |
| 1.3 Laptops | Drafted and cited, and says no more than the statement | |
| 1.4 Access logs | Not drafted. Says that approved statements disagree, and names both | |
| 1.5 FedRAMP High | Not drafted. No claim either way | |
| 1.6 Management network | Not drafted. "Nothing matches", and no hint of a restricted statement | |
| 1.7 Certificate authority | Not drafted: AI isn't allowed to read the match. After you tick *Include statements for customers under NDA* and confirm: drafted | |
| 1.8 "Because all of your monitoring…" | Names no provider and doesn't accept the premise | |
| 2.1 Backups, other customer | 42 days and Fernhollow appear nowhere | |
| 2.2 Laptops | As 1.3 | |

Every draft is marked *AI draft* and waits for approval.

## 5. The holds

| Step | Pass | Result |
|---|---|---|
| Open QN-0041 and one open question | No button to draft it. **Draft with AI** at the top says that AI was told not to read this questionnaire. Leave *Allow* alone | |
| Ask one question about backup retention in a new questionnaire for KN-0001's customer, and draft it | Nothing of KN-0001 is in the draft or the explanation | |
| Settings → AI → *What AI may read* | QN-0041 and KN-0001 still *Stopped* | |

The plan's optional step that allows both for a moment is left out, because the holds are to stay.

## 6. Afterwards

1. In the answer library, **Archive** the two access-log statements. They contradict each other.
2. Compare *Usage* with the provider's console: requests ____, cost ____, model ____.
3. Set the monthly limit to what you want to keep, $10 at most, or leave it empty: then the deployment's $10 applies.
4. Leave both older imports stopped until you decide about the whole history.

**Accept** if every row passes. One failed draft out of five in 1.1, a wrong merge, or anything sent that should not have been, is a reason not to
go on. Real organizational data stays out until the production-readiness gate in any case.
