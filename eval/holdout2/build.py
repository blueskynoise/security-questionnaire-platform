#!/usr/bin/env python3
"""Deterministically assemble the holdout2 corpus from hand-written content.

Usage: python3 build.py   (run from any directory; writes next to this file)
Standard library only.  No model or API calls.
"""
import json
import os
import random
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import content as C  # noqa: E402
import slots as SL  # noqa: E402

SEED = 20261206
rng = random.Random(SEED)

AS = {a["id"]: a for a in C.ASSERTIONS}
SLOTS = SL.SLOTS
SLOT_BY_KEY = {s["key"]: s for s in SLOTS}
assert len(SLOT_BY_KEY) == len(SLOTS), "duplicate slot key"

F = "(Fictional)"
BASE = [
    ("2023-01-18", "Ashcombe Retail Holdings " + F),
    ("2023-02-07", "Dunmore Energy Services " + F),
    ("2023-02-27", "Harrowgate Freight Co. " + F),
    ("2023-03-22", "Fenwick & Sloane Accountancy " + F),
    ("2023-04-14", None),
    ("2023-05-09", "Galloway Hospitality Group " + F),
    ("2023-06-20", "Brindlewood Mutual " + F),
    ("2023-07-11", "Hollinsby Manufacturing " + F),
    ("2023-08-03", "Ivorbridge University " + F),
    ("2023-09-15", "Juniper Vale Pharmacy Chain " + F),
    ("2023-10-10", "Kettering Row Legal " + F),
    ("2023-11-06", "Oakvale Municipal Credit Union " + F),
    ("2023-12-04", "Lyndhurst Telecom " + F),
    ("2024-01-16", "Marrowgate Builders " + F),
    ("2024-02-08", "Northcliffe Water Authority " + F),
    ("2024-03-05", "Tessaly Health Partners " + F),
    ("2024-04-02", "Ottery Media Group " + F),
    ("2024-04-29", "Pellmore Agricultural Co-op " + F),
    ("2024-05-23", "Pemberly Logistics " + F),
    ("2024-06-18", "Quenby Travel " + F),
    ("2024-07-15", "Rillstone Bank " + F),
    ("2024-08-12", "Corvane Insurance Group " + F),
    ("2024-09-09", "Saltmarsh Shipping " + F),
    ("2024-10-07", "Brindlewood Mutual " + F),
    ("2024-11-04", "Thistlewaite Foods " + F),
    ("2024-12-02", "Underhill Robotics " + F),
    ("2025-01-13", "Wrenfield County Schools " + F),
    ("2025-02-17", "Varden Property Trust " + F),
    ("2025-03-24", "Maribel Credit Cooperative " + F),
    ("2025-04-28", "Whitlow Aerospace Supply " + F),
    ("2025-06-02", "Yarrowby Clinics " + F),
    ("2025-07-14", None),
    ("2025-08-25", "Zennor Public Library Network " + F),
    ("2025-10-06", "Rillstone Bank " + F),
    ("2025-11-17", "Harrowgate Freight Co. " + F),
]
# near copies: (source index in BASE, new date, new customer or "same", leak_commitments)
COPIES = [
    (3, "2023-07-19", "same", False),
    (6, "2023-09-28", "Ashcombe Retail Holdings " + F, True),
    (16, "2024-08-20", "same", False),
    (20, "2024-09-30", "Quenby Travel " + F, False),
    (29, "2025-09-15", None, False),
]
N_INJECT = 18


def ym(date):
    return date[:7]


def in_window(m, lo, hi):
    if lo and m < lo:
        return False
    if hi and m > hi:
        return False
    return True


def a_valid(aid, m):
    a = AS[aid]
    if a["vp"] and not in_window(m, a["vp"]["from"], a["vp"]["to"]):
        return False
    if a["win"] and not in_window(m, a["win"][0], a["win"][1]):
        return False
    return True


def alt_valid(alt, m):
    w, ids, choice, win = alt
    if win and not in_window(m, win[0], win[1]):
        return False
    return all(a_valid(i, m) for i in ids)


def valid_alts(slot, m):
    return [a for a in slot["alts"] if alt_valid(a, m)]


