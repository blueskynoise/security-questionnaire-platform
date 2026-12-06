"""Why does the M3 engine miss gold contradictions? One row per missed gold pair (M3.1 brief §5).

Cause per missed pair (first that applies, over every pair of wordings of the two assertions):
  candidate_discovery  - no wording pair shares enough subject words to be compared (Jaccard < 0.3)
  threshold            - best subject Jaccard in [0.3, 0.4): a slightly lower threshold would compare them
  interpretation       - compared, but the extracted features are identical: no difference detected
  missing_scope        - compared and classified 'scope_variant' (different scope / entities read)
  misclassification    - compared and classified as another relation (stronger_weaker, overstatement, outdated)
  lexical_normalization - not compared because one side produced no claim/features (e.g. choice-only)
plus a 'semantic_discovery' column: would C's embedding discovery have nominated the pair?
and 'gold_note' for gold pairs whose assertions differ in timing (period differences are not contradictions).
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import approaches as AP  # noqa: E402
import gold as GL  # noqa: E402
from sqp.normalization.cluster import jaccard  # noqa: E402
from sqp.normalization.engine import classify  # noqa: E402


def analyse(dataset: str) -> dict:
    gc = GL.load(dataset)
    a = AP.approach_a(gc)
    c = AP.approach_c(gc)
    res = a.base
    label = [gc.gold_of(x) for x in res.claims]
    major = []
    for cl in res.clusters:
        cnt = Counter(label[i] for i in cl.claims if label[i])
        major.append(cnt.most_common(1)[0][0] if cnt else None)
    nodes_of: dict[str, list[int]] = defaultdict(list)
    for n, m in enumerate(major):
        if m:
            nodes_of[m].append(n)
    found = set()
    for (i, j), e in a.edges.items():
        if e.label in (AP.CON, AP.POT) and major[i] and major[j]:
            found.add(frozenset((major[i], major[j])))
    sem_nom = set()
    for i, j in c.nominated or ():
        if major[i] and major[j]:
            sem_nom.add(frozenset((major[i], major[j])))
    present = set(nodes_of)
    gold = sorted(
        (tuple(sorted(k)) for k, v in gc.relations.items() if v[0] == GL.CONTRADICTORY and k <= present)
    )
    rows = []
    for x, y in gold:
        k = frozenset((x, y))
        if k in found:
            continue
        best_sim, kinds = 0.0, Counter()
        best_pair = None
        for i in nodes_of[x]:
            for j in nodes_of[y]:
                fa, fb = res.clusters[i].features, res.clusters[j].features
                s = jaccard(fa.subject, fb.subject)
                if s > best_sim:
                    best_sim, best_pair = s, (i, j)
                if s >= gc.config.conflict_similarity:
                    kinds["same_features" if fa.key() == fb.key() else classify(fa, fb)[0]] += 1
        if kinds:
            if kinds.get("scope_variant"):
                cause = "missing_scope" if not (set(kinds) - {"scope_variant", "same_features"}) else "misclassification"
            elif set(kinds) == {"same_features"}:
                cause = "interpretation"
            else:
                cause = "misclassification"
        elif best_sim >= 0.3:
            cause = "threshold"
        elif best_pair is None:
            cause = "lexical_normalization"
        else:
            cause = "candidate_discovery"
        i, j = best_pair or (nodes_of[x][0], nodes_of[y][0])
        fa, fb = res.clusters[i].features, res.clusters[j].features
        ax, ay = gc.assertions[x], gc.assertions[y]
        rows.append({
            "a": x, "b": y, "cause": cause,
            "classified_as": dict(kinds),
            "best_subject_jaccard": round(best_sim, 3),
            "semantic_discovery_nominates": k in sem_nom,
            "text_a": res.claims[res.clusters[i].claims[0]].text,
            "text_b": res.claims[res.clusters[j].claims[0]].text,
            "features_a": fa.as_dict(), "features_b": fb.as_dict(),
            "accuracy": [ax.accuracy, ay.accuracy],
            "gold_note": _note(x, y),
        })
    return {"dataset": dataset, "gold_pairs_present": len(gold), "found": len(gold) - len(rows),
            "missed": len(rows), "causes": dict(Counter(r["cause"] for r in rows)),
            "semantic_discovery_would_nominate": sum(r["semantic_discovery_nominates"] for r in rows),
            "period_difference_in_gold": sum(1 for r in rows if r["gold_note"]),
            "rows": rows}


def _note(x: str, y: str) -> str:
    try:
        import facts as F
    except ImportError:
        return ""
    A = {a.id: a for a in F.ASSERTIONS}
    if x in A and y in A and A[x].timing != A[y].timing:
        return f"timing differs ({A[x].timing} vs {A[y].timing}): may be a period difference, not a contradiction"
    return ""


if __name__ == "__main__":
    out = {d: analyse(d) for d in sys.argv[1:] or ["regression", "dev"]}
    for d, r in out.items():
        print(d, {k: v for k, v in r.items() if k != "rows"})
    Path("docs/evidence/m3.1").mkdir(parents=True, exist_ok=True)
    Path("docs/evidence/m3.1/contradiction-misses.json").write_text(json.dumps(out, indent=1))
