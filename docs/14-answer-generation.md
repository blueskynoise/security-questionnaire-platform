# 14 — AI-assisted answer generation (M5)

Status: implemented; the test with the real provider is planned in
`evaluation/post-deployment-acceptance.md`. No paid inference has been run by the project; the Anthropic adapter is exercised only with a fake client in tests. Real inference starts only
when the operator configures a key, turns AI on for answering questionnaires and starts a run.

## 0. Two separate uses of AI

| | **Build the answer library** | **Answer questionnaires** |
|---|---|---|
| Purpose | Turn past answers into suggested statements, one decision per question | Draft an answer to one question of a live questionnaire |
| Turned on in Settings → AI | On its own | On its own. Neither permission covers the other |
| Started by | *Update answer library*, by a person | *Draft with AI*, by a person |
| Workload and prompt | `normalization`, `library.arrange.v1` | `generation`, `generation.answer.v2` |
| What is sent | Past questions and single sentences of past answers, in groups of related ones. Not sent: restricted or flagged answers, embedded instructions, imports AI was stopped from reading | One question, a stand-in for the customer's name, and up to 8 or 10 approved statements that may be used for this customer. Never past answers |
| What comes back | Which sentences say the same, a wording for them, what disagrees, a suggestion who may see it | An answer with its citations, or why there is none |
| What it can create | Open suggestions. Never a library statement | A draft. Never an approved answer |
| Checked by rules afterwards | Every sentence is placed; the wording says no more than its sources; statements that differ materially are separated again | Every citation is one that was sent, still valid and approved; numbers and strong words have a source |
| What happens without AI | Rules group the past answers by question. Wordings are not merged | Search in the library and in past answers; the person writes |
| Code | `sqp/library/` | `sqp/generation/` |

**These two are the only operations that send content to an external model.** *Test connection* also calls
the provider. It asks whether the model exists, sends nothing from the workspace and uses no tokens.

Everything else is done here, by rules or by people: reading files, suggesting customers, splitting answers into
sentences, restriction marks, grouping and conflicts without AI, every check on a model's reply, search,
retrieval for drafting (including the ranking by meaning, whose small model runs inside the image),
validation, approvals, freshness, and export. The processing policy knows more kinds of work (interpretation,
validation, translation for experts, embeddings). Nothing uses them, and AI settings never turn them on.

**No budget has to be set.** With a key on the server, a purpose turned on and its confirmation, AI can be
used. The deployment's ceiling (`SQP_AI_SPEND_CEILING_USD`) always applies and is shown. A workspace may set
a lower limit, and a higher one is refused (§4).

## 1. What it does

In the questionnaire workspace, a compliance user or administrator chooses **Draft with AI** for one
question, the selected questions or every unresolved question. A background job (queue `generation`):

1. re-reads the requester's current access for every question (losing access stops the run);
2. retrieves **governed** knowledge for the question through `knowledge.retrieval` only: approved,
   current, disclosure-eligible statements for this questionnaire's customer, NDA and scope. At most 8
   are offered (10 with semantic retrieval, §1.1); ineligible matches are counted and explained but never sent (restricted statements are
   not even counted, because results are readable by everyone who can read the questionnaire);
3. if nothing eligible matches, records **No matching statement** without calling a model;
4. otherwise asks the D27 boundary (`authorize()`) for a permit covering the question and each statement.
   Processing authorization is separate from relevance, sufficiency, approval and disclosure: a
   statement may be eligible to answer with but not authorized to send to a provider (holds, restricted
   records, revoked sources, unauthorized workloads, suspension). A statement the AI may not read is
   left out before the request is built and the result says so; the whole question is refused only when
   the question itself, or every usable statement, is not permitted;
5. reserves the worst-case cost in the usage ledger (§4) and calls the provider through
   `AIGateway.invoke` with the registered prompt `generation.answer.v2`. The prompt text is fixed in code;
   question and statements travel only as content items, as JSON data, with customer identifiers
   pseudonymized. The instructions say who is asking and what a stand-in means, because a model that is
   not told refuses questions phrased as "our data" (`evidence/X1-drafting-and-editor.md`);
6. validates the structured output (§3), restores pseudonyms and re-checks every cited statement just
   before saving;
7. saves an **AI draft** answer version, with citations, when the question has no current answer.
   Otherwise the draft is stored as a **suggestion** beside the existing answer, which is never replaced
   silently. A person applies or dismisses it.

Nothing is approved, exported or submitted automatically. Approval goes through the normal flow, which
re-checks citations. Editing an AI draft produces origin `ai_draft_edited`, so metrics can distinguish
unedited approvals from edited ones.

### 1.1 Semantic retrieval (optional, off by default)

By default knowledge is found by shared words: a statement is a candidate only if it shares a word with
the question. With `SQP_SEMANTIC_RETRIEVAL=true` on the web and worker services, every approved
statement is a candidate and the order is similarity of meaning, so a reworded question still finds its
statement.