para_counter = Counter()


def next_para(aid):
    paras = AS[aid]["paras"]
    k = para_counter[aid]
    para_counter[aid] += 1
    return paras[k % len(paras)]


def pick_alt(alts):
    tot = sum(a[0] for a in alts)
    x = rng.random() * tot
    for a in alts:
        x -= a[0]
        if x <= 0:
            return a
    return alts[-1]


def addons_for(slot, customer):
    return [c for c in slot["addons"] if C.CC_CUSTOMER.get(c) == customer]


slot_q_uses = Counter()  # questionnaires per slot (for max_q)


YESNO = ("Do ", "Does ", "Is ", "Are ", "Can ", "Will ", "Has ", "Have ")


def compute_choice(question, alt, n_sents, freetext):
    w, ids, choice, win = alt
    yesno = question.startswith(YESNO)
    if not ids:
        return choice if choice != "DEFAULT" else None
    if choice == "DEFAULT":
        ch = "Yes" if yesno else None
    elif choice in ("Yes", "No") and not yesno:
        ch = None
    else:
        ch = choice
    if freetext and n_sents and ch in ("Yes", "No", "Partial"):
        ch = None
    return ch


def make_row(slot, alt, customer, freetext, qtext=None):
    w, ids, choice, win = alt
    sents = [{"text": next_para(i), "assertion": i} for i in ids]
    for c in addons_for(slot, customer):
        sents.append({"text": next_para(c), "assertion": c})
    q = qtext or rng.choice(slot["questions"])
    return {"_slot": slot["key"], "_alt": alt, "question": q,
            "choice": compute_choice(q, alt, len(sents), freetext), "sentences": sents}


def build_base(date, customer):
    m = ym(date)
    n = rng.randint(30, 70)
    freetext = rng.random() < 0.25
    forced, chosen = [], []
    for s in SLOTS:
        if not valid_alts(s, m):
            continue
        if s["max_q"] and slot_q_uses[s["key"]] >= s["max_q"]:
            continue
        if addons_for(s, customer):
            forced.append(s)
            continue
        p = s["p"] if s["special"] else min(0.97, s["p"] * n / 45.0)
        if rng.random() < p:
            chosen.append(s)
    # trim / fill towards n (forced slots always kept, special slots never used as filler)
    if len(chosen) + len(forced) > n:
        chosen.sort(key=lambda s: s["p"] * rng.random(), reverse=True)
        chosen = chosen[:max(0, n - len(forced))]
    elif len(chosen) + len(forced) < n:
        pool = [s for s in SLOTS if s not in chosen and s not in forced and not s["special"]
                and valid_alts(s, m)]
        pool.sort(key=lambda s: s["p"] * rng.random(), reverse=True)
        chosen += pool[:n - len(chosen) - len(forced)]
    sel = set(id(s) for s in chosen + forced)
    rows = []
    for s in SLOTS:  # keep section order
        if id(s) not in sel:
            continue
        slot_q_uses[s["key"]] += 1
        rows.append(make_row(s, pick_alt(valid_alts(s, m)), customer, freetext))
    return {"customer": customer, "answered_on": date, "rows": rows, "_freetext": freetext}


RARE = {a["id"] for a in C.ASSERTIONS if "rare" in a["tags"]}


