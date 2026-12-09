"""Agreement between the predictions of two approach D runs on the requests they share.

    python eval/m31/dcompare.py eval/m31/runs/<a> eval/m31/runs/<b> [--out FILE]

Used for test-retest (same mode, different batching or session) and, when API-mode predictions
exist, for comparing out-of-band with API inference. Requests are matched by input hash, so the
comparison does not depend on how either run was batched. Reads only ingested predictions.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dpipe as D  # noqa: E402
import llm  # noqa: E402
from approaches import EQ  # noqa: E402


def compare(a: D.Run, b: D.Run) -> dict:
    pa, _ = D.load_predictions(a)
    pb, _ = D.load_predictions(b)
    reqs = {r["input_hash"]: r for r in a.requests()} | {r["input_hash"]: r for r in b.requests()}
    shared = sorted(set(pa) & set(pb))
    rel, lab, eq = Counter(), Counter(), Counter()
    confusion: Counter = Counter()
    disagreements = []
    for h in shared:
        r = reqs[h]
        i, j = r["pair"]
        ea = llm.interpret(i, j, pa[h]["record"], r["s1"], r["s2"])
        eb = llm.interpret(i, j, pb[h]["record"], r["s1"], r["s2"])
        ra = (pa[h]["record"].get("out") or {}).get("relation")
        rb = (pb[h]["record"].get("out") or {}).get("relation")
        rel[ra == rb] += 1
        lab[(ea.label, ea.stronger) == (eb.label, eb.stronger)] += 1
        eq[(ea.label == EQ) == (eb.label == EQ)] += 1
        confusion[f"{ea.label} | {eb.label}"] += 1
        if (ea.label, ea.stronger) != (eb.label, eb.stronger):
            disagreements.append({"request_id": r["request_id"], "S1": r["s1"], "S2": r["s2"],
                                  "a": [ra, ea.label, ea.source], "b": [rb, eb.label, eb.source]})
    n = len(shared)

    def rate(c: Counter) -> float | None:
        return round(c[True] / n, 4) if n else None

    return {"a": a.meta["run_id"], "b": b.meta["run_id"], "modes": [a.meta["mode"], b.meta["mode"]],
            "shared_requests": n, "relation_agreement": rate(rel), "edge_label_agreement": rate(lab),
            "equivalent_decision_agreement": rate(eq), "confusion_a_vs_b": dict(confusion.most_common()),
            "disagreements": disagreements}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("a", type=Path)
    ap.add_argument("b", type=Path)
    ap.add_argument("--out", type=Path)
    x = ap.parse_args()
    r = compare(D.Run(x.a), D.Run(x.b))
    if x.out:
        x.out.write_text(json.dumps(r, indent=1) + "\n")
    print(json.dumps({k: v for k, v in r.items() if k != "disagreements"}, indent=1))
    for d in r["disagreements"]:
        print(f"- {d['request_id']}: {d['a'][1]} vs {d['b'][1]}  | {d['S1']}  ||  {d['S2']}")


if __name__ == "__main__":
    main()
