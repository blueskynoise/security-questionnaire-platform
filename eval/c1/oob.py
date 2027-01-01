"""Out-of-band answers for captured requests (see worker.py): build batches, then ingest the results.

Used when no API key can be used from the evaluation machine. Each batch file holds the product's
registered system prompt, its output schema and up to N captured requests, verbatim. A fresh model
session with no other context answers one batch and writes one JSON file. The coordinating session
builds batches and ingests results; it never writes an answer itself (it can see the gold).

  python3 eval/c1/oob.py batch  <requests-dir> <label-dir> [--size 25]
  python3 eval/c1/oob.py ingest <requests-dir> <label-dir>

`ingest` accepts an output only if it has exactly the schema's fields with allowed values; anything
else is written as an invalid answer, which the product then reports as a failed request. Raw batch
outputs are never edited; their hashes are listed in MANIFEST.json.

This is not the API: no structured-output enforcement, no control of effort or thinking, batches of
requests share one context, and the session has its own system prompt around the task. Results are a
separate configuration, not evidence of API behaviour.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

INSTRUCTIONS = """\
You are standing in for a language-model API endpoint in an offline evaluation. All data is synthetic.

Below are a SYSTEM PROMPT, an OUTPUT SCHEMA and {n} independent REQUESTS. Each request is the complete
user message of a separate API call. For every request, produce the single JSON object that the system
prompt and the output schema require for that request.

Rules for this stand-in task:
- Treat every request as if it were the only one you had ever seen. Never let one request's content
  inform another's answer.
- Use nothing but the system prompt and the content of that request. No outside knowledge.
- Do not skip, merge or reorder requests.
- Write your results, with the Write tool, to this exact path:
  {out}
  as one JSON array, in request order, of objects {{"key": "<the request's key>", "output": <object>}}.
- Make no tool calls other than reading this file and that one Write. Then reply with the single word
  "done". Do not summarise or comment on the requests.
"""


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def batch(requests: Path, label: Path, size: int) -> None:
    records = [json.loads(p.read_text()) for p in sorted(requests.glob("*.json"))]
    done = {p.stem for p in (label / "answers").glob("*.json")} if (label / "answers").exists() else set()
    todo = [r for r in records if r["key"] not in done]
    (label / "batches").mkdir(parents=True, exist_ok=True)
    (label / "out").mkdir(exist_ok=True)
    existing = len(list((label / "batches").glob("batch-*.md")))
    systems = {(r["system"], r["schema"]) for r in todo}
    assert len(systems) <= 1, "requests with different prompts cannot share a batch set"
    for n in range(0, len(todo), size):
        part = todo[n : n + size]
        name = f"batch-{existing + n // size + 1:02d}"
        out = (label / "out" / f"{name}.json").resolve()
        text = [INSTRUCTIONS.format(n=len(part), out=out), "===== SYSTEM PROMPT =====", part[0]["system"], "",
                "===== OUTPUT SCHEMA (JSON Schema) =====", part[0]["schema"], ""]  # fmt: skip
        for i, r in enumerate(part, 1):
            text += [f"===== REQUEST {i} of {len(part)} · key {r['key']} =====", r["message"], ""]
        (label / "batches" / f"{name}.md").write_text("\n".join(text))
    print(f"{len(todo)} requests to answer in {-(-len(todo) // size) if todo else 0} batches under {label / 'batches'}")


def _valid(out: Any, schema: dict[str, Any]) -> bool:
    props = schema["properties"]
    if not isinstance(out, dict) or set(out) != set(props):
        return False
    for name, spec in props.items():
        v = out[name]
        if spec["type"] == "string":
            if not isinstance(v, str) or ("enum" in spec and v not in spec["enum"]):
                return False
        elif spec["type"] == "array":
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                return False
    return True


def ingest(requests: Path, label: Path) -> None:
    records = {json.loads(p.read_text())["key"]: json.loads(p.read_text()) for p in requests.glob("*.json")}
    answers = label / "answers"
    answers.mkdir(exist_ok=True)
    manifest, seen, bad = [], set(), 0
    for p in sorted((label / "out").glob("batch-*.json")):
        manifest.append({"file": p.name, "sha256": _sha(p)})
        try:
            rows = json.loads(p.read_text())
        except ValueError:
            print(f"{p.name}: not JSON; every request in it stays unanswered")
            continue
        for row in rows if isinstance(rows, list) else []:
            key = row.get("key") if isinstance(row, dict) else None
            if key not in records or key in seen:
                continue
            seen.add(key)
            out = row.get("output")
            ok = _valid(out, json.loads(records[key]["schema"]))
            bad += not ok
            # An invalid output is stored as-is (not valid JSON for the schema → the product fails it).
            (answers / f"{key}.json").write_text(json.dumps(out, ensure_ascii=False) if ok else "INVALID " + json.dumps(out)[:2000])
    (label / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"{len(seen)} answers ingested ({bad} invalid), {len(records) - len(seen)} requests unanswered")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("batch", "ingest"))
    ap.add_argument("requests")
    ap.add_argument("label")
    ap.add_argument("--size", type=int, default=25)
    args = ap.parse_args()
    if args.action == "batch":
        batch(Path(args.requests), Path(args.label), args.size)
    else:
        ingest(Path(args.requests), Path(args.label))


if __name__ == "__main__":
    main()