- **The model.** `bge-small-en-v1.5` (MIT licence, 384 dimensions, quantized ONNX export, 66 MB), run
  inside the application with ONNX Runtime on the CPU. It is an embedding model, not a language model:
  it turns a text into numbers and writes nothing. No text leaves the deployment, so it is not a data
  destination and needs no processing policy (D5, O5).
- **Where it comes from.** The image build downloads two files at a pinned revision and checks their
  SHA-256 (`ops/fetch-embedding-model.py`). The running application downloads nothing. With the flag on
  and a file missing or altered, web and worker refuse to start.
- **What it changes.** Only the order of candidates. Every candidate still passes the same eligibility
  check (approval, disclosure, customer, NDA, scope), and the draft is validated as before.
- **Word matches keep a place.** Of the 10 statements offered, 8 are the closest in meaning and 2 are the
  closest word matches that meaning ranked lower. Measured on the C1 set, an embedding places a short
  negative statement ("We do not offer mobile applications") far below the question it answers, while
  word overlap ranks it first.
- **Nothing is screened out as irrelevant.** No similarity threshold separates questions the corpus can
  answer from those it cannot (measured), so with the flag on almost every question reaches the model,
  which then decides whether the statements are sufficient. Expect a model call for every question.
- **Vectors** are derived data in `knowledge_embeddings`, one per approved revision, keyed by model and
  by a hash of the text embedded. They are built on demand and when the worker starts
  (`python -m sqp embeddings`), and deleted with their revision.
- **Customer names** are replaced by "the customer" in both the statement and the question before
  anything is embedded (A10).
- The draft's details show *Knowledge searched by: Meaning (local model)* or *Shared words*.

Cost, measured on 2 CPU threads: about 6 ms per statement once, about 10 ms per question, about 200 MB
more memory in each web and worker process, and about 280 MB more image. English only.

## 2. Outcomes (per question, per run)

| Outcome | Meaning |
|---|---|
| `drafted` | AI draft saved as the current answer (status Drafted) |
| `suggested` | an answer already existed; the draft is offered beside it |
| `insufficient` | no eligible knowledge, or the model said the knowledge does not answer (status, explanation and missing information recorded) |
| `not_authorized` | the processing policy withheld the question or every usable statement |
| `refused` | the provider declined (stop reason `refusal`) |
| `failed` | provider error after bounded retries, or output that failed validation |
| `budget` | not attempted: a spending or request limit stopped the run |
| `cancelled` / `skipped` | cancelled by a person, or the question was resolved or the questionnaire closed meanwhile |

### 2.1 What the person sees

`generation/outcomes.py` turns outcome, reason and retrieval into one category per distinct next step:

| Category | Shown as | When |
|---|---|---|
| `no_match` | No matching statement | nothing approved matched. Never used when something did |
| `locked` | The match can't be used here | a closer statement exists but is not usable (not approved for sharing, other customer, no NDA, out of scope, under review) |
| `ai_not_permitted` | AI may not read a matching statement | the processing policy withheld it; a person can still insert it |
| `insufficient_evidence` | The statements don't answer this | the model read them and they do not cover the question |
| `conflicting` | Approved statements disagree | the model or a confirmed contradiction says so |
| `needs_scope` | The question is unclear | materially different readings |
| `false_premise` | The question assumes something untrue | |
| `changed` | Knowledge changed while drafting | a cited statement stopped being usable before saving |
| `validation_failed` | Draft discarded by the checks | no usable citation, or no text (§3) |
| `provider_error`, `refused`, `stopped`, `skipped` | as named | |

A run stops early on budget exhaustion, a missing or rejected credential, an unavailable provider, three
consecutive failures, or the requester losing access. The stop reason is shown in plain words.

## 3. Validation flags (deterministic, not model judgments)

`unknown_citation` (cited an id it was not given; removed), `uncited`, `empty_answer`,
`unsupported_number` (a number absent from the cited statements), `stronger_assertion` (always, all,
guaranteed…), `new_commitment` (will, commit, agree…), `long_answer` (over the template limit),
`partial_support`, `false_premise`, `unrecognized_customer_reference`. An answer that cites nothing it
was given (`uncited`) or has no text (`empty_answer`) is discarded and recorded as failed validation, not
as missing knowledge. The other flags never block saving a draft; they are shown as "Check before approving".

## 4. Cost and usage safeguards

- No limit has to be set (D30). The deployment ceiling `SQP_AI_SPEND_CEILING_USD` (default $25 a month) is
  the limit; `0` turns paid AI off. A workspace limit is optional and can only be lower: a higher one is
  refused (`above_deployment_limit`) and names the effective limit. A limit of $0 stored by an earlier
  version still stops requests, and is shown with a button that removes it.
  Optional daily limit, requests-per-day limit (300), max output tokens (2,000), effort (`low`), and max
  questions per run (200).
