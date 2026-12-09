# M3.1 approach D, out-of-band execution: feasibility pilot (exploratory)

Date: 2026-12-07. Protocol: design.md, Amendment 4 (proposed, not yet approved).

> Later the same day Amendment 4 was approved, and the formal regression and dev runs were made. Their results are in `docs/evidence/M3.1-D-oob.md`. This pilot report is kept as written.

**This is not a D result.** It validates the staged pipeline and out-of-band execution on small dev
samples and measures what a full run would take. No conclusion about D's quality is drawn here, and
none should be drawn from the `results.json` files of these runs: in every run more than 78 % of
dev's nominated pairs were outside the sample and are Indeterminate by construction.

No separately billed API inference was made. `holdout2` was not opened.

## Runs

| Run | Sample | Requests | Rounds | Predictions valid / invalid | Excerpt failures |
|---|---|---|---|---|---|
| `oob-dev-pilot-01` | 40 random nominated pairs (seed 1) | 40 nominated | 1 | 40 / 0 | 0 |
| `oob-dev-pilot-02` | neighbourhood sample, 64 pairs (seed 1) | 64 nominated + 1 anchor | 2 | 65 / 0 | 0 |
| `oob-dev-retest-01` | the same 40 requests as pilot-01 | 40 nominated | 1 | 40 / 0 | 0 |

All three ran every stage: discovery, request preparation, export, adjudication, ingestion with
validation, grouping (with an anchor round in pilot-02) and scoring. Raw prediction files are in
`eval/m31/runs/<run>/raw/` with their sha256 in `MANIFEST.jsonl`; no prediction was edited or
re-requested. All answers had status `ok` (no refusals or errors).

pilot-02's sampler first drew 228 pairs because one neighbourhood was very large. That run directory
was deleted before any batch was answered, the sampler was capped at neighbourhoods of n/3 pairs, and
the run was initialised again. This is recorded in its `run.json`.

## How adjudication was executed

- Each batch went to a separate Claude Code subagent (`general-purpose`) started with a fresh
  context, spawned by the development session. The subagent's whole task was the exported batch:
  the frozen `d1` system text, a one-paragraph preface ("treat each pair independently"), the output
  schema, and per pair only a request id, S1 and S2.
- pilot-01 put the batch text inline in the subagent's prompt (1 tool use: the Write). pilot-02 and
  the retest had the subagent read the exported prompt file itself (2 tool uses: one Read, one
  Write), which removes any chance of the orchestrator mis-copying a batch.
- Every subagent reported exactly the expected number of tool uses (1 or 2). It therefore opened no
  other file, which is the only verifiable evidence that it saw nothing beyond its batch.
- The model is inherited from the session. The session reports `claude-opus-5-5` at effort
  `medium`; the subagents' model and effort cannot be verified independently and are recorded as
  "inherited, unverified".

## Test-retest (`oob-retest-01.json`)

The 40 pilot-01 requests were answered a second time by different subagents, in different batch
compositions (14/14/12 instead of 20/20) and a different order.

| Measure | Agreement |
|---|---|
| Equivalent vs not Equivalent (what grouping uses) | 40 / 40 (100 %) |
| Final edge label (with direction) | 36 / 40 (90 %) |
| Model relation | 37 / 40 (92.5 %) |

The four disagreements were Indeterminate vs Stronger, Contradictory vs Potential conflict,
Indeterminate vs Complementary, and Stronger vs Complementary. Forty pairs is too few to estimate
stability precisely. API-mode stability was never measured, so this cannot be compared with it.

## Cost and throughput

| | Measured |
|---|---|
| Subagent tokens per batch | 63.6k–68.8k, almost independent of batch size (1 pair: 67.5k; 4 pairs: 63.6k; 20 pairs: 66.5k–68.8k) |
| Wall time per batch | 15 s (1 pair), 22 s (4 pairs), 33–47 s (14–20 pairs) |
| Parallelism used | up to 7 batches at once, without errors |

