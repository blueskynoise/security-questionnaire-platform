"""Comparison of A, B, C and a completed approach D run on one dataset (dev or regression only).

    python eval/m31/danalysis.py eval/m31/runs/<run> [--out FILE] [--examples N]

Reads D's persisted groups and edges (`groups.json`, verified against the raw prediction hashes)
and recomputes A, B and C in process (they are deterministic). Reports what the frozen metrics in
`results.json` do not break down:

- adjudication confusion for nominated pairs (gold relation of the two clusters' majority assertions
  vs the label C's rules and D's model gave), restricted pairs excluded;
- distinct-wording pairs merged by each approach, and which of them only D merged; cross-assertion
  wording pairs merged by each approach (incorrect equivalences);
- the clique anchor effect: what transitive closure of D's Equivalent edges would have merged, and
  what the anchor checks blocked;
- contradiction pairs found by D but not C and vice versa;
- requests whose text belongs to a gold-restricted claim the lexicon did not flag.

It refuses holdout2: that corpus stays sealed for D.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import approaches as AP  # noqa: E402
import dpipe as D  # noqa: E402
from approaches import EQ  # noqa: E402

GOLD_TO_VOCAB = {
    "equivalent": "Equivalent",
    "stronger": "Stronger",
    "contradictory": "Contradictory",
    "potential_conflict": "Potential conflict",
    "different_scope": "Different scope",
    "historical_change": "Different scope",
    "complementary": "Complementary",
    "unrelated": "Unrelated",
}


def claim_labels(gc, o):
    return [gc.gold_of(c) for c in o.base.claims]


def node_major(o, label):
    out = []
    for members in o.nodes:
        cnt = Counter(label[i] for i in members if label[i])
        out.append(cnt.most_common(1)[0][0] if cnt else None)
    return out


def wording_pairs(o, label) -> tuple[set, set]:
    """(same-assertion distinct-wording pairs merged, cross-assertion distinct-wording pairs merged).

    A wording is (assertion, claim digest). Pairs are unordered pairs of wordings in one group."""
    node_of = {}
    for n, members in enumerate(o.nodes):
        for i in members:
            node_of[i] = n
    by_group: dict[int, set] = defaultdict(set)
    for i, c in enumerate(o.base.claims):
        if label[i]:
            by_group[o.group_of[node_of[i]]].add((label[i], c.digest, c.text))
    same, cross = set(), set()
    for ws in by_group.values():
        ws = sorted(ws)
        for x in range(len(ws)):
            for y in range(x + 1, len(ws)):
                (a1, d1, t1), (a2, d2, t2) = ws[x], ws[y]
                if d1 == d2:
                    continue
                key = frozenset(((a1, d1), (a2, d2)))
                (same if a1 == a2 else cross).add((key, a1, a2, t1, t2))
    return same, cross


def gold_rel(gc, a, b):
    if a is None or b is None:
        return None
    return GOLD_TO_VOCAB.get(gc.relation(a, b), gc.relation(a, b))


def analyse(run: D.Run, n_examples: int) -> dict:
    ctx = D.context(run)
    gc = ctx.gc
    d = D.outcome(ctx)
    a, b, c = AP.approach_a(gc), AP.approach_b(gc), AP.approach_c(gc)
    lab = claim_labels(gc, d)
    maj = node_major(d, lab)
    texts = ctx.texts

    # Adjudication confusion on nominated, non-restricted pairs (C and D share base clusters and pairs).
    assert [list(x) for x in c.nodes] == d.nodes, "C and D must share base clusters"
    conf = {"C": Counter(), "D": Counter()}
    rows = []
    for p in sorted(ctx.nominated):
        i, j = p
        if ctx.restricted[i] or ctx.restricted[j]:
            continue
        g = gold_rel(gc, maj[i], maj[j])
        if g is None:
            continue
        el = {"C": c.edges[p].label, "D": d.edges[p].label}
        for k in conf:
            conf[k][f"{g} -> {el[k]}"] += 1
        rows.append((p, g, el))

    def acc(k, gold):
        sel = [r for r in rows if r[1] == gold]
        return {"gold_pairs": len(sel), "labelled_same": sum(r[2][k] == gold for r in sel)}

    gold_kinds = sorted({r[1] for r in rows})
    per_relation = {k: {g: acc(k, g) for g in gold_kinds} for k in conf}
    eq_judgements = {
        k: {
            "model_or_rule_equivalent": sum(r[2][k] == EQ for r in rows),
            "of_which_gold_not_equivalent": sum(r[2][k] == EQ and r[1] != EQ for r in rows),
        }
        for k in conf
    }
    d_wrong_eq = [
        {"S1": texts[r[0][0]], "S2": texts[r[0][1]], "gold": r[1]}
        for r in rows
        if r[2]["D"] == EQ and r[1] != EQ
    ]
    d_missed_eq = Counter(r[2]["D"] for r in rows if r[1] == EQ and r[2]["D"] != EQ)
    d_missed_eq_examples = [
        {"S1": texts[r[0][0]], "S2": texts[r[0][1]], "D": r[2]["D"], "detail": d.edges[r[0]].detail[:300]}
        for r in rows
        if r[1] == EQ and r[2]["D"] != EQ
    ][:n_examples]
    con_errors = [
        {"S1": texts[r[0][0]], "S2": texts[r[0][1]], "D": r[2]["D"]}
        for r in rows
        if r[1] == "Contradictory" and r[2]["D"] not in ("Contradictory", "Potential conflict")
    ]

    # Distinct-wording pairs merged.
    merged = {}
    cross = {}
    for name, o in (("A", a), ("B", b), ("C", c), ("D", d)):
        s, x = wording_pairs(o, claim_labels(gc, o))
        merged[name] = {k[0]: k for k in s}
        cross[name] = {k[0]: k for k in x}
    d_only = set(merged["D"]) - set(merged["A"]) - set(merged["B"]) - set(merged["C"])
    others_not_d = (set(merged["B"]) | set(merged["C"])) - set(merged["D"])
    wording = {
        name: {
            "same_assertion_pairs_merged": len(merged[name]),
            "cross_assertion_pairs_merged": len(cross[name]),
            "cross_assertion_pairs_material": sum(gc.material({k[1], k[2]}) for k in cross[name].values()),
        }
        for name in merged
    }
    wording["D_only_same_assertion_pairs"] = len(d_only)
    wording["B_or_C_but_not_D"] = len(others_not_d)
    d_only_examples = [{"S1": merged["D"][k][3], "S2": merged["D"][k][4]} for k in sorted(d_only, key=sorted)][
        :n_examples
    ]
    bc_not_d_examples = [
        {
            "S1": (merged["B"].get(k) or merged["C"][k])[3],
            "S2": (merged["B"].get(k) or merged["C"][k])[4],
            "merged_by": [n for n in ("B", "C") if k in merged[n]],
        }
        for k in sorted(others_not_d, key=sorted)
    ][:n_examples]

    # Clique anchor effect: transitive closure of Equivalent edges vs the clique groups.
    parent = list(range(len(d.nodes)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (i, j), e in d.edges.items():
        if e.label == EQ and not ctx.restricted[i] and not ctx.restricted[j]:
            parent[find(i)] = find(j)
    comp = defaultdict(set)
    comp_nodes = defaultdict(list)
    for n in range(len(d.nodes)):
        comp_nodes[find(n)].append(n)
        for i in d.nodes[n]:
            if lab[i]:
                comp[find(n)].add(lab[i])
    closure_false = [r for r, s in comp.items() if len(s) > 1]
    closure_material = [r for r in closure_false if gc.material(comp[r])]
    amb = d.ambiguous
    amb_class = Counter()
    for x in amb:
        cand, leader = x["candidate"], x["group_leader"]
        amb_class[
            "blocked_different_assertion" if maj[cand] != maj[leader] else "blocked_same_assertion"
        ] += 1
    closure_examples = []
    for r in closure_material[:n_examples]:
        seen = {}
        for n in comp_nodes[r]:
            if maj[n] and maj[n] not in seen:
                seen[maj[n]] = texts[n]
        closure_examples.append(seen)
    sizes = Counter(Counter(d.group_of).values())

    # Contradictions found (from the frozen scorer's "missed" lists).
    def found(res):
        miss = {tuple(sorted(p)) for p in res["contradictions"]["missed"]}
        return miss

    base_res = {
        r["approach"]: r
        for r in json.loads(
            (
                Path(__file__).resolve().parents[2] / "docs/evidence/m3.1/results-dev-regression.json"
            ).read_text()
        )["results"]
        if r["dataset"] == ctx.meta["dataset"]
    }
    dres = json.loads((run.path / "results.json").read_text())
    c_miss, d_miss = found(base_res["C_semantic_rules"]), found(dres)
    contradictions = {
        "found_by_D_not_C": sorted(map(list, c_miss - d_miss)),
        "found_by_C_not_D": sorted(map(list, d_miss - c_miss)),
    }

    # Gold-restricted claims the lexicon missed, sent in a request.
    restricted_assert = {k for k, v in gc.assertions.items() if v.restricted}
    sent = set()
    for r in run.requests():
        sent.update(r["pair"])
    leaked = [n for n in sent if any(lab[i] in restricted_assert for i in d.nodes[n])]

    return {
        "run_id": run.meta["run_id"],
        "dataset": ctx.meta["dataset"],
        "execution_mode": run.meta["mode"],
        "adjudication": {
            "confusion": {k: dict(v.most_common()) for k, v in conf.items()},
            "per_gold_relation": per_relation,
            "equivalent_judgements": eq_judgements,
            "D_equivalent_but_gold_not": d_wrong_eq[:n_examples],
            "D_labels_for_gold_equivalent_pairs_it_missed": dict(d_missed_eq.most_common()),
            "D_missed_equivalence_examples": d_missed_eq_examples,
            "D_errors_on_gold_contradictory_pairs": con_errors[:n_examples],
            "D_errors_on_gold_contradictory_pairs_count": len(con_errors),
        },
        "wording_pairs": wording,
        "D_only_examples": d_only_examples,
        "B_or_C_not_D_examples": bc_not_d_examples,
        "anchor_effect": {
            "closure_groups_with_2plus_assertions": len(closure_false),
            "closure_material_false_merges": len(closure_material),
            "closure_material_examples": closure_examples,
            "ambiguous_items": len(amb),
            "ambiguous_classified": dict(amb_class),
            "anchor_requests": run.meta.get("anchor_requests")
            or sum(r["phase"] == "anchor" for r in run.requests()),
            "group_sizes_in_clusters": {str(k): v for k, v in sorted(sizes.items())},
        },
        "contradictions": contradictions,
        "restricted": {
            "clusters_sent_to_model": len(sent),
            "sent_clusters_containing_gold_restricted_claims": len(leaked),
            "examples": [texts[n] for n in leaked[:n_examples]],
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--examples", type=int, default=8)
    x = ap.parse_args()
    run = D.Run(x.run)
    if run.meta["dataset"] == "holdout2":
        raise SystemExit("holdout2 is sealed for D")
    r = analyse(run, x.examples)
    if x.out:
        x.out.write_text(json.dumps(r, indent=1, default=str) + "\n")
    print(json.dumps(r, indent=1, default=str))


if __name__ == "__main__":
    main()
