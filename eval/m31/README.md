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

## holdout2

- `eval/holdout2/` is an independently authored, sealed corpus. Its README describes how it was made.
- Evaluate it only once every approach is frozen.
- Record the file hashes in the design doc first.

```bash
/tmp/m31venv/bin/python eval/m31/run.py --datasets holdout2 --approaches A B C --out docs/evidence/m3.1/results-holdout2.json
```