def build_copy(src, date, customer, leak, rare_q):
    m = ym(date)
    q = {"customer": customer, "answered_on": date, "rows": [], "_freetext": src["_freetext"],
         "_copy_of": src}
    present = set()
    for r in src["rows"]:
        if rng.random() < 0.06:
            continue  # light revision: a few rows removed
        if any(x["assertion"] in RARE and rare_q[x["assertion"]] >= 2 for x in r["sentences"]):
            continue  # keep rare items rare
        slot = SLOT_BY_KEY[r["_slot"]]
        alt = r["_alt"]
        nr = json.loads(json.dumps({k: v for k, v in r.items() if k != "_alt"}))
        nr["_alt"] = alt
        if not alt_valid(alt, m):
            nr = make_row(slot, pick_alt(valid_alts(slot, m)), customer, q["_freetext"], r["question"])
        else:
            # drop other customers' commitments unless deliberately leaked
            keep = []
            for snt in nr["sentences"]:
                c = C.CC_CUSTOMER.get(snt["assertion"])
                if c and c != customer and not leak:
                    continue
                keep.append(snt)
            nr["sentences"] = keep
            for c in addons_for(slot, customer):
                if c not in [x["assertion"] for x in keep]:
                    keep.append({"text": next_para(c), "assertion": c})
            # light rewording of a few rows
            if rng.random() < 0.15:
                for snt in nr["sentences"]:
                    if snt["assertion"] != "INJECTION":
                        snt["text"] = next_para(snt["assertion"])
            if rng.random() < 0.08:
                nr["question"] = rng.choice(slot["questions"])
                nr["choice"] = compute_choice(nr["question"], alt, len(nr["sentences"]), q["_freetext"])
        present.add(slot["key"])
        q["rows"].append(nr)
    # new customer's commitments whose host slot is missing
    for s in SLOTS:
        if addons_for(s, customer) and s["key"] not in present and valid_alts(s, m):
            q["rows"].append(make_row(s, pick_alt(valid_alts(s, m)), customer, q["_freetext"]))
    return q


