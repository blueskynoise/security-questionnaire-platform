# M3.1 approach D run: blocked

Date: 2026-12-06

Approach D was **not run**. No model call was made, and no D result exists on any dataset.

## What failed

The API key check came before any run:

```
/tmp/m31venv/bin/python -c "import os,anthropic; assert os.environ.get('ANTHROPIC_API_KEY'); print(anthropic.Anthropic().models.retrieve('claude-opus-5-5').id)"
```

It failed at the first assertion (`AssertionError`). `ANTHROPIC_API_KEY` is not set in the session environment. The Models API request was never sent.

## What did run

- `python3 -m venv /tmp/m31venv && /tmp/m31venv/bin/pip install numpy fastembed anthropic`: succeeded.

## What did not run

- `eval/m31/run.py` for D on holdout2, regression and dev. Nothing was executed.
- No result files, run log or adjudication samples were produced.
- No code, prompt, model, setting or threshold was changed. `eval/holdout2/` was not opened.

Under design §5, D is still **not evaluated** until a run is made with the key present. Use the same frozen configuration and run order (Amendment 3).