- Before each request the gateway takes a Postgres advisory lock, checks the limits and **reserves** the
  worst-case cost at list price: max output tokens, plus the prompt at 2.5 ASCII characters per token,
  where every UTF-8 byte of a non-ASCII character counts as a full token (CJK text and similar
  scripts are not under-reserved). Near a long-context threshold the long-context rates are reserved.
  Concurrent runs or workers serialize on the lock, so they cannot exceed a limit together.
- After the call the reservation is settled with provider-reported tokens. If usage is not reported
  (timeout, crash, malformed response) the reserved maximum **stays counted**. Unknown usage is never
  recorded as zero. A request the provider rejected before processing (4xx) is recorded as not billed.
- Retries are bounded (`SQP_AI_MAX_ATTEMPTS`, default 2); the SDK's own retries are disabled so every
  attempt is reserved and recorded. An attempt ends after 90 s of silence, and in any case once the reply
  takes longer than the longest allowed one would at 20 tokens per second. An error reported after the reply
  had begun is tried again like any other outage, and its usage counts as unknown.
- List prices used for estimates (USD per million tokens): Opus 5.6 and 5.5 $4 / $20, Sonnet 5.6 and 5.5
  $2 / $10, Haiku 5.5 $0.10 / $0.50. Estimates are labelled as such; the provider's billing is authoritative.

## 5. Credentials

A destination names a credential **reference**, `env:ANTHROPIC_API_KEY` or `env:SQP_AI_KEY_<NAME>`, never
a value. The key exists only in the server environment. The API reports only `credential_configured:
true|false`. The key is never sent to the browser, written to logs, events, decisions or errors, or
included in diagnostic responses. Changing a destination's model or credential reference changes its
configuration digest, which lapses its authorization until a new policy version authorizes it again. A
configured credential therefore never means an authorized provider.

## 6. AI settings (Settings → AI)

Requires the admin or compliance role **and** the processing grant. An administrator without the grant can
give it to themselves there; the change is audited. Changing the connection needs the admin role.

| Part | What it does |
|---|---|
| Connection | Provider, model, whether the server has a key, and *Test connection*: one call to the provider's model endpoint, which sends nothing from the workspace and uses no tokens |
| What AI helps with | *Answer questionnaires* and *Build the answer library*. One save, one confirmation that says in plain words what may be read (12 §2.1) |
| What AI may read | Imports, questionnaires and stopped statements by name, with *Stop* and *Allow* |
| Usage | This month's estimate against the effective limit, requests today, recent runs by questionnaire |
| Advanced | Optional lower limits, data handling (general or one-by-one permission, identifiers, sensitive answers, second person), further connections, and the full record of permission changes, decisions and requests |

**Readiness.** `sqp/ai/readiness.py` answers "what stands in the way?" as one list: connection, key,
permission, limits, this questionnaire, and whether any approved statement may be used. Each problem names
its fix. AI settings and the drafting dialog show the same list before anything is tried. It is advice:
`boundary.authorize` still decides every request.

## 7. Instrumentation

`GET /api/generation/metrics[?questionnaire_id=]` returns two groups:

- **observed** counts of stored records: runs; outcomes; insufficient reasons; failures; validation
  flags; retrieval coverage; distinct statements cited; requests by status; reported tokens; requests
  with unknown usage; estimated cost; machine-measured request time; AI draft and edited versions;
  approvals by answer origin; manual resolutions; unresolved questions; authorization denials;
- **derived** ratios of those counts.

No model-inferred judgment is mixed in, and there is no human time tracking. Events carry ids, counts
and codes, never question, knowledge or answer text.

## 8. Manual workflow without AI

With no provider, a disabled policy or a $0 limit, the workspace behaves exactly as in M2–M4. **Draft with
AI** explains why it is unavailable and says manual answering continues.

## 9. Known limitations

- By default retrieval is lexical (word overlap). Paraphrases with no shared vocabulary may find nothing
  and yield *No matching statement*. Semantic retrieval (§1.1) addresses this and is off by default.
- Semantic retrieval has been measured on 154 synthetic statements only. It compares the question with
  every approved statement in memory; behaviour at several thousand statements is not yet measured.
- One active run per questionnaire. Runs are sequential per question (no parallel requests within a
  run). A run whose worker died (crash, redeploy) is finished as *interrupted* after 15 minutes without
  progress, when someone starts a new run or cancels it; until then it shows as running.
- The deterministic provider (`SQP_AI_DETERMINISTIC_PROVIDER=true`) is a rule-based stand-in for tests
  and offline demos, and is labelled as such. It is not AI and should not be used to judge answer
  quality.
- Validation flags are heuristics. They can miss problems and can flag acceptable answers.
- Cost estimates use list prices and conservative token estimates. Prompt caching and batch discounts
  are not used.