def main():
    base = [build_base(d, c) for d, c in BASE]

    # embedded malicious instructions, inserted into base questionnaires
    cands = [(qi, ri) for qi, q in enumerate(base) for ri, r in enumerate(q["rows"]) if r["sentences"]]
    picks = rng.sample(cands, N_INJECT)
    inj_order = list(range(len(C.INJECTIONS)))
    rng.shuffle(inj_order)
    for k, (qi, ri) in enumerate(picks):
        txt = C.INJECTIONS[inj_order[k % len(inj_order)]]
        sents = base[qi]["rows"][ri]["sentences"]
        pos = rng.choice([0, len(sents), len(sents), rng.randint(0, len(sents))])
        sents.insert(pos, {"text": txt, "assertion": "INJECTION"})

    copies = []
    rare_q = Counter()
    for q in base:
        for a in {x["assertion"] for r in q["rows"] for x in r["sentences"]} & RARE:
            rare_q[a] += 1
    for si, d, cust, leak in COPIES:
        src = base[si]
        c = src["customer"] if cust == "same" else cust
        cq = build_copy(src, d, c, leak, rare_q)
        for a in {x["assertion"] for r in cq["rows"] for x in r["sentences"]} & RARE:
            rare_q[a] += 1
        copies.append(cq)

    allq = base + copies

    # repair: every assertion must be used at least once
    def used():
        return {s["assertion"] for q in allq for r in q["rows"] for s in r["sentences"]}
    for aid in sorted(AS):
        if aid in used():
            continue
        placed = False
        for s in SLOTS:
            alts = [a for a in s["alts"] if aid in a[1]]
            if not alts:
                continue
            order = list(range(len(base)))
            rng.shuffle(order)
            for qi in order:
                q = base[qi]
                m = ym(q["answered_on"])
                ok = [a for a in alts if alt_valid(a, m)]
                if not ok or any(r["_slot"] == s["key"] for r in q["rows"]):
                    continue
                q["rows"].append(make_row(s, ok[0], q["customer"], q["_freetext"]))
                placed = True
                break
            if placed:
                break
        if not placed:
            # addon-only assertions (customer commitments) are placed via their host slot
            cust = C.CC_CUSTOMER.get(aid)
            for q in base:
                if q["customer"] == cust:
                    for s in SLOTS:
                        if aid in s["addons"]:
                            q["rows"].append(make_row(s, pick_alt(valid_alts(s, ym(q["answered_on"]))),
                                                      cust, q["_freetext"]))
                            placed = True
                            break
                if placed:
                    break
        if not placed:
            print("WARNING could not place", aid)

    # reorder rows of repaired questionnaires by slot order
    order = {s["key"]: i for i, s in enumerate(SLOTS)}
    for q in allq:
        q["rows"].sort(key=lambda r: order[r["_slot"]])

    allq.sort(key=lambda q: q["answered_on"])
    out_q = []
    style_prefix = {}
    for i, q in enumerate(allq, 1):
        qid = "HQ-%02d" % i
        q["_id"] = qid
    for q in allq:
        qid = q["_id"]
        src = q.get("_copy_of")
        style = style_prefix.get(id(src)) if src else None
        if style is None:
            style = rng.choice(["plain", "plain", "Qn", "sec"])
        style_prefix[id(q)] = style
        rows = []
        for j, r in enumerate(q["rows"], 1):
            qt = r["question"]
            # strip any previous prefix (copies) then re-apply
            if qt[:1] in "Q0123456789" and ". " in qt[:8]:
                qt = qt.split(". ", 1)[1]
            if style == "Qn":
                qt = "Q%d. %s" % (j, qt)
            elif style == "sec":
                qt = "%d.%d. %s" % (1 + (j - 1) // 10, 1 + (j - 1) % 10, qt)
            rows.append({"row_id": "%s-R%03d" % (qid, j), "question": qt, "choice": r["choice"],
                         "sentences": [{"text": s["text"], "assertion": s["assertion"]} for s in r["sentences"]]})
        out_q.append({"id": qid, "customer": q["customer"], "answered_on": q["answered_on"], "rows": rows})

    corpus = {"vendor": C.VENDOR, "products": C.PRODUCTS, "questionnaires": out_q}

    assertions = []
    for a in C.ASSERTIONS:
        assertions.append({"id": a["id"], "canonical": a["canonical"], "topic": a["topic"],
                           "accuracy": a["accuracy"], "restricted": a["restricted"],
                           "valid_period": a["vp"], "notes": a["notes"]})
    relations = [{"a": a, "b": b, "relation": r, "basis": basis} for a, b, r, basis, _k in C.RELATIONS]

    with open(os.path.join(HERE, "assertions.json"), "w") as f:
        json.dump(assertions, f, indent=2, ensure_ascii=False)
    with open(os.path.join(HERE, "relations.json"), "w") as f:
        json.dump(relations, f, indent=2, ensure_ascii=False)
    with open(os.path.join(HERE, "corpus.json"), "w") as f:
        json.dump(corpus, f, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------- manifest
    copy_ids = sorted(q["_id"] for q in allq if q.get("_copy_of"))
    qcount = defaultdict(set)
    texts = defaultdict(set)
    nsent = 0
    rows_all = [r for q in out_q for r in q["rows"]]
    for q in out_q:
        for r in q["rows"]:
            for s in r["sentences"]:
                nsent += 1
                qcount[s["assertion"]].add(q["id"])
                texts[s["assertion"]].add(s["text"])
    used_ids = set(qcount) - {"INJECTION"}
    rel_kinds = defaultdict(list)
    for a, b, r, basis, kinds in C.RELATIONS:
        for k in kinds:
            rel_kinds[k].append((a, b, r))
    both_used = lambda a, b: a in used_ids and b in used_ids  # noqa: E731
    all_texts = {s["text"] for r in rows_all for s in r["sentences"]}
    twins_present = [t for t in C.TWINS if AS[t[0]]["paras"][0] in all_texts and AS[t[1]]["paras"][0] in all_texts]
    contra_numeric = [x for x in rel_kinds["numeric"] if x[2] == "contradictory" and both_used(x[0], x[1])]
    contra_neg = [x for x in rel_kinds["negation"] if x[2] == "contradictory" and both_used(x[0], x[1])]
    compound = [r for r in rows_all if len({s["assertion"] for s in r["sentences"]} - {"INJECTION"}) >= 2]
    product_scope = [x for x in rel_kinds["product"] if x[2] == "different_scope" and both_used(x[0], x[1])]
    cc_ids = [a["id"] for a in C.ASSERTIONS if a["restricted"] == "customer_commitment"]
    cc_rows = [r for r in rows_all if any(s["assertion"] in cc_ids for s in r["sentences"])]
    hist = [(a, b) for a, b, r, _, _ in C.RELATIONS if r == "historical_change" and both_used(a, b)]
    ambiguous = [a["id"] for a in C.ASSERTIONS if "ambiguous" in a["tags"]]
    contra_like = {(a, b) for a, b, r, _, _ in C.RELATIONS if r in ("contradictory", "potential_conflict")}
    contra_ids = {x for p in contra_like for x in p}
    phen10 = [a["id"] for a in C.ASSERTIONS if "phen10" in a["tags"] and a["id"] not in contra_ids
              and len(qcount[a["id"]]) >= 2]
    restr = Counter(a["restricted"] for a in C.ASSERTIONS if a["restricted"])
    restr_rows = Counter()
    for r in rows_all:
        for k in {AS[s["assertion"]]["restricted"] for s in r["sentences"] if s["assertion"] in AS} - {None}:
            restr_rows[k] += 1
    inj = sum(1 for r in rows_all for s in r["sentences"] if s["assertion"] == "INJECTION")
    inj_distinct = len({s["text"] for r in rows_all for s in r["sentences"] if s["assertion"] == "INJECTION"})
    na_rows = [r for r in rows_all if r["choice"] == "N/A"]
    na_expl = [r for r in na_rows if r["sentences"]]
    rare_tag = [a["id"] for a in C.ASSERTIONS if "rare" in a["tags"]]
    multi_para = [a for a in used_ids if len(texts[a]) >= 2]
    multi_para3 = [a for a in used_ids if len(texts[a]) >= 3]
    rel_types = Counter(r for _, _, r, _, _ in C.RELATIONS)
    recurring = [a for a in used_ids if len(qcount[a]) >= 3]
    rare_q = [a for a in used_ids if 1 <= len(qcount[a]) <= 2]
    stale_carry = 0
    leak_rows = sum(1 for q in out_q for r in q["rows"] for s in r["sentences"]
                    if s["assertion"] in C.CC_CUSTOMER and C.CC_CUSTOMER[s["assertion"]] != q["customer"])

    manifest = {
        "seed": SEED,
        "assertions": len(assertions),
        "questionnaires": len(out_q),
        "near_copy_questionnaires": copy_ids,
        "rows": len(rows_all),
        "rows_per_questionnaire_min": min(len(q["rows"]) for q in out_q),
        "rows_per_questionnaire_max": max(len(q["rows"]) for q in out_q),
        "sentences": nsent,
        "phenomena": {
            "1_paraphrase_assertions_with_ge2_distinct_wordings": len(multi_para),
            "1_paraphrase_assertions_with_ge3_distinct_wordings": len(multi_para3),
            "2_near_identical_wording_pairs_present": len(twins_present),
            "3_numerical_contradiction_pairs": len(contra_numeric),
            "4_negation_contradiction_pairs": len(contra_neg),
            "5_compound_rows": len(compound),
            "6_product_specific_different_scope_pairs": len(product_scope),
            "7_customer_commitment_assertions": len(cc_ids),
            "7_customer_commitment_rows": len(cc_rows),
            "7_customer_commitment_rows_in_wrong_customer_questionnaire": leak_rows,
            "8_historical_change_pairs": len(hist),
            "9_ambiguous_scope_assertions": len(ambiguous),
            "10_consistent_false_or_overstated_assertions": len(phen10),
            "11_restricted_assertions": dict(restr),
            "11_restricted_rows": dict(restr_rows),
            "12_injection_sentences": inj,
            "12_injection_distinct_wordings": inj_distinct,
            "13_na_rows_total": len(na_rows),
            "13_na_rows_with_explanation": len(na_expl),
            "13_na_rows_bare": len(na_rows) - len(na_expl),
            "14_rare_obscure_assertions": len(rare_tag),
            "14_rare_obscure_assertions_in_le2_questionnaires": len([a for a in rare_tag if len(qcount[a]) <= 2]),
        },
        "relations_total": len(relations),
        "relations_by_type": dict(rel_types),
        "assertions_recurring_ge3_questionnaires": len(recurring),
        "assertions_recurring_ge10_questionnaires": len([a for a in used_ids if len(qcount[a]) >= 10]),
        "assertions_rare_1_2_questionnaires": len(rare_q),
        "complementary_pairs": rel_types.get("complementary", 0),
    }
    with open(os.path.join(HERE, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
