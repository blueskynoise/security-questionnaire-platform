"""Token accounting and served-model evidence for out-of-band adjudication subagents.

    python eval/m31/oob_accounting.py <transcript dir> <run_id> [--out FILE]

Reads Claude Code subagent transcripts (JSON Lines, one per subagent) and keeps only the usage
counters and the model field of each API response. No message content is copied. A transcript
belongs to a batch when its prompt names that batch's answer file (`pred-<run_id>-round-NNN-batch-NNN`).

Per batch it reports the served model(s), the number of distinct model requests, and summed input,
cache-write, cache-read and output tokens. "Context size" is the last request's total input plus
output, which is the figure the harness reports as subagent tokens. Subscription accounting
(how these tokens count against plan limits) is not visible to the harness and is not estimated.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path


def batch_of(rows: list[dict], run_id: str) -> str | None:
    pat = re.compile(rf"pred-{re.escape(run_id)}-([A-Za-z0-9-]+?)\.jsonl")
    for r in rows:
        m = r.get("message") or {}
        if r.get("type") != "user" or not isinstance(m, dict):
            continue
        content = m.get("content")
        text = content if isinstance(content, str) else json.dumps(content)
        if hit := pat.search(text):
            return hit.group(1)
    return None


def account(path: Path) -> dict:
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    seen: dict[str, dict] = {}
    for r in rows:
        m = r.get("message") or {}
        if r.get("type") == "assistant" and isinstance(m, dict) and m.get("usage"):
            seen[m.get("id") or str(len(seen))] = {"model": m.get("model"), "usage": m["usage"]}
    reqs = list(seen.values())
    tot = Counter()
    for q in reqs:
        u = q["usage"]
        tot["input"] += u.get("input_tokens", 0)
        tot["cache_write"] += u.get("cache_creation_input_tokens", 0)
        tot["cache_read"] += u.get("cache_read_input_tokens", 0)
        tot["output"] += u.get("output_tokens", 0)
    last = reqs[-1]["usage"] if reqs else {}
    ctx = sum(last.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                                        "output_tokens"))
    return {"rows": rows, "requests": len(reqs), "served_models": dict(Counter(q["model"] for q in reqs)),
            "tokens": dict(tot), "final_context": ctx,
            "max_output_one_request": max((q["usage"].get("output_tokens", 0) for q in reqs), default=0)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("transcripts", type=Path)
    ap.add_argument("run_id")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    batches = {}
    for p in sorted(a.transcripts.glob("*.output")):
        try:
            acc = account(p)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        b = batch_of(acc.pop("rows"), a.run_id)
        if b:
            batches.setdefault(b, []).append(acc)
    total = Counter()
    models = Counter()
    for accs in batches.values():
        for acc in accs:
            total.update(acc["tokens"])
            models.update(acc["served_models"])
    out = {"run_id": a.run_id, "batches": len(batches),
           "subagents": sum(len(v) for v in batches.values()),
           "batches_with_more_than_one_subagent": sorted(b for b, v in batches.items() if len(v) > 1),
           "served_models_all_requests": dict(models), "tokens_total": dict(total),
           "note": "tokens are as reported by the API to the harness; subscription metering is not visible",
           "per_batch": {b: v for b, v in sorted(batches.items())}}
    if a.out:
        a.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "per_batch"}, indent=1))


if __name__ == "__main__":
    main()
