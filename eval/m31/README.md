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
```

## Approach D (model adjudication)

D needs `ANTHROPIC_API_KEY` in the environment. Without the key it exits and reports that D was not evaluated. It has no mocked mode.

- Model and prompt are fixed in `llm.py` (`MODEL`, `PROMPT_VERSION = "d1"`). They must not be changed once holdout2 has been evaluated (design §2.1).
- Budget per corpus run: `--opts '{"max_calls": 2000}'`. In total: 6,500 calls and $100 (design, Amendment 1).
- Responses are cached in `eval/m31/cache/` and ignored by git, because they quote statements. Re-runs make no repeat calls.
- Restricted clusters are never sent to the model.

```bash
/tmp/m31venv/bin/python eval/m31/run.py --datasets dev --approaches D --out docs/evidence/m3.1/results-d-dev.json
```

## holdout2

- `eval/holdout2/` is an independently authored, sealed corpus. Its README describes how it was made.
- Evaluate it only once every approach is frozen.
- Record the file hashes in the design doc first.

```bash
/tmp/m31venv/bin/python eval/m31/run.py --datasets holdout2 --approaches A B C --out docs/evidence/m3.1/results-holdout2.json
```