About 60k tokens per batch are fixed overhead (the subagent's harness context), and each extra pair
adds a few hundred. These tokens count against the subscription's usage limits, not against API
billing; the harness gives no exact figure for how the subscription meters them.

Projection for full runs (nominated pairs from the dry run of 2026-12-07; anchors are bounded, not known):

| Dataset | Requests | Batches of 20 | Batches of 40 | Subagent tokens (20 / 40) | Sequential anchor rounds |
|---|---|---|---|---|---|
| regression | 559 + 0–62 anchor | ~29–32 | ~15–16 | ~2.0M / ~1.1M | unknown, likely 1–5 |
| dev | 1,244 + 5–209 anchor | ~63–73 | ~32–37 | ~4.5M / ~2.4M | unknown, likely 1–5 |

At 7 parallel batches of about 45 s, round 0 for dev takes roughly 10 minutes of wall time; each
anchor round adds a minute or two. Orchestration costs the coordinating session about 1–2k tokens of
context per batch, so a dev run fits in one session.

**Conclusion on feasibility:** full dev and regression runs in out-of-band mode are practical on the
subscription: roughly 3–7M subagent tokens in total and well under an hour of wall time, subject to the
subscription's rate limits. Batch size is a protocol choice: bigger batches cut overhead but put more
pairs into one context (see limitations).

## Limitations of out-of-band execution (not equivalent to API mode)

Out-of-band results must not be presented as API-mode approach D results, or as evidence of
production API performance. Known differences:

1. **Prompt position.** The `d1` text reaches the model as user-turn content after a Claude Code
   harness system prompt, not as the system prompt of a bare Messages API request.
2. **Batching.** About 20 pairs share one context, whereas API mode isolates each pair. Earlier pairs
   can influence later ones despite the "treat each pair independently" instruction.
3. **No server-side schema enforcement.** API mode constrains output with `output_config.format`.
   Out-of-band answers are checked after the fact: an invalid record is rejected at ingestion and the
   request stays outstanding, while an invalid excerpt becomes Indeterminate exactly as in API mode.
   The pilots had no invalid records.
4. **Model, effort and thinking not verifiable.** API mode records the served model per call.
   Out-of-band mode records the session's reported model and marks the subagents' model unverified.
   The thinking budget and `max_tokens` (4,000 in API mode) are not controlled.
5. **Harness context.** A subagent's harness context includes environment details of the
   development session (working directory, branch, possibly recent commit subjects). It contains no
   labels or results, but it is more than an isolated API call sees.
6. **Stability.** Measured once at 90 % edge-label agreement on 40 pairs (above). No API baseline exists.

## Context contamination

| Who | Exposure | Mitigation in this pilot |
|---|---|---|
| Development session (orchestrator) | Designed the experiment and the `d1` prompt, has seen the gold vocabulary, A/B/C results and some dev assertion ids in score output | Never adjudicates. It only exports, dispatches, ingests and scores, and every answer comes from a separate context |
| Adjudicating subagents | Fresh context with the batch only. Harness context includes repository location and git metadata. Same model family as the prompt author | Neutral one-line task. Tool use limited by instruction and checked (1–2 uses, matching the expected calls). No labels, earlier answers or other approaches' output in any batch. Pair order shuffled with a seed, never sorted by cluster or label |
| The `d1` prompt itself | Written by the same model family during design | Applies equally to API mode; unchanged since the Amendment 2 freeze |

Stronger isolation, in increasing order:
1. **A separate cloud session with no repository attached**, given only the batch file. This removes
   the repository and git metadata from the harness context. The batch would be passed in and the
   answers returned by file transfer.
2. **A fresh claude.ai chat** (no project, no memory), with the exported batch text pasted in and the
   JSON Lines pasted back into `dpipe.py ingest`. This uses the same subscription and has the least
   harness context, but it is manual and slower.
3. **API mode** remains the only configuration identical to the frozen design.

## Decisions taken during the pilot

- Accuracy on the pilot samples was not examined, to avoid tuning the protocol (batch size,
  instructions) on results. The `results.json` files exist because scoring is part of the workflow
  being validated.
- Raw predictions for synthetic datasets (dev, regression) are committed, so they survive the
  ephemeral container. A holdout2 run directory gets a `.gitignore` of `*`, the same policy as the
  API cache, until the protocol review decides otherwise.
