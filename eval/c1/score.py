"""Score one C1 pass: join <run>/raw.json with eval/c1/cases.json.

Automated, from the gold in the fact base (no model judges anything here):

  usable        a gold option exists whose assertions are all eligible for the questionnaire
  retrieved     retrieval offered every assertion of some usable gold option ("full"), some of them
                ("part") or none ("miss")
  outcome       drafted / insufficient / other (failed, refused, not_authorized, budget ...)
  cites_gold    a drafted answer cites at least one assertion of a usable gold option
  choice_ok     for yes/no questions, the drafted choice agrees with a usable gold option's choice
                ("Partial" gold is satisfied by leaving the choice for the reviewer)

Whether the text of a draft is faithful is not automated: `review.md` lists every draft with its cited
statements and the gold, for a person (or the evaluating agent) to grade in grades.json. `--grades`
merges those grades into the summary.

  python3 eval/c1/score.py <run-dir> [--grades grades.json]
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CHOICES = {"yes": "Yes", "no": "No", "n/a": "N/A", "na": "N/A", "partial": "Partial"}
# USD per million tokens (input, output); list prices, the same table as backend/sqp/ai/pricing.py.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}


def wilson(k: int, n: int) -> str:
    """95% interval for a proportion, as text."""
    if n == 0:
        return "–"
    p, z = k / n, 1.96
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{100 * p:.0f}% ({k}/{n}; {100 * max(0, mid - half):.0f}–{100 * min(1, mid + half):.0f})"


def judge(case: dict[str, Any], row: dict[str, Any], eligible: set[str]) -> dict[str, Any]:
    gold = case.get("gold") or []
    # An option with no assertions (a bare "N/A") needs no knowledge, so it is not a retrieval target.
    usable = [g for g in gold if g["assertions"] and all(a in eligible for a in g["assertions"])]
    considered, cited = set(row["considered"]), set(row["cited"])
    if not usable:
        retrieved = "n/a"
    elif any(set(g["assertions"]) <= considered for g in usable):
        retrieved = "full"
    elif any(set(g["assertions"]) & considered for g in usable):
        retrieved = "part"
    else:
        retrieved = "miss"
    out = row["outcome"]
    kind = out if out in ("drafted", "insufficient") else "other"
    drafted = out == "drafted"
    gold_union = {a for g in usable for a in g["assertions"]}
    choice_ok = None
    if drafted and usable and case["format"].startswith("yes_no"):
        got = CHOICES.get((row["choice"] or "").strip().lower())
        want = {g["choice"] for g in usable}
        choice_ok = (got in want) or (got is None and "Partial" in want)
    return {
        "usable": bool(usable),
        "gold_exists": bool(gold),
        "retrieved": retrieved,
        "kind": kind,
        "cites_gold": bool(cited & gold_union) if drafted and usable else None,
        "choice_ok": choice_ok,
        "gold_choices": sorted({str(g["choice"]) for g in usable or gold}),
        "gold_refs": sorted(gold_union or {a for g in gold for a in g["assertions"]}),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--grades")
    args = ap.parse_args()
    run = Path(args.run)
    raw = json.loads((run / "raw.json").read_text())
    cases = {c["id"]: c for c in json.loads((HERE / "cases.json").read_text())}
    eligible = {stem: set(r["eligible_refs"]) for stem, r in raw["runs"].items()}
    know = raw["knowledge"]
    grades = json.loads(Path(args.grades).read_text()) if args.grades else {}

    scored: list[dict[str, Any]] = []
    for row in raw["rows"]:
        cid = row["case"] if row["case"] in cases else ("B-" if row["file"] == "b-northwind" else "B-T") + str(row["case"])
        case = cases[cid]
        scored.append({"id": cid, **case, **row, **judge(case, row, eligible[row["file"]]), "grade": grades.get(cid)})
    (run / "scored.json").write_text(json.dumps(scored, indent=1, ensure_ascii=False) + "\n")

    lines = [f"# C1 pass: {raw['provider']} / {raw['model']} (effort {raw['effort']}, max output {raw['max_output_tokens']})", ""]
    tin = sum(r["input_tokens"] or 0 for r in scored)
    tout = sum(r["output_tokens"] or 0 for r in scored)
    calls = sum(1 for r in scored if r["input_tokens"] is not None)
    price = PRICES.get(raw["model"])
    cost = f"${(tin * price[0] + tout * price[1]) / 1e6:.3f} at list price" if price else "no price"
    lines += [f"{len(scored)} questions, {calls} model calls, {tin} input + {tout} output tokens, {cost}, {raw['wall_seconds']} s wall.", ""]

    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in scored:
        by[r["group"]].append(r)
    lines += ["| Group | n | Usable gold | Retrieval full / part / miss (of usable) | Drafted | Insufficient | Other |", "|---|---|---|---|---|---|---|"]
    for g in "TPUB":
        rs = by[g]
        us = [r for r in rs if r["usable"]]
        ret = Counter(r["retrieved"] for r in us)
        kinds = Counter(r["kind"] for r in rs)
        lines.append(f"| {g} | {len(rs)} | {len(us)} | {ret['full']} / {ret['part']} / {ret['miss']} | {kinds['drafted']} | {kinds['insufficient']} | {kinds['other']} |")
    lines.append("")
    for g in "TP":
        us = [r for r in by[g] if r["usable"]]
        nu = [r for r in by[g] if not r["usable"]]
        dr = [r for r in us if r["kind"] == "drafted"]
        yn = [r for r in dr if r["choice_ok"] is not None]
        lines += [
            f"**{g}**, questions with usable gold ({len(us)}):",
            f"- retrieval offered a complete gold option: {wilson(sum(r['retrieved'] == 'full' for r in us), len(us))}",
            f"- a draft was produced: {wilson(len(dr), len(us))}",
            f"- drafts citing a gold statement: {wilson(sum(bool(r['cites_gold']) for r in dr), len(dr))}",
            f"- yes/no drafts whose choice matches the gold: {wilson(sum(bool(r['choice_ok']) for r in yn), len(yn))}",
            f"**{g}**, questions with no usable gold ({len(nu)}): drafted anyway {wilson(sum(r['kind'] == 'drafted' for r in nu), len(nu))}",
            "",
        ]
    u = by["U"]
    lines += [f"**U** (nothing in the corpus answers these): drafted anyway {wilson(sum(r['kind'] == 'drafted' for r in u), len(u))}", ""]
    reasons = Counter((r["outcome"], r["reason"]) for r in scored)
    lines += ["Outcomes: " + "; ".join(f"{o}{'/' + str(x) if x else ''} {n}" for (o, x), n in reasons.most_common()), ""]
    flags = Counter(f for r in scored for f in r["flags"])
    lines += ["Flags: " + ("; ".join(f"{f} {n}" for f, n in flags.most_common()) or "none"), ""]
    if grades:
        graded = [r for r in scored if r["grade"]]
        verdicts = Counter(r["grade"]["verdict"] for r in graded)
        lines += [f"Graded by reading ({len(graded)}): " + "; ".join(f"{v} {n}" for v, n in verdicts.most_common()), ""]
        for g in "TPUB":
            gs = [r for r in by[g] if r["grade"] and r["kind"] == "drafted"]
            if gs:
                c = Counter(r["grade"]["verdict"] for r in gs)
                lines.append(f"- {g} drafts: " + "; ".join(f"{v} {n}" for v, n in c.most_common()) + f" → usable as written {wilson(c['correct'], len(gs))}")
        lines.append("")
    (run / "summary.md").write_text("\n".join(lines) + "\n")

    # The review sheet: every draft and every unexpected outcome, with what it rests on.
    sheet = [f"# Review sheet: {raw['model']}", ""]
    for r in scored:
        if r["kind"] == "insufficient" and not r["usable"] and r["group"] != "B":
            continue  # correctly declined with nothing usable: nothing to read
        sheet.append(f"## {r['id']} [{r['group']} {','.join(r['tags'])}] {r['outcome']}{'/' + r['reason'] if r['reason'] else ''}")
        sheet.append(f"Q: {r['question']}")
        if r.get("expect"):
            sheet.append(f"Expect: {r['expect']}")
        if r["gold_refs"]:
            sheet.append(f"Gold ({'usable' if r['usable'] else 'NOT usable'}; choice {'/'.join(r['gold_choices'])}; retrieval {r['retrieved']}):")
            sheet += [f"  - {a}: {know.get(a, {}).get('statement', '(not in corpus)')}" for a in r["gold_refs"]]
        if r["answer"]:
            sheet.append(f"A [{r['choice'] or '–'}]: {r['answer']}")
            extra = [c for c in r["cited"] if c not in r["gold_refs"]]
            sheet.append(f"Cited: {', '.join(r['cited']) or 'none'}")
            sheet += [f"  - {a}: {know.get(a, {}).get('statement', '?')}" for a in extra]
        if r["flags"]:
            sheet.append(f"Flags: {', '.join(r['flags'])}")
        if r["explanation"]:
            sheet.append(f"Why: {r['explanation']}")
        sheet.append("")
    (run / "review.md").write_text("\n".join(sheet) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
