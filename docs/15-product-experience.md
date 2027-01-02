# 15 — Product experience initiative (X1–X7)

Started 2027-01-01 at the product owner's request, after an interactive review of the deployed
application with the synthetic SynthCo dataset. The reviewer's separate document did not reach the
implementer; this plan works from the findings written in the request itself.

**The standard.** One person can run the whole questionnaire operation, and feels relieved after opening
the application. Every screen answers what needs them, what is blocking them, and what to do next. The
deterministic engine, approvals, provenance, disclosure rules and the AI data boundary stay as they are.

## 1. Where things stood

| Area | Already there | Gap |
|---|---|---|
| Questionnaire editor | Autosave, versions, keyboard map, citations, separate approvals | List, editor and filters could disagree; Enter did nothing for manual questionnaires; actions wrapped below the fold; one question at a time by hand |
| Drafting | Governed retrieval, deterministic checks, one authorization boundary | Every kind of "no answer" read as *No knowledge*; questions phrased as "our data" were refused; one statement the AI may not read blocked the whole question |
| AI setup | Policy modes, pinned destinations, holds, audit | Six separate steps found one failed request at a time; spending limits required; revoking needs database ids; a limit above the deployment ceiling was accepted silently |
| Import | Safe, resumable, full provenance, duplicate detection | A file that can't be used stays "needs attention" for ever; counts before exceptions; no single next step |
| Corpus creation | Deterministic grouping, conflicts, freshness signals | 3,762 answers became about 500 decisions; no AI consolidation; no guided decision |
| Review | Triage, accept, merge, split, relationships | Only the first 100 suggestions reachable; evidence and conflicts below the buttons |
| Search | History search, statement search | Global search finds screens, not content |
| Overview | Counts for questionnaires | Ignores history and knowledge, so a full workspace read as empty |

## 2. Plan

Order: what is wrong first, then what unblocks the next step. Each milestone is usable by itself.

| | Milestone | Done when |
|---|---|---|
| **X1** | Trustworthy drafting and a dependable editor | The 42-day scenario drafts with its citation and still needs approval; each reason for not drafting reads differently and says what to do; the seven editor defects have browser checks; the decision, list and evidence are in view at 1100, 1280 and 1440 px |
| **X2** | AI setup one person can finish | One readiness list names everything missing before anything is tried; no spending limit has to be set; the effective deployment limit is shown and a higher one is refused; access is granted and taken back by name, never by id |
| **X3** | Import worth watching | Files can be dropped on the page and checked before anything is stored; exceptions come first; a file can be excluded with a reason and brought back; the finished state names the next step |
| **X4** | Build answer library | One action after import; AI proposes, never approves; equal statements merge, conflicts and scope differences stay apart; a rerun costs nothing for unchanged material and repeats no decision |
| **X5** | Guided review | Each decision shows the question, the values found, the evidence and the conflicts before the buttons; the whole queue is reachable; approve-and-next, defer and undo work from the keyboard |
| **X6** | Search that finds answers | One search covers approved statements, past answers, questionnaires, questions and suggestions, each labelled by what it may be used for; past answers are available beside the editor |
| **X7** | Overview and one vocabulary | The overview answers the four questions above in first-run and mature states; the words in §3 are used everywhere |

## 3. Words people see

Internal names stay in code, events and the documents that describe them.

| On screen | Internal name | Never shown |
|---|---|---|
| **Answer library** | corpus | Corpus |
| **Statement**, **approved statement** | knowledge item, approved revision | Knowledge item, KN revision |
| **Suggested statement** | knowledge candidate | Candidate |
| **Past answers** | historical answers | Historical record |
| **Import** | historical import batch | Batch |
| **Find recurring answers** | normalization run (deterministic) | Normalization |
| **Build answer library** | the same run followed by AI consolidation | |
| **Analysis history** | runs and coverage | Runs |
| **Import details** | reconciliation | Reconciliation |
| **Review status** (up to date, due, overdue) | freshness | Freshness |
| **Suggest for review** | promote an atom to a candidate | Make this a candidate |
| **Create draft statement** | draft knowledge from a candidate | |
| **Accurate** / **OK to share** | technical accuracy / disclosure approval | Two separate decisions, always |
| **AI may read this** | processing authorization | Processing authorization, D27, permit |
| **Hold** | processing hold | On hold, for a suspended statement |
| **Version**, **in use** | revision, in force | Revision |
| **Sources** | provenance | Provenance |
| **Still true** | reconfirmation | Reconfirm |
| **Possibly wrong** | reverification flag | |
| **Who may see it** (anyone, under NDA, internal only, restricted) | disclosure class | Disclosure |
| **Expert** | SME | SME |

Copy rules: say what happened and what to do next in one or two short sentences; name the thing, not its
id; put a technical reason behind *Details*; never "No knowledge" when something was found.

## 4. Measures

Taken per milestone on synthetic data and kept in `docs/evidence/`: decisions needed per thousand past
answers, clicks or keys per completed question, grounded draft rate, false abstention rate, incorrect
merge rate, conflict recall, unauthorized disclosures (must be zero), model calls and cost at list price.
Held-out sets (`docs/08-evaluation-strategy.md`) are not used for tuning.

## 5. Status

Status words are those of `09-roadmap.md` (D19). Nothing here is Independently verified.

| Milestone | Status | Evidence |
|---|---|---|
| X1 | Tested | `evidence/X1-drafting-and-editor.md` |
| X2 | Tested | `evidence/X2-ai-setup.md` |
| X3 | Tested | `evidence/X3-imports.md` |
| X4 | Tested | `evidence/X4-library.md` |
| X5 | Tested | `evidence/X5-review.md` |
| X6 | Tested | `evidence/X6-search.md` |
| X7 | Tested | `evidence/X7-overview.md` |
| Independent review of X1–X7, and a walk through a new workspace | 20 findings, and 11 in the changes made in answer, all changed and tested | `evidence/X8-independent-review.md` |
| Final review before deployment: five more independent readers, the seven wrong merges, AI permission apart from disclosure, migration and rollback | Tested. All findings changed and tested, except the minor ones listed there | `evidence/X9-final-review.md` |
