"""Run M3.1 approaches over datasets and write scored results.

    python eval/m31/run.py --datasets dev regression --approaches A B C --out docs/evidence/m3.1/results-dev.json
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import approaches as AP  # noqa: E402
import gold as GL  # noqa: E402
from score import score  # noqa: E402


def run_one(dataset: str, approach: str, opts: dict) -> dict:
    gc = GL.load(dataset)
    t0 = time.perf_counter()
    if approach == "A":
        o = AP.approach_a(gc)
    elif approach == "B":
        o = AP.approach_b(gc)
    elif approach == "C":
        d = AP.Discovery(k=opts.get("k", 10), floor=opts.get("floor", 0.80))
        o = AP.approach_c(gc, d, opts.get("equiv_subject", 0.34), opts.get("relation_subject", 0.25))
    elif approach == "D":
        d = AP.Discovery(k=opts.get("k", 10), floor=opts.get("floor", 0.80))
        o = AP.approach_d(gc, d, max_calls=opts.get("max_calls", 2000))
    else:
        raise SystemExit(approach)
    r = score(gc, o)
    r["dataset"] = dataset
    r["wall_seconds_including_scoring"] = round(time.perf_counter() - t0, 2)
    r["peak_rss_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    return r


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="+", default=["dev"])
    ap.add_argument("--approaches", nargs="+", default=["A", "B", "C"])
    ap.add_argument("--opts", default="{}", help="JSON options for C/D")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    opts = json.loads(a.opts)
    results = []
    for ds in a.datasets:
        for x in a.approaches:
            r = run_one(ds, x, opts)
            results.append(r)
            c, b, pd = r["contradictions"], r["burden"], r["pairs_distinct_wordings"]
            print(
                f"{ds:10} {r['approach']:17} groups={r['groups']:5} P={r['pairs_all']['precision']} "
                f"distinctR={pd['recall']} matFM={r['material_false_merge_groups']} scopeV={r['scope_violations']} "
                f"strength={r['unsupported_strengthening_groups']} frag={r['fragmentation']['mean_groups_per_assertion']} "
                f"con R={c['recall']} ({c['found']}/{c['gold_pairs_present']}) Ps={c['precision_strict']} "
                f"props={b['proposals']} attn={b['attention']} rel={b['relation_items']} unres={b['unresolved']} "
                f"items={b['review_items']} dup={b['unnecessary_duplicate_proposals']} leak={r['restricted']['in_unflagged_proposal']} "
                f"t={r['seconds']}s rss={r['peak_rss_mib']}MiB",
                flush=True,
            )
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps({"opts": opts, "results": results}, indent=1, default=str))


if __name__ == "__main__":
    main()
