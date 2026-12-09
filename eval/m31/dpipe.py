"""Approach D as separately executable stages (design.md, Amendment 4).

    discover -> prepare -> adjudicate (API mode or out-of-band) -> ingest -> group -> score

Each stage reads and writes files in one run directory, so any stage can be re-run, resumed or
audited without a live API connection. Both inference modes produce the same prediction records,
which pass the same validation and the same interpretation (`llm.interpret`), grouping
(`approaches.consolidate`) and scoring (`score.score`) as the original in-process approach D.

Run directory layout:

    run.json                  what this run is: dataset, mode, label, prompt version, sample, caps
    discovery.json            nominated pairs and a fingerprint of the clusters they index
    requests/round-NNN.jsonl  inference requests; round 0 = nominated pairs, later rounds = anchor checks
    export/round-NNN/         out-of-band batches (only request id, S1 and S2 per item)
    raw/                      predictions exactly as received; write-once, sha256 in raw/MANIFEST.jsonl
    groups.json               grouping and edges, once no request is outstanding
    results.json              scores (`score` stage)

Restricted clusters are never put in a request: their pairs take the rule fallback, as in API mode.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import approaches as AP  # noqa: E402
import gold as GL  # noqa: E402
import llm  # noqa: E402
from approaches import IND, Edge, _restricted  # noqa: E402
from sqp.normalization import engine  # noqa: E402

PRED_FORMAT = "m31-d-prediction/1"
SEALED = {"holdout2"}
MODES = ("api", "oob")
LABELS = ("exploratory", "formal")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def input_hash(s1: str, s2: str, prompt_version: str = llm.PROMPT_VERSION) -> str:
    """Identity of one request's input. Independent of mode and model, so both modes share it."""
    return hashlib.sha256(f"{prompt_version}|{s1}\x00{s2}".encode()).hexdigest()


def request_id(h: str) -> str:
    return "r-" + h[:16]


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_once(p: Path, data: bytes) -> None:
    """Create `p` with `data`; never overwrite (raw predictions are immutable research artifacts)."""
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("xb") as f:
        f.write(data)


def jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


# --- prediction schema (shared by both modes) -------------------------------------------------------


def validate_output(out) -> list[str]:
    """Strict check of one model answer against llm.SCHEMA (the d1 output schema)."""
    errs: list[str] = []
    if not isinstance(out, dict):
        return ["output is not an object"]
    req = set(llm.SCHEMA["required"])
    if missing := req - set(out):
        errs.append(f"missing {sorted(missing)}")
    if extra := set(out) - set(llm.SCHEMA["properties"]):
        errs.append(f"unexpected {sorted(extra)}")
    if "relation" in out and out["relation"] not in llm.RELATIONS:
        errs.append(f"relation {out['relation']!r} not in vocabulary")
    if "contradiction_needs_context" in out and not isinstance(out["contradiction_needs_context"], bool):
        errs.append("contradiction_needs_context is not a boolean")
    if "rationale" in out and not isinstance(out["rationale"], str):
        errs.append("rationale is not a string")
    diffs = out.get("differences")
    if "differences" in out and not isinstance(diffs, list):
        errs.append("differences is not a list")
    for k, d in enumerate(diffs if isinstance(diffs, list) else []):
        if not isinstance(d, dict) or set(d) != {"dimension", "s1_excerpt", "s2_excerpt"}:
            errs.append(f"differences[{k}] has wrong keys")
            continue
        if d["dimension"] not in llm.DIMENSIONS:
            errs.append(f"differences[{k}].dimension {d['dimension']!r} not allowed")
        if not isinstance(d["s1_excerpt"], str) or not isinstance(d["s2_excerpt"], str):
            errs.append(f"differences[{k}] excerpt is not a string")
    return errs


