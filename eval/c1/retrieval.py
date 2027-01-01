"""Offline comparison of ways to rank approved statements for a question (no model, no cost).

  step 1 (backend environment):  uv run python eval/c1/retrieval.py dump <scored.json> <raw.json> <out.json>
  step 2 (numpy + fastembed):    python eval/c1/retrieval.py rank <out.json>

For every T/P case that has a usable gold option, it reports the rank position by which a complete gold
option has been offered, under: the product's current word-overlap ranking, BM25 over the same stems,
local sentence embeddings (BAAI/bge-small-en-v1.5, runs on this machine), and rank fusion of the two.
Only statements eligible for the questionnaire are ranked, as in the product.
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def dump(scored: str, raw: str, out: str) -> None:
    from sqp.generation.pipeline import _BOILERPLATE
    from sqp.normalization.features import token_set

    r = json.loads(Path(raw).read_text())
    eligible = sorted(set(r["runs"]["c1-t1"]["eligible_refs"]))
    cases = []
    for c in json.loads(Path(scored).read_text()):
        options = [o["assertions"] for o in c["gold"] or [] if o["assertions"] and set(o["assertions"]) <= set(eligible)]
        if c["group"] in "TP" and options:
            q = (_BOILERPLATE.sub("", c["question"]).strip() or c["question"])[:1000]  # pipeline.interpret
            cases.append({"id": c["id"], "group": c["group"], "query": q, "tokens": sorted(token_set(q)), "options": options})
    statements = [{"ref": e, "text": r["knowledge"][e]["statement"], "tokens": sorted(token_set(r["knowledge"][e]["statement"]))} for e in eligible]
    Path(out).write_text(json.dumps({"cases": cases, "statements": statements}))
    print(f"{len(cases)} cases, {len(statements)} eligible statements")


def rank(path: str) -> None:
    import numpy as np
    from fastembed import TextEmbedding

    d = json.loads(Path(path).read_text())
    st, cases = d["statements"], d["cases"]
    refs = [s["ref"] for s in st]
    n = len(st)
    df = Counter(t for s in st for t in set(s["tokens"]))
    avg = sum(len(s["tokens"]) for s in st) / n

    def jaccard(c: dict) -> list[float]:
        q = set(c["tokens"])
        return [len(q & set(s["tokens"])) / len(q | set(s["tokens"])) if s["tokens"] else 0.0 for s in st]

    def bm25(c: dict) -> list[float]:
        out = []
        for s in st:
            tf, k1, b = Counter(s["tokens"]), 1.2, 0.75
            out.append(sum(
                math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(s["tokens"]) / avg))
                for t in set(c["tokens"]) if t in tf
            ))  # fmt: skip
        return out

    model = TextEmbedding("BAAI/bge-small-en-v1.5")
    sv = np.array(list(model.embed([s["text"] for s in st])))
    qv = np.array(list(model.embed([QUERY_PREFIX + c["query"] for c in cases])))
    sv /= np.linalg.norm(sv, axis=1, keepdims=True)
    qv /= np.linalg.norm(qv, axis=1, keepdims=True)
    sims = qv @ sv.T

    def order(scores: list[float]) -> list[str]:
        return [refs[i] for i in sorted(range(n), key=lambda i: (-scores[i], refs[i]))]

    def fuse(*orders: list[str]) -> list[str]:
        score: Counter[str] = Counter()
        for o in orders:
            for pos, ref in enumerate(o):
                score[ref] += 1 / (60 + pos)
        return sorted(refs, key=lambda r: (-score[r], r))

    methods: dict[str, list[list[str]]] = {"word overlap (current)": [], "BM25": [], "embeddings": [], "BM25 + embeddings": [], "overlap + embeddings": []}
    for i, c in enumerate(cases):
        j, b, e = order(jaccard(c)), order(bm25(c)), order(list(map(float, sims[i])))
        for name, o in zip(methods, (j, b, e, fuse(b, e), fuse(j, e)), strict=True):
            methods[name].append(o)
    cuts = (4, 8, 12, 16, 24)
    print("Share of questions for which a complete gold option is within the first k statements\n")
    for g in ("T", "P", "TP"):
        idx = [i for i, c in enumerate(cases) if c["group"] in g]
        print(f"{g} (n={len(idx)})".ljust(26) + "".join(f"k={k}".rjust(8) for k in cuts))
        for name, orders in methods.items():
            need = [min(max(orders[i].index(a) + 1 for a in o) for o in cases[i]["options"]) for i in idx]
            print(name.ljust(26) + "".join(f"{sum(x <= k for x in need) / len(idx):8.0%}" for k in cuts))
        print()
    need = {c["id"]: min(max(methods["BM25 + embeddings"][i].index(a) + 1 for a in o) for o in c["options"]) for i, c in enumerate(cases)}
    print("still beyond 12 with BM25 + embeddings:", {k: v for k, v in need.items() if v > 12})


if __name__ == "__main__":
    dump(*sys.argv[2:5]) if sys.argv[1] == "dump" else rank(sys.argv[2])
