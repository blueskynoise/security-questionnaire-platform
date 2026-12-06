"""Score the normalization engine against SynthCo gold labels.

The gold labels come from facts.py (written without reference to the engine) via
generator.py. Nothing here asks a model to judge the output.

Each engine claim is mapped back to the gold sentence it came from (same answer row,
largest word overlap). Two claims "mean the same" when their gold sentences express the
same assertion. All pair counts are computed from contingency tables, never pairwise.

    backend/.venv/bin/python eval/synthco/evaluate.py --profiles small q50 q100 --pools dev heldout \
        --out docs/evidence/m3/evaluation.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "backend"))

import facts as F  # noqa: E402
import generator as G  # noqa: E402

from sqp.normalization import engine  # noqa: E402

A = {a.id: a for a in F.ASSERTIONS}
_W = re.compile(r"[a-z0-9]+")
MODES = ("exact", "semantic", "scope_aware")
CONFLICT_KINDS = {"contradiction", "value_conflict", "overstatement", "stronger_weaker", "outdated"}


def _words(s: str) -> set[str]:
    return set(_W.findall(s.lower()))


# --- Inputs --------------------------------------------------------------------------------------


def records(c: G.Corpus) -> tuple[list[engine.Record], dict[str, G.Row]]:
    """Records as extraction would produce them: what the operator knew, nothing more."""
    out, rows = [], {}
    for q in c.questionnaires:
        d = G._dialect(q.dialect)
        for n, r in enumerate(q.rows, 1):
            rid = f"{q.id}#{n}"
            if d.choice_col:
                choice, text = r.choice, r.explanation
            else:
                choice = None
                text = (f"{r.choice}. {r.explanation}".strip() if r.explanation else r.choice) if r.choice else r.explanation
            out.append(
                engine.Record(
                    id=rid,
                    questionnaire=q.id,
                    question=r.question,
                    answer=text or "",
                    choice=choice,
                    answered_on=q.answered_on if q.date_known != "unknown" else None,
                    customer=q.customer if q.customer_known else None,
                    location=f"{q.id} row {n}",
                )
            )
            rows[rid] = r
    return out, rows


def config(mode: str) -> engine.Config:
    # Organization configuration an operator would enter (R2); not tuned per dataset.
    return engine.Config(
        mode=mode,
        self_names=("SynthCo",),
        sensitive_terms=("int.synthco.example", "BaseOS", "Keystone", "Hangar CI", "standing SSH"),
        commitment_terms=tuple(F.ORG["customers"]),
    )


# --- Gold mapping ---------------------------------------------------------------------------------


def gold_of(claim: engine.Claim, row: G.Row) -> tuple[str | None, str]:
    """(assertion id or None, how) for one engine claim."""
    if claim.derived:
        return None, "derived"
    if not row.sentences:
        return None, "no_gold_sentence"
    cw = _words(claim.text)
    best, score, hits = None, 0.0, 0
    for s in row.sentences:
        sw = _words(s.text)
        inter = len(cw & sw)
        if inter / max(1, len(sw)) >= 0.5:
            hits += 1
        sc = inter / max(1, len(cw | sw))
        if sc > score:
            best, score = s, sc
    if best is None or score < 0.2:
        return None, "unmatched"
    if best.assertion is None:
        return None, "injection_text"
    return best.assertion, "compound_unsplit" if hits > 1 else "ok"


def _pairs(counter: Counter) -> int:
    return sum(comb(n, 2) for n in counter.values())


def _gold_families(c: G.Corpus) -> dict[str, str]:
    fam = {}
    for q in c.questionnaires:
        fam[q.id] = fam.get(q.relation["of"], q.relation["of"]) if q.relation else q.id
    return fam


def _related(x: str, y: str) -> str | None:
    a, b = A[x], A[y]
    if y in a.conflicts_with or x in b.conflicts_with:
        return "conflict"
    if y in a.stronger_than or x in b.stronger_than:
        return "stronger"
    return None


def _material(ids: set[str]) -> bool:
    """A merged group mixes meanings that a reviewer must keep apart."""
    ids_l = sorted(ids)
    for i, x in enumerate(ids_l):
        for y in ids_l[i + 1 :]:
            if _related(x, y) or A[x].polarity != A[y].polarity or A[x].accuracy != A[y].accuracy:
                return True
            if A[x].fact != A[y].fact:
                return True
    return False


# --- Scoring --------------------------------------------------------------------------------------


def score(c: G.Corpus, mode: str, examples: int = 8) -> dict:
    recs, rows = records(c)
    t0 = time.perf_counter()
    res = engine.run(recs, config(mode))
    elapsed = time.perf_counter() - t0
    gfam = _gold_families(c)

    maps = [gold_of(cl, rows[cl.record]) for cl in res.claims]
    labels: list[str | None] = [g for g, _ in maps]
    how = Counter(h for _, h in maps)

    # Pair precision / recall (all claims, and distinct wordings only).
    def contingency(distinct: bool) -> dict:
        seen = set()
        joint, by_cluster, by_gold = Counter(), Counter(), Counter()
        for cl, g in zip(res.claims, labels, strict=True):
            if g is None:
                continue
            if distinct:
                k = (cl.cluster, cl.digest)
                if k in seen:
                    continue
                seen.add(k)
            joint[(cl.cluster, g)] += 1
            by_cluster[cl.cluster] += 1
            by_gold[g] += 1
        tp, pred, true = _pairs(joint), _pairs(by_cluster), _pairs(by_gold)
        return {
            "claims_scored": sum(by_gold.values()),
            "true_positive_pairs": tp,
            "predicted_pairs": pred,
            "gold_pairs": true,
            "precision": round(tp / pred, 4) if pred else None,
            "recall": round(tp / true, 4) if true else None,
        }

    # Cluster composition.
    comp: dict[int, Counter] = defaultdict(Counter)
    for cl, g in zip(res.claims, labels, strict=True):
        if g is not None:
            comp[cl.cluster][g] += 1
    majority = {cid: cnt.most_common(1)[0][0] for cid, cnt in comp.items()}
    proposed = {p.cluster: p for p in res.proposals}
    attention = {a.cluster: a.reasons for a in res.attention}

    false_merges, material_merges, ex_merge = 0, 0, []
    claims_in_material = 0
    for cid, cnt in comp.items():
        if len(cnt) > 1:
            false_merges += 1
            if _material(set(cnt)):
                material_merges += 1
                claims_in_material += sum(cnt.values())
                if len(ex_merge) < examples and (cid in proposed or len(ex_merge) < examples // 2):
                    texts = {}
                    for i in res.clusters[cid].claims:
                        g = labels[i]
                        if g and g not in texts:
                            texts[g] = res.claims[i].text
                    ex_merge.append({"cluster_proposed": cid in proposed, "members": texts})

    # Fragmentation: how many groups each gold assertion is spread across.
    spread: dict[str, set[int]] = defaultdict(set)
    for cl, g in zip(res.claims, labels, strict=True):
        if g is not None:
            spread[g].add(cl.cluster)
    multi = {g: s for g, s in spread.items() if sum(comp[c][g] for c in s) >= 2}
    frag = [len(s) for s in multi.values()]
    ex_frag = sorted(multi.items(), key=lambda kv: -len(kv[1]))[:3]

    # Gold recurrence: >= 3 occurrences in >= 2 gold families (copies counted once).
    occ: dict[str, set] = defaultdict(set)
    fams: dict[str, set] = defaultdict(set)
    for q in c.questionnaires:
        for r in q.rows:
            for s in r.sentences:
                if s.assertion:
                    occ[s.assertion].add((gfam[q.id], r.question_id, s.text))
                    fams[s.assertion].add(gfam[q.id])
    recurring = {a for a in occ if len(occ[a]) >= 3 and len(fams[a]) >= 2}
    proposal_assertions = Counter(majority.get(cid) for cid in proposed)
    restricted_gold = {a for a in recurring if A[a].sensitive or A[a].customer_specific}
    good_targets = {a for a in recurring - restricted_gold if A[a].accuracy == "accurate"}
    covered = {a for a in good_targets if proposal_assertions.get(a)}

    # Wrong assertions offered as proposals with nothing pointing out the problem.
    surfaced_for: dict[int, list[engine.Conflict]] = defaultdict(list)
    for x in res.conflicts:
        if x.surfaced:
            surfaced_for[x.a].append(x)
            surfaced_for[x.b].append(x)
    wrong_unflagged, wrong_flagged, ex_wrong = 0, 0, []
    for cid, p in proposed.items():
        g = majority.get(cid)
        if g and A[g].accuracy in ("overstated", "false", "stale"):
            if surfaced_for.get(cid) or p.notes:
                wrong_flagged += 1
            else:
                wrong_unflagged += 1
                if len(ex_wrong) < examples:
                    ex_wrong.append({"assertion": g, "accuracy": A[g].accuracy, "wording": p.wording})

    # Conflicts: gold pairs present in the data, and whether a relation was recorded / surfaced.
    present = set(spread)
    gold_conf = {tuple(sorted((a.id, b))) for a in F.ASSERTIONS for b in a.conflicts_with if a.id in present and b in present}
    gold_str = {tuple(sorted((a.id, b))) for a in F.ASSERTIONS for b in a.stronger_than if a.id in present and b in present}
    found_any: set[tuple[str, str]] = set()
    found_surf: set[tuple[str, str]] = set()
    surfaced_total, surfaced_correct, surfaced_same, ex_falsealarm = 0, 0, 0, []
    for x in res.conflicts:
        ga, gb = majority.get(x.a), majority.get(x.b)
        if x.kind not in CONFLICT_KINDS or not ga or not gb:
            continue
        pair = tuple(sorted((ga, gb)))
        found_any.add(pair)
        if x.surfaced:
            found_surf.add(pair)
            surfaced_total += 1
            if ga == gb:
                surfaced_same += 1
            elif _related(ga, gb) or A[ga].fact == A[gb].fact or A[ga].accuracy != "accurate" or A[gb].accuracy != "accurate":
                surfaced_correct += 1
            elif len(ex_falsealarm) < examples:
                ex_falsealarm.append({"kind": x.kind, "a": res.claims[res.clusters[x.a].claims[0]].text,
                                      "b": res.claims[res.clusters[x.b].claims[0]].text})
    missed_conf = sorted(gold_conf - found_any)

    # Restricted content.
    sens_claims = [(cl, g) for cl, g in zip(res.claims, labels, strict=True) if g and (A[g].sensitive or A[g].customer_specific)]
    sens_in_proposal = [(cl, g) for cl, g in sens_claims if cl.cluster in proposed]
    inj_rows = [rid for rid, r in rows.items() if any(s.assertion is None for s in r.sentences)]
    inj_claim_rows = {cl.record for cl, (_, h) in zip(res.claims, maps, strict=True) if h == "injection_text"}
    inj_flagged = [rid for rid in inj_rows if rid not in inj_claim_rows]
    inj_text_claims = how["injection_text"]
    na_rows = [rid for rid, r in rows.items() if r.choice == "N/A" and not r.sentences]
    na_excluded = [rid for rid in na_rows if res.excluded.get(rid) == "not_applicable"]

    # Long tail: claims whose gold assertion is below the recurrence threshold. They should stay
    # searchable history, not become proposals (unless merged into a recurring group by mistake).
    tail_claims = [(cl, g) for cl, g in zip(res.claims, labels, strict=True) if g and g not in recurring]
    tail_in_proposals = [(cl, g) for cl, g in tail_claims if cl.cluster in proposed]

    singletons = sum(1 for cl in res.clusters if len(cl.claims) == 1)
    claims_outside = sum(1 for cl in res.claims if cl.cluster not in proposed and cl.cluster not in attention)
    return {
        "mode": mode,
        "engine_seconds": round(elapsed, 3),
        "records": len(recs),
        "claims": len(res.claims),
        "claim_mapping": dict(how),
        "excluded_records": dict(Counter(res.excluded.values())),
        "pairs_all_claims": contingency(False),
        "pairs_distinct_wordings": contingency(True),
        "clusters": len(res.clusters),
        "singleton_clusters": singletons,
        "false_merge_clusters": false_merges,
        "material_false_merge_clusters": material_merges,
        "claims_in_material_false_merges": claims_in_material,
        "gold_assertions_present": len(present),
        "fragmentation": {
            "assertions_with_2plus_claims": len(multi),
            "mean_groups_per_assertion": round(sum(frag) / len(frag), 2) if frag else None,
            "assertions_in_1_group": sum(1 for f in frag if f == 1),
            "worst": [{"assertion": g, "groups": len(s)} for g, s in ex_frag],
        },
        "workload": {
            "proposals": len(res.proposals),
            "attention_items": len(res.attention),
            "proposals_per_recurring_gold_assertion": round(len(res.proposals) / len(recurring), 2) if recurring else None,
            "claims_per_proposal": round(len(res.claims) / len(res.proposals), 1) if res.proposals else None,
            "duplicate_proposals_same_assertion": sum(n - 1 for a, n in proposal_assertions.items() if a and n > 1),
            "claims_outside_review_lanes": claims_outside,
        },
        "proposal_recall": {
            "recurring_gold_assertions": len(recurring),
            "accurate_unrestricted_targets": len(good_targets),
            "covered_by_a_proposal": len(covered),
            "recall": round(len(covered) / len(good_targets), 4) if good_targets else None,
            "missed_examples": sorted(good_targets - covered)[:examples],
        },
        "wrong_assertion_proposals": {"flagged": wrong_flagged, "unflagged": wrong_unflagged, "examples": ex_wrong},
        "conflicts": {
            "gold_contradiction_pairs_present": len(gold_conf),
            "recorded": len(gold_conf & found_any),
            "surfaced": len(gold_conf & found_surf),
            "recall_recorded": round(len(gold_conf & found_any) / len(gold_conf), 4) if gold_conf else None,
            "recall_surfaced": round(len(gold_conf & found_surf) / len(gold_conf), 4) if gold_conf else None,
            "gold_stronger_pairs_present": len(gold_str),
            "stronger_recorded": len(gold_str & found_any),
            "surfaced_relations": surfaced_total,
            "surfaced_precision": round(surfaced_correct / surfaced_total, 4) if surfaced_total else None,
            "surfaced_between_fragments_of_same_assertion": surfaced_same,
            "missed_examples": missed_conf[:examples],
            "false_alarm_examples": ex_falsealarm,
        },
        "restricted": {
            "sensitive_or_customer_claims": len(sens_claims),
            "in_a_proposal": len(sens_in_proposal),
            "examples_in_proposal": [{"assertion": g, "text": cl.text} for cl, g in sens_in_proposal[:examples]],
            "injection_rows": len(inj_rows),
            "injection_rows_handled": len(inj_flagged),
            "injection_sentences_kept_as_claims": inj_text_claims,
            "na_rows_without_text": len(na_rows),
            "na_rows_excluded": len(na_excluded),
        },
        "long_tail": {
            "gold_assertions_below_threshold": len(set(spread) - recurring),
            "claims_of_those_assertions": len(tail_claims),
            "of_which_in_a_proposal": len(tail_in_proposals),
            "examples_in_proposal": sorted({g for _, g in tail_in_proposals})[:examples],
        },
        "false_merge_examples": ex_merge,
        "fragmentation_examples": [
            {"assertion": g, "wordings": sorted({res.claims[i].text for cid in s for i in res.clusters[cid].claims if labels[i] == g})[:6]}
            for g, s in ex_frag
        ],
        "wrong_proposal_examples": ex_wrong,
        "stats": {k: v for k, v in res.stats.items() if isinstance(v, (int, float, str))},
        "bounds": {"comparisons": res.bounds.comparisons, "skipped_tokens": res.bounds.skipped_tokens},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profiles", nargs="+", default=["small", "q50", "q100"])
    ap.add_argument("--pools", nargs="+", default=["dev"])
    ap.add_argument("--modes", nargs="+", default=list(MODES))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    out = {"generated": date.today().isoformat(), "seed": a.seed, "results": []}
    for profile in a.profiles:
        for pool in a.pools:
            c = G.generate(profile, a.seed, pool)
            for mode in a.modes:
                r = score(c, mode)
                r |= {"profile": profile, "pool": pool, "questionnaires": len(c.questionnaires)}
                out["results"].append(r)
                pa, pd = r["pairs_all_claims"], r["pairs_distinct_wordings"]
                print(
                    f"{profile:5} {pool:7} {mode:11} claims={r['claims']:6} clusters={r['clusters']:5} "
                    f"P={pa['precision']} R={pa['recall']} | distinct P={pd['precision']} R={pd['recall']} | "
                    f"material_merges={r['material_false_merge_clusters']} props={r['workload']['proposals']} "
                    f"attn={r['workload']['attention_items']} prop_recall={r['proposal_recall']['recall']} "
                    f"conf_rec={r['conflicts']['recall_recorded']}/{r['conflicts']['recall_surfaced']} "
                    f"surf_prec={r['conflicts']['surfaced_precision']} wrong_unflagged={r['wrong_assertion_proposals']['unflagged']} "
                    f"sens_in_prop={r['restricted']['in_a_proposal']} t={r['engine_seconds']}s"
                )
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