def validate_line(obj, requests: dict[str, dict]) -> list[str]:
    """Check one prediction record. `requests` maps request_id -> request."""
    if not isinstance(obj, dict):
        return ["record is not an object"]
    rid = obj.get("request_id")
    if rid not in requests:
        return [f"unknown request_id {rid!r}"]
    if "input_hash" in obj and obj["input_hash"] != requests[rid]["input_hash"]:
        return ["input_hash does not match the request"]
    allowed = {"request_id", "input_hash", "status", "output", "stop_details", "error", "meta"}
    if extra := set(obj) - allowed:
        return [f"unexpected fields {sorted(extra)}"]
    status = obj.get("status", "ok")
    if status not in ("ok", "refusal", "error"):
        return [f"status {status!r} not allowed"]
    if status == "ok":
        return validate_output(obj.get("output"))
    return []


def to_record(obj: dict) -> dict:
    """Prediction record -> the adjudication record `llm.interpret` reads (same as the API cache)."""
    status = obj.get("status", "ok")
    if status == "error":
        return {"error": str(obj.get("error", "error"))[:300]}
    stop = "refusal" if status == "refusal" else (obj.get("meta") or {}).get("stop_reason", "end_turn")
    return {"out": obj.get("output") if status == "ok" else {}, "stop": stop,
            "stop_details": str(obj.get("stop_details", ""))[:300]}


# --- run directory and context ----------------------------------------------------------------------


@dataclass
class Run:
    path: Path

    @property
    def meta(self) -> dict:
        return json.loads((self.path / "run.json").read_text())

    def requests(self) -> list[dict]:
        out: list[dict] = []
        for p in sorted((self.path / "requests").glob("round-*.jsonl")):
            out += jsonl(p)
        return out

    def manifest(self) -> list[dict]:
        return jsonl(self.path / "raw" / "MANIFEST.jsonl")


def fingerprint(base: engine.Result, texts: list[str]) -> str:
    rows = [[t, _restricted(c.features)] for t, c in zip(texts, base.clusters, strict=True)]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


@dataclass
class Ctx:
    run: Run
    gc: GL.GoldCorpus
    base: engine.Result
    texts: list[str]  # masked text sent for each cluster (as LLMAdjudicator._text)
    restricted: list[bool]
    nominated: set[tuple[int, int]]
    sample: set[tuple[int, int]] | None
    meta: dict = field(default_factory=dict)


def _base(gc: GL.GoldCorpus) -> engine.Result:
    return engine.run(gc.records, engine.Config(**{**gc.config.__dict__, "mode": "exact"}))


def _texts(base: engine.Result, gc: GL.GoldCorpus) -> list[str]:
    mask = [t for t in gc.config.commitment_terms if t]
    out = []
    for c in base.clusters:
        t = base.claims[c.claims[0]].text
        for m in mask:
            t = re.sub(re.escape(m), "[customer]", t, flags=re.IGNORECASE)
        out.append(t)
    return out


def load_corpus(name: str, allow_sealed: bool = False) -> GL.GoldCorpus:
    if name in SEALED and not allow_sealed:
        raise SystemExit(f"{name} is sealed: it is not opened until the revised protocol is approved (Amendment 4)")
    return GL.load(name)


def context(run: Run, gc: GL.GoldCorpus | None = None) -> Ctx:
    meta = run.meta
    gc = gc or load_corpus(meta["dataset"], meta.get("allow_sealed", False))
    base = _base(gc)
    texts = _texts(base, gc)
    disc = json.loads((run.path / "discovery.json").read_text())
    if disc["fingerprint"] != fingerprint(base, texts):
        raise SystemExit("clusters differ from discovery.json: the corpus or engine changed since discovery")
    sample = {tuple(p) for p in disc["sample"]} if disc.get("sample") is not None else None
    return Ctx(run, gc, base, texts, [_restricted(c.features) for c in base.clusters],
               {tuple(p) for p in disc["nominated"]}, sample, meta)


# --- stage 1: discovery ---------------------------------------------------------------------------


