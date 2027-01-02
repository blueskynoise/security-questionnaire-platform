# M3.1 normalization experiment

Design, frozen before the experiments ran: `docs/evidence/m3.1/design.md`. Report: `docs/evidence/M3.1.md`.

These scripts are experimental and sit outside the product. The engine's default grouping stays `exact`.

## Setup

The scripts need numpy, fastembed (local embeddings) and, for approach D only, the `anthropic` SDK.

```bash
python3 -m venv /tmp/m31venv && /tmp/m31venv/bin/pip install numpy fastembed anthropic
```

## Runs

```bash
# A (exact), B (scope-aware), C (semantic discovery + rule adjudication) on dev and regression
/tmp/m31venv/bin/python eval/m31/run.py --datasets dev regression --approaches A B C \
  --out docs/evidence/m3.1/results-dev-regression.json

# Analysis of missed contradictions (writes docs/evidence/m3.1/contradiction-misses.json)
/tmp/m31venv/bin/python eval/m31/contradictions.py regression dev

# Diagnostic: discovering candidates through answers to similar questions
/tmp/m31venv/bin/python eval/m31/question_context.py

# Question-context discovery experiment (design and criteria fixed first:
# docs/evidence/m3.1/question-context-design.md). Holdout2 is reported as informed, not independent.
/tmp/m31venv/bin/python eval/m31/qctx.py --datasets dev regression holdout2 \
  --out docs/evidence/m3.1/results-question-context.json
```

## Approach D (model adjudication)

D needs `ANTHROPIC_API_KEY` in the environment. Without the key it exits and reports that D was not evaluated. It has no mocked mode.

- Model and prompt are fixed in `llm.py` (`MODEL`, `PROMPT_VERSION = "d1"`). They must not be changed (design, Amendments 2 and 3).
- Budget per corpus run: 2,000 model calls, shared by nominated pairs and clique anchor checks. Total: $100 at list price, enforced from the cache across runs (`MAX_TOTAL_USD`).
- Responses are cached in `eval/m31/cache/` and ignored by git, because they quote statements. Re-runs make no repeat calls.
- Restricted clusters are never sent to the model.

Check the key without printing it (the Models API call is free):

```bash
/tmp/m31venv/bin/python -c "import os,anthropic; assert os.environ.get('ANTHROPIC_API_KEY'); print(anthropic.Anthropic().models.retrieve('claude-opus-5-5').id)"
```

Run order (Amendment 3), one run each:

```bash
/tmp/m31venv/bin/python eval/m31/run.py --datasets holdout2 --approaches D --out docs/evidence/m3.1/results-d-holdout2.json
/tmp/m31venv/bin/python eval/m31/run.py --datasets regression --approaches D --out docs/evidence/m3.1/results-d-regression.json
/tmp/m31venv/bin/python eval/m31/run.py --datasets dev --approaches D --out docs/evidence/m3.1/results-d-dev.json
```

## Approach D as separate stages (Amendment 4)

`dpipe.py` runs D as stages that each read and write one run directory (`eval/m31/runs/<run_id>/`):
discovery, request preparation, adjudication, prediction ingestion and validation, group construction,
and scoring. Scoring and grouping need no API connection. Both inference modes write the same
prediction records and go through the same validation, `llm.interpret`, clique grouping and `score.py`.

- **API mode** (billed): `dpipe.py api` sends outstanding requests to `https://api.anthropic.com`
  with the frozen `d1` request, using the key in the variable named by `--api-key-env`
  (default `ANTHROPIC_API_KEY`). `--max-usd` is required and is enforced per run from returned usage,
  under the global `MAX_TOTAL_USD`.
- **Out-of-band mode** (no API key, no separate billing): `dpipe.py export` writes batches holding
  only a request id, S1 and S2 per pair; `dpipe.py prompt <batch>` prints the adjudicator text; the
  answers (JSON Lines) come back through `dpipe.py ingest`.

Every run is labelled `exploratory` or `formal` and records its mode. Raw prediction files are stored
unchanged, write-once, with their sha256 in `raw/MANIFEST.jsonl`; every later stage re-checks the hashes.
Restricted clusters never appear in a request. `holdout2` is refused until the revised protocol is approved.

```bash
P=/tmp/m31venv/bin/python
$P eval/m31/dpipe.py init --run eval/m31/runs/<id> --dataset dev --mode oob --label exploratory [--sample 40 --seed 1]
$P eval/m31/dpipe.py export --run eval/m31/runs/<id> --batch-size 20
$P eval/m31/dpipe.py ingest --run eval/m31/runs/<id> --file answers.jsonl --executor "<who answered>" --model "<as reported>"
$P eval/m31/dpipe.py group --run eval/m31/runs/<id>   # repeat export/ingest/group until "complete"
$P eval/m31/dpipe.py score --run eval/m31/runs/<id>
```

`group` writes a new round of anchor-check requests whenever the clique rule needs a pair nobody has
been asked about. When it reports `complete`, the grouping is exactly what the in-process run gives
for the same answers (tested in `tests/test_dpipe.py`).

Tests (no API, no embeddings): `cd backend && uv run pytest ../eval/m31/tests`.

Evidence from completed runs:
- `oob_accounting.py <transcript dir> <run_id> --out FILE`: served model and token counts per subagent.
- `danalysis.py eval/m31/runs/<run> --out FILE` (refuses holdout2): adjudication confusion against
  C, the wording pairs only D merged, the clique anchor effect, contradiction differences, and
  requests containing gold-restricted text. The formal out-of-band results are in
  `docs/evidence/M3.1-D-oob.md`.

## holdout2

- `eval/holdout2/` is an independently authored, sealed corpus. Its README describes how it was made.
- Evaluate it only once every approach is frozen.
- **No longer unseen.** The final review of the answer library (`docs/evidence/X9-final-review.md` §2) used it. A decision
  about approach D needs a new set.
- Record the file hashes in the design doc first.

```bash
/tmp/m31venv/bin/python eval/m31/run.py --datasets holdout2 --approaches A B C --out docs/evidence/m3.1/results-holdout2.json
```
