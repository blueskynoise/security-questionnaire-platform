"""Diagnostic (not a compared approach; design.md §4 caps C's tuning): would pairing statements that
answer semantically similar questions discover the gold contradictions that sentence similarity misses?
Reports discovery recall and the candidate-pair count it would cost."""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gold as GL  # noqa: E402
from embed import embed, neighbours  # noqa: E402
from sqp.normalization import engine  # noqa: E402


def run(dataset: str, k: int = 10, floor: float = 0.80) -> dict:
    gc = GL.load(dataset)
    res = engine.run(gc.records, gc.config)
    qtext = {r.id: r.question for r in gc.records}
    label = [gc.gold_of(c) for c in res.claims]
    qs = sorted({qtext[c.record] for c in res.claims})
    qi = {q: n for n, q in enumerate(qs)}
    nb = defaultdict(set)
    for n in range(len(qs)):
        nb[n].add(n)
    for a, b, _ in neighbours(embed(qs), k, floor):
        nb[a].add(b)
        nb[b].add(a)
    node_q = [{qi[qtext[res.claims[i].record]] for i in cl.claims} for cl in res.clusters]
    by_q = defaultdict(set)
    for n, s in enumerate(node_q):
        for q in s:
            by_q[q].add(n)
    pairs = set()
    for n, s in enumerate(node_q):
        near = set().union(*(nb[q] for q in s))
        for q in near:
            for m in by_q[q]:
                if m > n:
                    pairs.add((n, m))
    major = []
    for cl in res.clusters:
        cnt = Counter(label[i] for i in cl.claims if label[i])
        major.append(cnt.most_common(1)[0][0] if cnt else None)
    nom = {frozenset((major[a], major[b])) for a, b in pairs if major[a] and major[b] and major[a] != major[b]}
    present = {x for x in label if x}
    gold = {kk for kk, v in gc.relations.items() if v[0] == GL.CONTRADICTORY and kk <= present}
    return {"dataset": dataset, "questions": len(qs), "nodes": len(res.clusters), "candidate_pairs": len(pairs),
            "gold_contradictions": len(gold), "nominated": len(gold & nom),
            "recall": round(len(gold & nom) / len(gold), 4) if gold else None}


if __name__ == "__main__":
    out = [run(d) for d in sys.argv[1:] or ["dev", "regression"]]
    print(json.dumps(out, indent=1))
    Path("docs/evidence/m3.1/question-context-diagnostic.json").write_text(json.dumps(out, indent=1))