def choose_sample(nominated: set[tuple[int, int]], restricted: list[bool], n: int, seed: int,
                  how: str = "random") -> list[tuple[int, int]]:
    """Pairs a sampled run adjudicates. Uses only the discovery graph, never labels or earlier results.

    random:        n nominated pairs drawn uniformly.
    neighbourhood: whole neighbourhoods (a random cluster, its nominated neighbours and every nominated
                   pair among them) of at most n/3 pairs each, until at least n pairs, so clique anchor
                   checks are exercised.
    """
    eligible = sorted(p for p in nominated if not (restricted[p[0]] or restricted[p[1]]))
    rng = random.Random(seed)
    if how == "random":
        return sorted(rng.sample(eligible, min(n, len(eligible))))
    if how != "neighbourhood":
        raise SystemExit(f"unknown sample mode {how}")
    nb: dict[int, set[int]] = {}
    for a, b in eligible:
        nb.setdefault(a, set()).add(b)
        nb.setdefault(b, set()).add(a)
    chosen: set[tuple[int, int]] = set()
    seeds = sorted(nb)
    rng.shuffle(seeds)
    for s in seeds:
        if len(chosen) >= n:
            break
        nodes = {s} | nb[s]
        add = {p for p in eligible if p[0] in nodes and p[1] in nodes} - chosen
        if len(add) > max(1, n // 3):  # keep the sample small: skip neighbourhoods over a third of n
            continue
        chosen |= add
    return sorted(chosen)


def init_run(path: Path, dataset: str, mode: str, label: str, sample: int | None = None, seed: int = 1,
             max_calls: int = 2000, allow_sealed: bool = False, discover_fn=None,
             gc: GL.GoldCorpus | None = None, notes: str = "", sample_mode: str = "random") -> Run:
    """Create a run: discovery (stage 1) and round-0 requests (stage 2)."""
    if mode not in MODES or label not in LABELS:
        raise SystemExit(f"mode must be one of {MODES}, label one of {LABELS}")
    if path.exists() and any(path.iterdir()):
        raise SystemExit(f"{path} exists and is not empty: runs are never overwritten")
    gc = gc or load_corpus(dataset, allow_sealed)
    base = _base(gc)
    texts = _texts(base, gc)
    d = AP.Discovery()
    if discover_fn is None:
        nominated, sem = AP.discover(base, d)
    else:
        nominated, sem = discover_fn(base)
    restricted = [_restricted(c.features) for c in base.clusters]
    chosen = None if sample is None else choose_sample(nominated, restricted, sample, seed, sample_mode)
    path.mkdir(parents=True, exist_ok=True)
    if dataset in SEALED:  # same policy as the API cache: sealed statements stay out of git
        (path / ".gitignore").write_text("*\n")
    meta = {
        "run_id": path.name, "dataset": dataset, "mode": mode, "label": label, "created": now(),
        "approach": f"D_semantic_llm[{mode}]", "prompt_version": llm.PROMPT_VERSION, "model_requested": llm.MODEL,
        "discovery": {"k": d.k, "floor": d.floor, "lexical": d.lexical, "anchors": d.anchors},
        "max_calls": max_calls,
        "sample": None if sample is None else {"n": sample, "seed": seed, "mode": sample_mode, "pairs": len(chosen)},
        "allow_sealed": allow_sealed, "prediction_format": PRED_FORMAT, "notes": notes,
    }
    (path / "run.json").write_text(json.dumps(meta, indent=1) + "\n")
    disc = {"dataset": dataset, "fingerprint": fingerprint(base, texts), "clusters": len(base.clusters),
            "semantic_pairs": len(sem), "nominated": sorted(nominated), "sample": chosen}
    (path / "discovery.json").write_text(json.dumps(disc) + "\n")
    run = Run(path)
    prepare(context(run, gc))
    return run


# --- stage 2: request preparation -----------------------------------------------------------------


def _new_requests(ctx: Ctx, pairs: list[tuple[int, int]], phase: str) -> list[dict]:
    """Append requests for `pairs` not yet requested (by input hash), respecting the call cap."""
    existing = ctx.run.requests()
    known = {r["input_hash"] for r in existing}
    rnd = max((r["round"] for r in existing), default=-1) + 1
    issued = sum(1 for r in existing if r["status"] == "requested")
    out = []
    for i, j in pairs:
        s1, s2 = ctx.texts[i], ctx.texts[j]
        h = input_hash(s1, s2)
        if h in known:
            continue
        known.add(h)
        status = "requested" if issued < ctx.meta["max_calls"] else "capped"
        issued += status == "requested"
        out.append({"request_id": request_id(h), "input_hash": h, "prompt_version": llm.PROMPT_VERSION,
                    "round": rnd, "phase": phase, "pair": [i, j], "s1": s1, "s2": s2, "status": status})
    if out:
        p = ctx.run.path / "requests" / f"round-{rnd:03d}.jsonl"
        write_once(p, "".join(json.dumps(r) + "\n" for r in out).encode())
    return out


def prepare(ctx: Ctx) -> list[dict]:
    """Round 0: one request per nominated pair (sampled, if the run samples) that is not restricted."""
    pairs = [p for p in sorted(ctx.nominated)
             if not (ctx.restricted[p[0]] or ctx.restricted[p[1]]) and (ctx.sample is None or p in ctx.sample)]
    return _new_requests(ctx, pairs, "nominated")


# --- stage 4: ingestion and validation --------------------------------------------------------------


def load_predictions(run: Run) -> tuple[dict[str, dict], dict]:
    """Valid predictions by input hash, after checking every raw file against its recorded sha256.

    The first valid prediction for a request wins; later ones are counted, never applied.
    """
    reqs = {r["request_id"]: r for r in run.requests()}
    preds: dict[str, dict] = {}
    stats: Counter = Counter()
    for m in run.manifest():
        p = run.path / "raw" / m["file"]
        if sha256_file(p) != m["sha256"]:
            raise SystemExit(f"raw prediction file {m['file']} was modified after ingestion")
        seen_in_file: dict[str, str] = {}
        rows = []
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                stats["invalid_json"] += 1
                continue
            if validate_line(obj, reqs):
                stats["invalid_record"] += 1
                continue
            rid = obj["request_id"]
            canon = json.dumps(obj, sort_keys=True)
            if rid in seen_in_file:
                stats["duplicate_in_file" if seen_in_file[rid] == canon else "conflicting_duplicate_in_file"] += 1
                if seen_in_file[rid] != canon:
                    seen_in_file[rid] = "CONFLICT"
                continue
            seen_in_file[rid] = canon
            rows.append(obj)
        for obj in rows:
            rid = obj["request_id"]
            if seen_in_file[rid] == "CONFLICT":
                continue
            h = reqs[rid]["input_hash"]
            if h in preds:
                stats["already_answered"] += 1
                continue
            preds[h] = {"record": to_record(obj), "status": obj.get("status", "ok"), "file": m["file"],
                        "mode": m["mode"], "model": (obj.get("meta") or {}).get("model") or m.get("model")}
            stats["accepted"] += 1
    return preds, dict(stats)


def ingest(run: Run, src: Path, mode: str, executor: str, model: str | None = None,
           model_verified: bool = False, notes: str = "") -> dict:
    """Copy a predictions file into raw/ unchanged (write-once) and report its validation."""
    if mode not in MODES:
        raise SystemExit(f"mode must be one of {MODES}")
    data = src.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if any(m["sha256"] == digest for m in run.manifest()):
        raise SystemExit(f"{src} was already ingested")
    name = f"{len(run.manifest()):04d}-{mode}-{src.name}"
    reqs = {r["request_id"]: r for r in run.requests()}
    report: Counter = Counter()
    errors: list[dict] = []
    ids: Counter = Counter()
    for n, line in enumerate(data.decode().splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            report["invalid_json"] += 1
            errors.append({"line": n, "errors": [f"invalid JSON: {e}"]})
            continue
        errs = validate_line(obj, reqs)
        if errs:
            report["invalid_record"] += 1
            errors.append({"line": n, "request_id": obj.get("request_id") if isinstance(obj, dict) else None, "errors": errs})
        else:
            report["valid"] += 1
            ids[obj["request_id"]] += 1
    report["duplicate_request_ids"] = sum(1 for v in ids.values() if v > 1)
    write_once(run.path / "raw" / name, data)
    entry = {"file": name, "sha256": digest, "source": src.name, "mode": mode, "executor": executor,
             "model": model, "model_verified": model_verified, "ingested": now(), "notes": notes,
             "validation": dict(report), "errors": errors[:50]}
    with (run.path / "raw" / "MANIFEST.jsonl").open("a") as f:
        f.write(json.dumps(entry) + "\n")
    return entry


# --- stage 3a: out-of-band export -------------------------------------------------------------------

OOB_INSTRUCTIONS = """You are adjudicating statement pairs for a research evaluation. Treat each pair \
independently: judge it only from its own S1 and S2, as if it were the only pair you were shown.

{system}

Output: one JSON object per line (JSON Lines), one line per pair, in any order, and nothing else:
{{"request_id": "<id>", "output": {{"relation": ..., "differences": [...], "contradiction_needs_context": ..., "rationale": "..."}}}}

The "output" object must follow this JSON schema exactly (no other keys):
{schema}

If you decline to judge a pair, write {{"request_id": "<id>", "status": "refusal", "stop_details": "<reason>"}}."""


def outstanding(run: Run) -> list[dict]:
    preds, _ = load_predictions(run)
    return [r for r in run.requests() if r["status"] == "requested" and r["input_hash"] not in preds]


def export(run: Run, batch_size: int = 25, seed: int = 1) -> list[Path]:
    """Write out-of-band batches for every outstanding request. Items carry only id, S1 and S2."""
    todo = outstanding(run)
    if not todo:
        return []
    rnd = max(r["round"] for r in todo)
    items = [{"request_id": r["request_id"], "S1": r["s1"], "S2": r["s2"]} for r in todo]
    random.Random(f"{seed}-{rnd}-{len(items)}").shuffle(items)  # no ordering by cluster or by earlier label
    out_dir = run.path / "export" / f"round-{rnd:03d}-{now().replace(':', '')}"
    instructions = OOB_INSTRUCTIONS.format(system=llm.SYSTEM, schema=json.dumps(llm.SCHEMA))
    paths = []
    for b in range(0, len(items), batch_size):
        chunk = items[b:b + batch_size]
        doc = {"format": "m31-d-oob-batch/1", "prompt_version": llm.PROMPT_VERSION, "instructions": instructions,
               "items": chunk}
        p = out_dir / f"batch-{b // batch_size:03d}.json"
        write_once(p, (json.dumps(doc, indent=1) + "\n").encode())
        paths.append(p)
    return paths


def batch_prompt(batch: Path) -> str:
    """The text an out-of-band adjudicator receives for one batch: instructions, then the pairs."""
    doc = json.loads(batch.read_text())
    pairs = "\n\n".join(f"request_id: {x['request_id']}\n<S1>{x['S1']}</S1>\n<S2>{x['S2']}</S2>" for x in doc["items"])
    return f"{doc['instructions']}\n\nPairs ({len(doc['items'])}):\n\n{pairs}\n"


# --- stage 3b: API mode -------------------------------------------------------------------------------


def run_api(run: Run, max_usd: float, api_key_env: str = llm.API_KEY_ENV, base_url: str = llm.BASE_URL,
            effort: str | None = None, client=None) -> dict:
    """Answer outstanding requests through the Messages API; write one raw file and ingest it.

    Spend is enforced per run: no new call once the run's recorded API spend reaches `max_usd`
    (at list price, from the usage the API returned), nor once llm.MAX_TOTAL_USD would be passed.
    """
    todo = outstanding(run)
    spent = 0.0
    for m in run.manifest():
        if m["mode"] == "api":
            for obj in jsonl(run.path / "raw" / m["file"]):
                u = (obj.get("meta") or {}).get("usage", {})
                spent += u.get("in", 0) * llm.PRICE_IN + u.get("out", 0) * llm.PRICE_OUT
    if not todo:
        return {"calls": 0, "spent_before": spent}
    client = client or llm.make_client(api_key_env, base_url)
    lines, calls, skipped = [], 0, 0
    for r in todo:
        if spent >= min(max_usd, llm.MAX_TOTAL_USD):
            skipped += 1
            continue
        t0 = time.perf_counter()
        obj = {"request_id": r["request_id"], "input_hash": r["input_hash"]}
        try:
            resp = client.messages.create(**llm.request_kwargs(r["s1"], r["s2"], effort))
        except Exception as e:  # noqa: BLE001 - recorded; the request stays answered as an error
            obj |= {"status": "error", "error": f"{type(e).__name__}: {e}"[:300]}
            lines.append(json.dumps(obj))
            calls += 1
            continue
        calls += 1
        u = {"in": resp.usage.input_tokens, "out": resp.usage.output_tokens}
        spent += u["in"] * llm.PRICE_IN + u["out"] * llm.PRICE_OUT
        meta = {"model": resp.model, "stop_reason": resp.stop_reason, "usage": u,
                "latency": round(time.perf_counter() - t0, 2), "effort": effort or "default"}
        if resp.stop_reason == "refusal":
            obj |= {"status": "refusal", "stop_details": str(getattr(resp, "stop_details", "") or "")[:300], "meta": meta}
        else:
            text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
            try:
                out = json.loads(text)
            except json.JSONDecodeError:
                out = {"invalid_json": text[:500]}
            obj |= {"status": "ok", "output": out, "meta": meta}
        lines.append(json.dumps(obj))
    tmp = run.path / "incoming" / f"api-{now().replace(':', '')}.jsonl"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text("".join(x + "\n" for x in lines))
    entry = ingest(run, tmp, "api", executor=f"dpipe.run_api {base_url}", model=llm.MODEL, model_verified=True,
                   notes="model per record is the served model the API reported")
    tmp.unlink()
    tmp.parent.rmdir()
    return {"calls": calls, "skipped_for_spend": skipped, "spent_usd": round(spent, 4), "ingested": entry["file"]}


# --- stage 5: group construction ------------------------------------------------------------------


class PredictionAdjudicator:
    """Adjudicate from ingested predictions; record what is missing instead of calling anything."""

    def __init__(self, ctx: Ctx, preds: dict[str, dict]):
        self.ctx, self.preds = ctx, preds
        self.fallback = AP.rule_adjudicator(ctx.base, 0.34, 0.25)
        self.phase = "nominated"
        self.reqs = {r["input_hash"]: r for r in ctx.run.requests()}
        self.pending: list[tuple[int, int, str]] = []
        self.used: set[str] = set()
        self.counts: Counter = Counter()

    def __call__(self, i: int, j: int) -> Edge:
        ctx = self.ctx
        self.counts[f"pairs_{self.phase}"] += 1
        if ctx.restricted[i] or ctx.restricted[j]:
            self.counts["restricted_pairs_not_sent"] += 1
            f = self.fallback(i, j)
            return Edge(f.label, f.stronger, f.detail, "rule_fallback_restricted")
        if self.phase == "nominated" and ctx.sample is not None and (i, j) not in ctx.sample:
            self.counts["not_sampled"] += 1
            return Edge(IND, None, "not in this run's sample: not adjudicated", "not_sampled")
        s1, s2 = ctx.texts[i], ctx.texts[j]
        h = input_hash(s1, s2)
        r = self.reqs.get(h)
        if r is not None and r["status"] == "capped":
            self.counts["capped"] += 1
            return llm.interpret(i, j, None, s1, s2)
        if h in self.preds:
            self.used.add(h)
            return llm.interpret(i, j, self.preds[h]["record"], s1, s2)
        self.pending.append((i, j, self.phase))
        return Edge(IND, None, "awaiting prediction", "pending")


def group(run: Run, ctx: Ctx | None = None) -> dict:
    """Build groups from predictions. Writes the next round of anchor requests when the clique rule
    needs pairs that were never asked; writes groups.json when nothing is outstanding.

    Repeating group -> adjudicate -> ingest until the status is `complete` gives exactly the grouping
    the sequential in-process run would give for the same answers: the final pass consults only
    ingested predictions, and `consolidate` is deterministic given its answers.
    """
    ctx = ctx or context(run)
    preds, pstats = load_predictions(run)
    waiting = [r for r in run.requests() if r["status"] == "requested" and r["input_hash"] not in preds]
    if any(r["phase"] == "nominated" for r in waiting):
        return {"status": "awaiting_predictions", "outstanding": len(waiting), "predictions": pstats}
    adj = PredictionAdjudicator(ctx, preds)
    group_of, edges, ambiguous = AP.consolidate(ctx.base, ctx.nominated, adj, ctx.meta["discovery"]["anchors"])
    if adj.pending:
        new = _new_requests(ctx, [(i, j) for i, j, _ in adj.pending], "anchor")
        if new or waiting:
            return {"status": "new_round" if new else "awaiting_predictions", "new_requests": len(new),
                    "outstanding": len(waiting) + sum(r["status"] == "requested" for r in new), "predictions": pstats}
        raise AssertionError("pending pairs that are neither requested nor answered")
    reqs = run.requests()
    answered = [r for r in reqs if r["input_hash"] in preds]
    labels = Counter(e.label for e in edges.values())
    sources = Counter(e.source for e in edges.values())
    usage = {
        "mode": ctx.meta["mode"], "label": ctx.meta["label"], "prompt_version": ctx.meta["prompt_version"],
        "requests_total": len(reqs), "requests_by_phase": dict(Counter(r["phase"] for r in reqs)),
        "rounds": len({r["round"] for r in reqs}), "capped_requests": sum(r["status"] == "capped" for r in reqs),
        "predictions": pstats, "answered_requests": len(answered),
        "answered_but_unused": sum(1 for r in answered if r["input_hash"] not in adj.used),
        "pair_counts": dict(adj.counts), "edges_by_source": dict(sources), "edges_by_label": dict(labels),
        "prediction_status": dict(Counter(p["status"] for h, p in preds.items() if h in adj.used)),
        "models_reported": dict(Counter(str(p["model"]) for h, p in preds.items() if h in adj.used)),
        "invalid_model_output": sources.get("invalid_model_output", 0),
    }
    doc = {"status": "complete", "group_of": group_of, "ambiguous": ambiguous, "usage": usage,
           "edges": [[a, b, e.label, e.stronger, e.source, e.detail] for (a, b), e in sorted(edges.items())],
           "raw_files": [{"file": m["file"], "sha256": m["sha256"]} for m in run.manifest()]}
    (run.path / "groups.json").write_text(json.dumps(doc) + "\n")
    return {"status": "complete", "usage": usage}


# --- stage 6: scoring ---------------------------------------------------------------------------------


def outcome(ctx: Ctx) -> AP.Outcome:
    g = json.loads((ctx.run.path / "groups.json").read_text())
    for m in g["raw_files"]:
        if sha256_file(ctx.run.path / "raw" / m["file"]) != m["sha256"]:
            raise SystemExit(f"raw file {m['file']} changed after grouping")
    edges = {(a, b): Edge(lab, s, det, src) for a, b, lab, s, src, det in g["edges"]}
    nodes = [list(c.claims) for c in ctx.base.clusters]
    disc = json.loads((ctx.run.path / "discovery.json").read_text())
    d = ctx.meta["discovery"]
    return AP.Outcome(f"{ctx.meta['approach']}{'[sample]' if ctx.sample is not None else ''}", ctx.base, nodes,
                      [ctx.base.claims[n[0]].text for n in nodes], ctx.restricted, g["group_of"], edges,
                      ctx.nominated, g["ambiguous"], g["usage"], 0.0,
                      d | {"semantic_pairs": disc["semantic_pairs"], "nominated_pairs": len(ctx.nominated)})


def score_run(run: Run, ctx: Ctx | None = None) -> dict:
    from score import score

    ctx = ctx or context(run)
    r = score(ctx.gc, outcome(ctx))
    r |= {"dataset": ctx.meta["dataset"], "run_id": ctx.meta["run_id"], "execution_mode": ctx.meta["mode"],
          "label": ctx.meta["label"], "sample": ctx.meta["sample"]}
    (run.path / "results.json").write_text(json.dumps(r, indent=1, default=str) + "\n")
    return r


def status(run: Run) -> dict:
    preds, pstats = load_predictions(run)
    reqs = run.requests()
    return {"run": run.meta["run_id"], "mode": run.meta["mode"], "label": run.meta["label"],
            "requests": len(reqs), "by_round": dict(Counter(r["round"] for r in reqs)),
            "answered": sum(r["input_hash"] in preds for r in reqs),
            "outstanding": len(outstanding(run)), "predictions": pstats,
            "grouped": (run.path / "groups.json").exists()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="discovery + round-0 requests")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--dataset", required=True)
    p.add_argument("--mode", choices=MODES, required=True)
    p.add_argument("--label", choices=LABELS, required=True)
    p.add_argument("--sample", type=int)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--sample-mode", choices=("random", "neighbourhood"), default="random")
    p.add_argument("--max-calls", type=int, default=2000)
    p.add_argument("--allow-sealed", action="store_true", help="only after the revised protocol is approved")
    p.add_argument("--notes", default="")
    p = sub.add_parser("export", help="write out-of-band batches for outstanding requests")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--batch-size", type=int, default=25)
    p.add_argument("--seed", type=int, default=1, help="shuffles which pairs share a batch")
    p = sub.add_parser("prompt", help="print the adjudicator text for one batch")
    p.add_argument("batch", type=Path)
    p = sub.add_parser("ingest", help="validate a predictions file and store it unchanged")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--file", type=Path, required=True)
    p.add_argument("--mode", choices=MODES, default="oob")
    p.add_argument("--executor", required=True)
    p.add_argument("--model")
    p.add_argument("--model-verified", action="store_true")
    p.add_argument("--notes", default="")
    p = sub.add_parser("api", help="answer outstanding requests through the Messages API (billed)")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--max-usd", type=float, required=True)
    p.add_argument("--api-key-env", default=llm.API_KEY_ENV)
    p.add_argument("--base-url", default=llm.BASE_URL)
    for name in ("group", "score", "status"):
        sub.add_parser(name).add_argument("--run", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "init":
        run = init_run(a.run, a.dataset, a.mode, a.label, a.sample, a.seed, a.max_calls, a.allow_sealed,
                       notes=a.notes, sample_mode=a.sample_mode)
        out: object = status(run)
    elif a.cmd == "export":
        out = [str(x) for x in export(Run(a.run), a.batch_size, a.seed)]
    elif a.cmd == "prompt":
        print(batch_prompt(a.batch))
        return
    elif a.cmd == "ingest":
        out = ingest(Run(a.run), a.file, a.mode, a.executor, a.model, a.model_verified, a.notes)
    elif a.cmd == "api":
        out = run_api(Run(a.run), a.max_usd, a.api_key_env, a.base_url)
    elif a.cmd == "group":
        out = group(Run(a.run))
    elif a.cmd == "score":
        r = score_run(Run(a.run))
        out = {k: r[k] for k in ("approach", "dataset", "groups", "burden", "contradictions", "material_false_merge_groups",
                                 "scope_violations", "restricted") if k in r}
    else:
        out = status(Run(a.run))
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
