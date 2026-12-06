"""M3.1 question-context discovery experiment (docs/evidence/m3.1/question-context-design.md).

Grouping is approach A's exact grouping; each variant only adds relation edges for node pairs its
discovery nominates beyond A's lexical candidates, adjudicated by the fixed engine rules. Scored with
score.py on the same engine result, so denominators equal A's.

    python eval/m31/qctx.py --datasets dev regression holdout2 --out docs/evidence/m3.1/results-question-context.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import approaches as AP  # noqa: E402
import gold as GL  # noqa: E402
from embed import embed, neighbours  # noqa: E402
from score import GOLD_TO_PRED, score  # noqa: E402

PRIMARY = {"k": 10, "floor": 0.80}
SENSITIVITY = {"k": 20, "floor": 0.75}


def _question_pairs(res, qtext: dict[str, str], k: int, floor: float) -> set[tuple[int, int]]:
    qs = sorted({qtext[c.record] for c in res.claims})
    qi = {q: n for n, q in enumerate(qs)}
    near: dict[int, set[int]] = defaultdict(set)
    for n in range(len(qs)):
        near[n].add(n)  # the identical question
    for a, b, _ in neighbours(embed(qs), k, floor):
        near[a].add(b)
        near[b].add(a)
    node_q = [{qi[qtext[res.claims[i].record]] for i in cl.claims} for cl in res.clusters]
    by_q: dict[int, set[int]] = defaultdict(set)
    for n, s in enumerate(node_q):
        for q in s:
            by_q[q].add(n)
    pairs: set[tuple[int, int]] = set()
    for n, s in enumerate(node_q):
        for q in set().union(*(near[x] for x in s)):
            for m in by_q[q]:
                if m != n:
                    pairs.add((min(n, m), max(n, m)))
    return pairs


def _text_pairs(texts: list[str], k: int, floor: float) -> set[tuple[int, int]]:
    return {(a, b) for a, b, _ in neighbours(embed(texts), k, floor)}


def _compatible(fa, fb) -> bool:
    """Scope/temporal context: pairs that cannot be contradictions under the gold rules are dropped."""
    if fa.timing != fb.timing:
        return False
    if fa.scope and fb.scope and not set(fa.scope) & set(fb.scope):
        return False
    if fa.entities and fb.entities and not set(fa.entities) & set(fb.entities):
        return False
    return True


def discover(variant: str, res, qtext: dict[str, str], k: int, floor: float) -> set[tuple[int, int]]:
    rep = [res.claims[c.claims[0]] for c in res.clusters]
    if variant in ("Q", "QX"):
        pairs = _question_pairs(res, qtext, k, floor)
        if variant == "QX":
            cl = res.clusters
            pairs = {(a, b) for a, b in pairs if _compatible(cl[a].features, cl[b].features)}
        return pairs
    if variant == "S":
        return _text_pairs([c.text for c in rep], k, floor)
    if variant == "QA":
        return _text_pairs([f"{qtext[c.record]}\n{c.text}" for c in rep], k, floor)
    raise ValueError(variant)


def run_variant(gc: GL.GoldCorpus, a: AP.Outcome, variant: str, k: int, floor: float) -> tuple[AP.Outcome, dict]:
    t0 = time.perf_counter()
    res = a.base
    qtext = {r.id: r.question for r in gc.records}
    found = discover(variant, res, qtext, k, floor)
    base_nom = a.nominated or set()
    added = sorted(found - base_nom - set(a.edges))
    edges = dict(a.edges)
    new_edges: dict[tuple[int, int], AP.Edge] = {}
    cl = res.clusters
    for i, j in added:
        fa, fb = cl[i].features, cl[j].features
        if fa.key() == fb.key():
            continue  # grouping unchanged; equivalence is not inferred here
        e = AP._rule_edge(fa, fb, i, j)
        e = replace(e, source="question_context")
        new_edges[(i, j)] = e
        edges[(i, j)] = e
    o = replace(
        a,
        approach=f"QC_{variant}",
        edges=edges,
        nominated=base_nom | set(added),
        seconds=a.seconds + time.perf_counter() - t0,
        params={"variant": variant, "k": k, "floor": floor, "grouping": "A_exact"},
    )
    return o, {"found_pairs": len(found), "added_pairs": len(added), "added_edges": len(new_edges),
               "added_edges_by_label": dict(Counter(e.label for e in new_edges.values())),
               "_new_edges": new_edges}


def _node_major(gc: GL.GoldCorpus, o: AP.Outcome) -> list[str | None]:
    label = [gc.gold_of(c) for c in o.base.claims]
    out = []
    for members in o.nodes:
        cnt = Counter(label[i] for i in members if label[i])
        out.append(cnt.most_common(1)[0][0] if cnt else None)
    return out


def examine(gc: GL.GoldCorpus, o: AP.Outcome, extra: dict, n: int = 6) -> dict:
    major = _node_major(gc, o)
    present = {m for m in major if m}
    gold_con = {kk for kk, v in gc.relations.items() if v[0] == GL.CONTRADICTORY and kk <= present}
    nominated_gold = set()
    for a, b in o.nominated or ():
        x, y = major[a], major[b]
        if x and y and x != y and frozenset((x, y)) in gold_con:
            nominated_gold.add(frozenset((x, y)))
    confusion: dict[str, Counter] = defaultdict(Counter)
    fps = []
    for (a, b), e in extra["_new_edges"].items():
        x, y = major[a], major[b]
        g = GOLD_TO_PRED[gc.relation(x, y)] if x and y and x != y else ("same assertion" if x and x == y else "unmapped")
        confusion[g][e.label] += 1
        if e.label in (AP.CON, AP.POT) and g != AP.CON and len(fps) < n:
            fps.append({"gold": g, "a": o.node_text[a], "b": o.node_text[b], "detail": e.detail})
    return {
        "discovery_recall": round(len(nominated_gold) / len(gold_con), 4) if gold_con else None,
        "gold_nominated": len(nominated_gold),
        "added_pair_confusion": {g: dict(c) for g, c in confusion.items()},
        "false_positive_examples": fps,
    }


def missed_examples(gc: GL.GoldCorpus, r: dict, n: int = 6) -> list[dict]:
    out = []
    for x, y in r["contradictions"]["missed"][:n]:
        ax, ay = gc.assertions.get(x), gc.assertions.get(y)
        out.append({"a": x, "b": y, "fact_a": ax.fact if ax else None, "fact_b": ay.fact if ay else None})
    return out


def summarize(r: dict) -> dict:
    c, b = r["contradictions"], r["burden"]
    return {"recall": c["recall"], "found": c["found"], "gold": c["gold_pairs_present"],
            "precision_strict": c["precision_strict"], "predicted_pairs": c["predicted_pairs"],
            "relation_items": b["relation_items"], "review_items": b["review_items"],
            "material_false_merges": r["material_false_merge_groups"], "restricted_leak": r["restricted"]["in_unflagged_proposal"],
            "seconds": r["seconds"]}


def criteria(base: dict, v: dict) -> dict:
    ok_r = (v["recall"] or 0) - (base["recall"] or 0) >= 0.10
    p, bp = v["precision_strict"] or 0, base["precision_strict"] or 0
    ok_p = p >= 0.60 and p >= bp - 0.10
    ok_b = v["relation_items"] <= 1.5 * max(base["relation_items"], 1)
    return {"recall_gain_ge_0.10": ok_r, "precision_ok": ok_p, "relation_items_le_1.5x": ok_b, "all": ok_r and ok_p and ok_b}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="+", default=["dev", "regression"])
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    out: dict = {"design": "docs/evidence/m3.1/question-context-design.md", "primary": PRIMARY,
                 "sensitivity": SENSITIVITY, "adjudication": "engine rules (no model; D blocked)", "datasets": {}}
    for ds in a.datasets:
        gc = GL.load(ds)
        base = AP.approach_a(gc)
        rb = score(gc, base)
        rows = {"A": {"summary": summarize(rb), "discovery_recall": examine(gc, base, {"_new_edges": {}})["discovery_recall"],
                      "comparisons": len(base.nominated or ())}}
        for v in ("Q", "S", "QA", "QX"):
            o, extra = run_variant(gc, base, v, **PRIMARY)
            r = score(gc, o)
            s = summarize(r)
            rows[v] = {"summary": s, **{k: x for k, x in extra.items() if not k.startswith("_")},
                       "comparisons": len(o.nominated or ()), **examine(gc, o, extra),
                       "missed_examples": missed_examples(gc, r), "criteria": criteria(rows["A"]["summary"], s)}
        best = max(("Q", "S", "QA", "QX"), key=lambda v: (rows[v]["summary"]["recall"] or 0, -rows[v]["summary"]["relation_items"]))
        o, extra = run_variant(gc, base, best, **SENSITIVITY)
        r = score(gc, o)
        rows[f"{best}_sensitivity"] = {"summary": summarize(r), "added_pairs": extra["added_pairs"],
                                       "comparisons": len(o.nominated or ()), **examine(gc, o, extra),
                                       "criteria": criteria(rows["A"]["summary"], summarize(r)),
                                       "note": "sensitivity only; not used for selection"}
        out["datasets"][ds] = {"independent": ds != "holdout2", "rows": rows}
        for name, row in rows.items():
            s = row["summary"]
            print(f"{ds:10} {name:15} cmp={row['comparisons']:7} discR={row.get('discovery_recall')} "
                  f"conR={s['recall']} ({s['found']}/{s['gold']}) Ps={s['precision_strict']} pred={s['predicted_pairs']} "
                  f"rel={s['relation_items']} items={s['review_items']} t={s['seconds']}s "
                  f"crit={row.get('criteria', {}).get('all')}", flush=True)
    sel = [v for v in ("Q", "S", "QA", "QX")
           if all(out["datasets"][d]["rows"][v]["criteria"]["all"] for d in ("dev", "regression") if d in out["datasets"])]
    out["variants_meeting_all_criteria_on_dev_and_regression"] = sel
    print("meets all criteria on dev+regression:", sel or "none")
    if a.out:
        a.out.write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
