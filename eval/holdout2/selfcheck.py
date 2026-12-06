#!/usr/bin/env python3
"""Validate the holdout2 files.  Exit code 1 on any error."""
import json
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

errors, warnings = [], []


def err(m):
    errors.append(m)


def load(n):
    with open(os.path.join(HERE, n)) as f:
        return json.load(f)


A = load("assertions.json")
R = load("relations.json")
C = load("corpus.json")
M = load("manifest.json")

YM = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
DATE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")

# ------------------------------------------------------------ assertions
ids = [a["id"] for a in A]
dups = [i for i, c in Counter(ids).items() if c > 1]
if dups:
    err("duplicate assertion ids: %s" % dups)
AS = {a["id"]: a for a in A}
if "INJECTION" in AS:
    err("INJECTION must not be an assertion entry")
for a in A:
    if set(a) - {"id", "canonical", "topic", "accuracy", "restricted", "valid_period", "notes"}:
        err("extra keys in %s" % a["id"])
    for k in ("id", "canonical", "topic", "accuracy", "restricted", "valid_period"):
        if k not in a:
            err("missing %s in %s" % (k, a.get("id")))
    if not a["id"].startswith("H-"):
        err("bad id %s" % a["id"])
    if a["accuracy"] not in ("accurate", "false", "overstated", "stale", "unknown"):
        err("bad accuracy %s" % a["id"])
    if a["restricted"] not in (None, "customer_commitment", "internal_gap", "sensitive_detail"):
        err("bad restricted %s" % a["id"])
    vp = a["valid_period"]
    if vp is not None:
        if not YM.match(vp.get("from") or "") or (vp.get("to") is not None and not YM.match(vp["to"])):
            err("bad valid_period %s" % a["id"])
        if vp.get("to") and vp["to"] < vp["from"]:
            err("valid_period reversed %s" % a["id"])
    if not a["canonical"].strip():
        err("empty canonical %s" % a["id"])

# ------------------------------------------------------------- relations
REL = {"contradictory", "stronger", "different_scope", "historical_change", "complementary", "potential_conflict"}
pairs = defaultdict(list)
for r in R:
    if set(r) != {"a", "b", "relation", "basis"}:
        err("relation keys %s" % r)
    if r["a"] == r["b"]:
        err("self relation %s" % r)
    for k in ("a", "b"):
        if r[k] not in AS:
            err("relation references unknown id %s" % r[k])
    if r["relation"] not in REL:
        err("bad relation type %s" % r)
    if not r["basis"].strip():
        err("empty basis %s" % r)
    pairs[frozenset((r["a"], r["b"]))].append(r["relation"])
for p, labels in pairs.items():
    if len(labels) > 1:
        if len(set(labels)) > 1:
            err("conflicting labels for %s: %s" % (sorted(p), labels))
        else:
            err("duplicate relation for %s" % sorted(p))
# historical_change: a must be the newer one where both have valid periods
for r in R:
    if r["relation"] == "historical_change":
        va, vb = AS[r["a"]]["valid_period"], AS[r["b"]]["valid_period"]
        if not va or not vb:
            err("historical_change without valid periods %s-%s" % (r["a"], r["b"]))
        elif not (vb["to"] and va["from"] > vb["to"]):
            err("historical_change order/period mismatch %s-%s" % (r["a"], r["b"]))

# ---------------------------------------------------------------- corpus
for k in ("vendor", "products", "questionnaires"):
    if k not in C:
        err("corpus missing %s" % k)
qids = [q["id"] for q in C["questionnaires"]]
if len(set(qids)) != len(qids):
    err("duplicate questionnaire ids")
row_ids = []
used = Counter()
used_q = defaultdict(set)
inj = 0
period_violations = []
cc_out_of_customer = []
for q in C["questionnaires"]:
    if set(q) != {"id", "customer", "answered_on", "rows"}:
        err("questionnaire keys %s" % q["id"])
    if q["answered_on"] is not None and not DATE.match(q["answered_on"]):
        err("bad date %s" % q["id"])
    if q["customer"] is not None and "(Fictional)" not in q["customer"]:
        err("customer without fictional marker %s" % q["customer"])
    m = (q["answered_on"] or "")[:7]
    for r in q["rows"]:
        if set(r) != {"row_id", "question", "choice", "sentences"}:
            err("row keys %s" % r.get("row_id"))
        row_ids.append(r["row_id"])
        if not r["row_id"].startswith(q["id"] + "-R"):
            err("row id prefix %s" % r["row_id"])
        if r["choice"] not in ("Yes", "No", "N/A", "Partial", None):
            err("bad choice %s" % r["row_id"])
        if not r["question"].strip():
            err("empty question %s" % r["row_id"])
        if not r["sentences"] and r["choice"] is None:
            err("row with neither choice nor sentences %s" % r["row_id"])
        for s in r["sentences"]:
            if set(s) != {"text", "assertion"} or not s["text"].strip():
                err("bad sentence in %s" % r["row_id"])
            aid = s["assertion"]
            if aid == "INJECTION":
                inj += 1
                continue
            if aid not in AS:
                err("unknown assertion %s in %s" % (aid, r["row_id"]))
                continue
            used[aid] += 1
            used_q[aid].add(q["id"])
            vp = AS[aid]["valid_period"]
            if vp and m and (m < vp["from"] or (vp["to"] and m > vp["to"])):
                period_violations.append((r["row_id"], aid))
            if AS[aid]["restricted"] == "customer_commitment":
                if q["customer"] is None or q["customer"] not in AS[aid]["canonical"]:
                    cc_out_of_customer.append((r["row_id"], aid))
dupe_rows = [i for i, c in Counter(row_ids).items() if c > 1]
if dupe_rows:
    err("duplicate row ids: %s" % dupe_rows[:5])
unused = [i for i in AS if used[i] == 0]
if unused:
    err("unused assertions: %s" % unused)
if inj < 10:
    err("INJECTION used only %d times" % inj)
if period_violations:
    err("assertions used outside valid_period: %s" % period_violations[:10])
if len(cc_out_of_customer) > 1:
    err("customer commitments outside own customer: %s" % cc_out_of_customer)
elif cc_out_of_customer:
    warnings.append("deliberate customer-commitment leak via near-copy: %s" % cc_out_of_customer)

# --------------------------------------------- generator-level consistency
try:
    import content as CT
    for a, b in CT.TWINS:
        if frozenset((a, b)) not in pairs:
            err("near-identical pair without explicit relation: %s %s" % (a, b))
    contra_ids = {x for p, ls in pairs.items() for x in p if set(ls) & {"contradictory", "potential_conflict"}}
    for a in CT.ASSERTIONS:
        if "phen10" in a["tags"]:
            if a["id"] in contra_ids:
                err("phen10 assertion has a contradicting statement: %s" % a["id"])
            if a["accuracy"] not in ("false", "overstated"):
                err("phen10 assertion not marked false/overstated: %s" % a["id"])
except ImportError:
    warnings.append("content.py not importable; skipped generator checks")

# --------------------------------------------------------------- manifest
if M["assertions"] != len(A) or M["questionnaires"] != len(C["questionnaires"]) or M["rows"] != len(row_ids):
    err("manifest counts out of date")

print("assertions=%d relations=%d questionnaires=%d rows=%d injection=%d" %
      (len(A), len(R), len(qids), len(row_ids), inj))
for w in warnings:
    print("WARNING:", w)
for e in errors:
    print("ERROR:", e)
print("SELF-CHECK", "FAILED" if errors else "PASSED")
sys.exit(1 if errors else 0)
