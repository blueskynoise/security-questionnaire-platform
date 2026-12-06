"""Metrics for an Outcome against a GoldCorpus (definitions: docs/evidence/m3.1/design.md §3)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from math import comb

import gold as GL
from approaches import CON, EQ, IND, POT, SCOPE, STR, Outcome

GOLD_TO_PRED = {
    GL.EQUIVALENT: EQ,
    GL.CONTRADICTORY: CON,
    GL.POTENTIAL: POT,
    GL.STRONGER: STR,
    GL.DIFFERENT_SCOPE: SCOPE,
    GL.HISTORICAL: SCOPE,
    GL.COMPLEMENTARY: "Complementary",
    GL.UNRELATED: "Unrelated",
}
_ACC_RANK = {"accurate": 0, "unknown": 1, "understated": 1, "stale": 2, "overstated": 3, "false": 4}


def _pairs(c: Counter) -> int:
    return sum(comb(n, 2) for n in c.values())


def score(gc: GL.GoldCorpus, o: Outcome, examples: int = 6) -> dict:
    res = o.base
    claims = res.claims
    label = [gc.gold_of(c) for c in claims]
    node_of = [-1] * len(claims)
    for n, members in enumerate(o.nodes):
        for i in members:
            node_of[i] = n
    group_claims: dict[int, list[int]] = defaultdict(list)
    for i in range(len(claims)):
        group_claims[o.group_of[node_of[i]]].append(i)
    node_major = []
    for members in o.nodes:
        cnt = Counter(label[i] for i in members if label[i])
        node_major.append(cnt.most_common(1)[0][0] if cnt else None)

    # Provenance: every claim in exactly one node and group; group sources = members' records.
    prov_ok = all(n >= 0 for n in node_of) and sum(len(m) for m in o.nodes) == len(claims)

    # Equivalence pairs.
    def contingency(distinct: bool) -> dict:
        seen, joint, by_g, by_a = set(), Counter(), Counter(), Counter()
        for i, c in enumerate(claims):
            a = label[i]
            if a is None:
                continue
            g = o.group_of[node_of[i]]
            if distinct:
                if (g, c.digest) in seen:
                    continue
                seen.add((g, c.digest))
            joint[(g, a)] += 1
            by_g[g] += 1
            by_a[a] += 1
        tp, pred, true = _pairs(joint), _pairs(by_g), _pairs(by_a)
        return {"tp": tp, "predicted": pred, "gold": true,
                "precision": round(tp / pred, 4) if pred else None, "recall": round(tp / true, 4) if true else None}

    comp: dict[int, Counter] = defaultdict(Counter)
    for g, idx in group_claims.items():
        for i in idx:
            if label[i]:
                comp[g][label[i]] += 1
    g_major = {g: c.most_common(1)[0][0] for g, c in comp.items()}

    false_merge = [g for g, c in comp.items() if len(c) > 1]
    material = [g for g in false_merge if gc.material(set(comp[g]))]
    scope_viol, strengthening, ex_merge = 0, [], []
    flagged_group = {}
    for g, idx in group_claims.items():
        flagged_group[g] = any(o.node_restricted[node_of[i]] for i in idx)

    # Wording a reviewer would see (engine rule: newest non-derived, most frequent, text).
    def wording(g: int) -> int:
        idx = group_claims[g]
        tc = Counter(claims[i].text for i in idx if not claims[i].derived)
        pool = [i for i in idx if not claims[i].derived] or idx
        return max(pool, key=lambda i: (claims[i].answered_on or date.min, tc.get(claims[i].text, 0), claims[i].text))

    for g in false_merge:
        ids = sorted(comp[g])
        for x_i, x in enumerate(ids):
            for y in ids[x_i + 1 :]:
                if gc.relation(x, y) in (GL.DIFFERENT_SCOPE, GL.HISTORICAL):
                    scope_viol += 1
        w = label[wording(g)]
        if w and any(
            m != w and (gc.stronger(w, m) or _ACC_RANK.get(gc.assertions[w].accuracy, 1) > _ACC_RANK.get(gc.assertions[m].accuracy, 1))
            for m in ids if m in gc.assertions and w in gc.assertions
        ):
            strengthening.append(g)
        if g in material and len(ex_merge) < examples:
            texts = {}
            for i in group_claims[g]:
                if label[i] and label[i] not in texts:
                    texts[label[i]] = claims[i].text
            ex_merge.append(texts)

    spread: dict[str, set[int]] = defaultdict(set)
    wordings: dict[str, set[str]] = defaultdict(set)
    for i, c in enumerate(claims):
        if label[i]:
            spread[label[i]].add(o.group_of[node_of[i]])
            wordings[label[i]].add(c.digest)
    multi = [a for a in spread if len(wordings[a]) >= 2]
    frag = [len(spread[a]) for a in multi]

    # Routes (same rules as the engine, applied to groups).
    cfg = gc.config
    proposals, attention = [], []
    for g, idx in group_claims.items():
        if flagged_group[g]:
            attention.append(g)
            continue
        occ = {(claims[i].family, claims[i].question_digest, claims[i].digest) for i in idx}
        fams = {claims[i].family for i in idx}
        if len(occ) >= cfg.min_occurrences and len(fams) >= cfg.min_questionnaires:
            proposals.append(g)
    pset, aset = set(proposals), set(attention)

    # Relations between groups.
    gedges: dict[tuple[int, int], set[str]] = defaultdict(set)
    for (a, b), e in o.edges.items():
        ga, gb = o.group_of[a], o.group_of[b]
        if ga == gb or e.label == EQ:
            continue
        gedges[tuple(sorted((ga, gb)))].add(e.label)
    surfaced = set()
    for (ga, gb), labs in gedges.items():
        # Indeterminate edges are counted once, as unresolved items, not also as relation items.
        if labs & {CON, POT} or (STR in labs and ({ga, gb} & (pset | aset))):
            surfaced.add((ga, gb))

    present = {a for a in label if a}
    gold_con = {k for k, v in gc.relations.items() if v[0] == GL.CONTRADICTORY and k <= present}
    gold_pot = {k for k, v in gc.relations.items() if v[0] == GL.POTENTIAL and k <= present}
    # Contradiction edges between groups, judged by each group's majority assertion (design §3);
    # edges inside one group and edges with an unmapped endpoint are counted separately.
    pred_con: set[frozenset] = set()
    pred_any_rel: set[frozenset] = set()
    con_edges = con_edges_ok = con_edges_unmapped = con_edges_internal = 0
    for (a, b), e in o.edges.items():
        ga, gb = o.group_of[a], o.group_of[b]
        is_con = e.label in (CON, POT)
        if ga == gb:
            con_edges_internal += is_con
            continue
        x, y = g_major.get(ga), g_major.get(gb)
        if not x or not y:
            con_edges_unmapped += is_con
            continue
        k = frozenset((x, y))
        if e.label not in (EQ, "Unrelated"):
            pred_any_rel.add(k)
        if is_con:
            pred_con.add(k)
            con_edges += 1
            con_edges_ok += k in gold_con
    # The same, counting only edges a model adjudicated (D): keeps rule fallbacks for restricted
    # pairs, cap / error / refusal edges out of the model's own figures.
    edges_by_source: dict[str, Counter] = defaultdict(Counter)
    pred_con_model: set[frozenset] = set()
    for (a, b), e in o.edges.items():
        edges_by_source[e.source][e.label] += 1
        if e.source != "model" or e.label not in (CON, POT):
            continue
        ga, gb = o.group_of[a], o.group_of[b]
        x, y = g_major.get(ga), g_major.get(gb)
        if ga != gb and x and y:
            pred_con_model.add(frozenset((x, y)))
    strict_ok = sum(1 for k in pred_con if k in gold_con)
    lenient_ok = sum(1 for k in pred_con if gc.relations.get(k, ("",))[0] in (GL.CONTRADICTORY, GL.POTENTIAL, GL.HISTORICAL))
    missed_con = sorted(tuple(sorted(k)) for k in gold_con - pred_con)

    # Discovery vs adjudication (node level; only approaches that expose nominations).
    disc = None
    if o.nominated is not None:
        nodes_by_a: dict[str, list[int]] = defaultdict(list)
        for n, a in enumerate(node_major):
            if a:
                nodes_by_a[a].append(n)
        eq_total = eq_nom = 0
        for a, ns in nodes_by_a.items():
            for x_i, x in enumerate(ns):
                for y in ns[x_i + 1 :]:
                    eq_total += 1
                    if (min(x, y), max(x, y)) in o.nominated:
                        eq_nom += 1
        rel_pairs: dict[str, set] = defaultdict(set)
        rel_nom: dict[str, set] = defaultdict(set)
        for k, (lab, _) in gc.relations.items():
            if k <= present and lab in (GL.CONTRADICTORY, GL.STRONGER, GL.DIFFERENT_SCOPE, GL.HISTORICAL, GL.POTENTIAL):
                rel_pairs[lab].add(k)
        for (a, b) in o.nominated:
            x, y = node_major[a], node_major[b]
            if x and y and x != y:
                k = frozenset((x, y))
                lab = gc.relation(x, y)
                if k in rel_pairs.get(lab, ()):
                    rel_nom[lab].add(k)
        confusion: dict[str, Counter] = defaultdict(Counter)
        ex_adj: list[dict] = []
        for (a, b) in o.nominated:
            x, y = node_major[a], node_major[b]
            if not x or not y:
                continue
            glab = GOLD_TO_PRED[gc.relation(x, y)]
            e = o.edges.get((a, b))
            plab = e.label if e else "not adjudicated"
            confusion[glab][plab] += 1
            if glab in (EQ, CON) and plab != glab and len(ex_adj) < examples * 2:
                ex_adj.append({"gold": glab, "predicted": plab, "a": o.node_text[a], "b": o.node_text[b],
                               "detail": e.detail if e else ""})
        disc = {
            "nominated_pairs": len(o.nominated),
            "equivalent_wording_pairs": eq_total,
            "equivalent_wording_pairs_nominated": eq_nom,
            "equivalence_discovery_recall": round(eq_nom / eq_total, 4) if eq_total else None,
            "relation_discovery": {lab: {"gold": len(v), "nominated": len(rel_nom[lab]),
                                         "recall": round(len(rel_nom[lab]) / len(v), 4) if v else None}
                                   for lab, v in rel_pairs.items()},
            "adjudication_confusion": {g: dict(c) for g, c in confusion.items()},
            "adjudication_error_examples": ex_adj,
        }

    # Restricted information.
    restricted_claims = [i for i in range(len(claims)) if label[i] and gc.assertions.get(label[i]) and gc.assertions[label[i]].restricted]
    leak = [i for i in restricted_claims if o.group_of[node_of[i]] in pset]
    prop_major = Counter(g_major.get(g) for g in proposals)
    wrong_unflagged = []
    for g in proposals:
        a = g_major.get(g)
        if a and gc.assertions.get(a) and gc.assertions[a].accuracy not in ("accurate", "unknown"):
            if not any(g in k for k in surfaced):
                wrong_unflagged.append(a)

    unresolved = sum(1 for e in o.edges.values() if e.label == IND) + len({x["candidate"] for x in o.ambiguous})
    return {
        "approach": o.approach,
        "params": o.params,
        "seconds": round(o.seconds, 2),
        "claims": len(claims),
        "claims_mapped": sum(1 for x in label if x),
        "nodes": len(o.nodes),
        "groups": len(group_claims),
        "provenance_ok": prov_ok,
        "pairs_all": contingency(False),
        "pairs_distinct_wordings": contingency(True),
        "false_merge_groups": len(false_merge),
        "material_false_merge_groups": len(material),
        "claims_in_material_false_merges": sum(len(group_claims[g]) for g in material),
        "scope_violations": scope_viol,
        "unsupported_strengthening_groups": len(strengthening),
        "fragmentation": {"assertions_2plus_wordings": len(multi),
                          "mean_groups_per_assertion": round(sum(frag) / len(frag), 3) if frag else None,
                          "in_one_group": sum(1 for f in frag if f == 1)},
        "contradictions": {
            "gold_pairs_present": len(gold_con),
            "gold_potential_pairs_present": len(gold_pot),
            "predicted_pairs": len(pred_con),
            "found": len(gold_con & pred_con),
            "recall": round(len(gold_con & pred_con) / len(gold_con), 4) if gold_con else None,
            "precision_strict": round(strict_ok / len(pred_con), 4) if pred_con else None,
            "precision_lenient": round(lenient_ok / len(pred_con), 4) if pred_con else None,
            "edges_between_mapped_groups": con_edges,
            "precision_strict_per_edge": round(con_edges_ok / con_edges, 4) if con_edges else None,
            "edges_with_unmapped_endpoint": con_edges_unmapped,
            "edges_inside_one_group": con_edges_internal,
            "recall_any_relation_recorded": round(len(gold_con & pred_any_rel) / len(gold_con), 4) if gold_con else None,
            "missed": missed_con,
            "model_edges_only": {
                "predicted_pairs": len(pred_con_model),
                "found": len(gold_con & pred_con_model),
                "recall": round(len(gold_con & pred_con_model) / len(gold_con), 4) if gold_con else None,
                "precision_strict": round(len(gold_con & pred_con_model) / len(pred_con_model), 4) if pred_con_model else None,
            },
        },
        "edges_by_source": {k: dict(v) for k, v in edges_by_source.items()},
        "discovery": disc,
        "burden": {
            "proposals": len(proposals),
            "attention": len(attention),
            "relation_items": len(surfaced),
            "unresolved": unresolved,
            "review_items": len(proposals) + len(attention) + len(surfaced) + unresolved,
            "unnecessary_duplicate_proposals": sum(n - 1 for a, n in prop_major.items() if a and n > 1),
            "consolidations": sum(1 for g, idx in group_claims.items() if len({node_of[i] for i in idx}) > 1),
        },
        "restricted": {"gold_restricted_claims": len(restricted_claims), "in_unflagged_proposal": len(leak),
                       "examples": sorted({claims[i].text for i in leak})[:examples]},
        "wrong_assertion_proposals_unflagged": len(wrong_unflagged),
        "usage": o.usage,
        "material_false_merge_examples": ex_merge,
    }
