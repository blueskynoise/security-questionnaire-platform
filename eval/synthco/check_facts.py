"""Validate the SynthCo ground-truth dataset (facts.py + heldout.py).

Usage: python3 eval/synthco/check_facts.py
Exits non-zero if any hard check fails; prints counts and soft warnings.
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import facts as F  # noqa: E402
from heldout import HELDOUT  # noqa: E402

TOPICS = {
    "access_control", "sdlc", "encryption", "logging", "incident_response", "vendor_mgmt", "bcdr",
    "data_residency", "hr_security", "physical", "privacy", "network", "vuln_mgmt", "compliance",
    "hosting", "noise",
}
DISCLOSURE = ["external", "nda", "internal", "restricted"]
ACCURACY = {"accurate", "overstated", "understated", "stale", "false"}
MODALITY = ["capability", "policy", "implemented", "enforced", "verified"]
COVERAGE = ["some", "scoped", "unqualified", "all"]
POLARITY = {"positive", "negative"}
TIMING = {"current", "historical", "planned", "time_specific"}
PARTY = {"organization", "employees", "customers", "vendors"}
KIND = {"practice", "policy", "product_feature", "commitment", "result", "disclosure_statement"}
DISTORTION = {"none", "overstatement", "stale", "incorrect", "commitment", "sensitive_overdisclosure",
              "understatement"}
FORMAT_CHOICES = {
    "yes_no": {"Yes", "No", "Partial"},
    "yes_no_na": {"Yes", "No", "Partial", "N/A", None},
    "free": {None, "N/A"},
}
PRODUCTS = {"atlas", "beacon", "comet"}
PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
ALLOWED_PLACEHOLDERS = {"customer", "year"}

errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def parse_date(s: str | None, where: str) -> date | None:
    if s is None:
        return None
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        err(f"{where}: unparseable date {s!r}")
        return None


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w{}%/.-]+", " ", text.lower())).strip(" .")


RANGE_START = parse_date(F.ORG["date_range"]["start"], "ORG.date_range.start")
RANGE_END = parse_date(F.ORG["date_range"]["end"], "ORG.date_range.end")

# --------------------------------------------------------------------------- ids
all_ids = [f.id for f in F.FACTS] + [a.id for a in F.ASSERTIONS] + [q.id for q in F.QUESTIONS]
for i, n in Counter(all_ids).items():
    if n > 1:
        err(f"duplicate id {i} ({n}x)")

facts = {f.id: f for f in F.FACTS}
assertions = {a.id: a for a in F.ASSERTIONS}
questions = {q.id: q for q in F.QUESTIONS}

# --------------------------------------------------------------------------- facts
fact_windows: dict[str, tuple[date | None, date | None]] = {}
for f in F.FACTS:
    if not f.id.startswith("F-"):
        err(f"{f.id}: fact ids must start with F-")
    if f.topic not in TOPICS:
        err(f"{f.id}: unknown topic {f.topic}")
    if f.disclosure not in DISCLOSURE:
        err(f"{f.id}: bad disclosure {f.disclosure}")
    if not f.description.strip():
        err(f"{f.id}: empty description")
    a = parse_date(f.effective_from, f.id)
    b = parse_date(f.effective_to, f.id)
    if a and b and a > b:
        err(f"{f.id}: effective_from after effective_to")
    for d in (a, b):
        if d and RANGE_START and RANGE_END and not (RANGE_START <= d <= RANGE_END):
            err(f"{f.id}: date {d} outside ORG date range")
    fact_windows[f.id] = (a, b)

# --------------------------------------------------------------------------- assertions
seen_phrasings: dict[str, str] = {}


def check_phrasing(text: str, owner: str, customer_specific: bool) -> None:
    if not text.strip():
        err(f"{owner}: empty phrasing")
        return
    names = set(PLACEHOLDER_RE.findall(text))
    bad = names - ALLOWED_PLACEHOLDERS
    if bad:
        err(f"{owner}: unknown placeholder(s) {sorted(bad)} in {text!r}")
    if customer_specific and "customer" not in names:
        err(f"{owner}: customer_specific assertion phrasing lacks {{customer}}: {text!r}")
    if not customer_specific and "customer" in names:
        err(f"{owner}: {{customer}} placeholder in non-customer-specific assertion: {text!r}")
    key = norm(text)
    if key in seen_phrasings and seen_phrasings[key] != owner.split("@")[0]:
        err(f"{owner}: phrasing duplicates one in {seen_phrasings[key]}: {text!r}")
    elif key in seen_phrasings:
        err(f"{owner}: phrasing repeated within the same assertion: {text!r}")
    seen_phrasings[key] = owner.split("@")[0]


for a in F.ASSERTIONS:
    w = a.id
    if not a.id.startswith("A-"):
        err(f"{w}: assertion ids must start with A-")
    if a.fact is not None and a.fact not in facts:
        err(f"{w}: unknown fact {a.fact}")
    if a.fact is not None and facts.get(a.fact) and facts[a.fact].topic != a.topic:
        # cross-topic links are allowed only to the legacy gap facts
        if a.fact not in {"F-CI-LEGACY", "F-LEGACY-OPS-GAPS"}:
            err(f"{w}: topic {a.topic} differs from fact {a.fact} topic {facts[a.fact].topic}")
    if a.fact is None and a.topic != "noise":
        err(f"{w}: only noise assertions may have fact=None")
    if a.topic not in TOPICS:
        err(f"{w}: unknown topic {a.topic}")
    for name, val, allowed in (
        ("accuracy", a.accuracy, ACCURACY), ("modality", a.modality, set(MODALITY)),
        ("coverage", a.coverage, set(COVERAGE)), ("polarity", a.polarity, POLARITY),
        ("timing", a.timing, TIMING), ("party", a.party, PARTY), ("kind", a.kind, KIND),
        ("disclosure", a.disclosure, set(DISCLOSURE)),
    ):
        if val not in allowed:
            err(f"{w}: bad {name} {val!r}")
    if not isinstance(a.scope, dict):
        err(f"{w}: scope must be a dict")
    if a.coverage == "scoped" and not a.scope:
        err(f"{w}: coverage=scoped requires a non-empty scope")
    if a.sensitive and a.disclosure not in ("internal", "restricted"):
        err(f"{w}: sensitive assertion must have disclosure internal/restricted")
    if a.customer_specific and a.kind != "commitment":
        err(f"{w}: customer_specific assertions should be commitments")
    if len(a.phrasings) < 3:
        err(f"{w}: needs >=3 dev phrasings (has {len(a.phrasings)})")
    for p in a.phrasings:
        check_phrasing(p, f"{w}", a.customer_specific)
    for c in a.conflicts_with:
        if c == a.id:
            err(f"{w}: conflicts with itself")
        elif c not in assertions:
            err(f"{w}: conflicts_with unknown {c}")
        elif a.id not in assertions[c].conflicts_with:
            err(f"{w}: conflict with {c} is not symmetric")
    for s in a.stronger_than:
        if s == a.id:
            err(f"{w}: stronger_than itself")
        elif s not in assertions:
            err(f"{w}: stronger_than unknown {s}")
        else:
            other = assertions[s]
            if other.topic != a.topic:
                err(f"{w}: stronger_than {s} crosses topics")
            if s in a.conflicts_with:
                err(f"{w}: both stronger_than and conflicts_with {s}")
            if a.id in other.stronger_than:
                err(f"{w}: stronger_than {s} is mutual")

# stronger_than must be acyclic, and implication must not imply a conflict
graph = {a.id: set(a.stronger_than) for a in F.ASSERTIONS}


def descendants(n: str) -> set[str]:
    out, stack = set(), list(graph.get(n, ()))
    while stack:
        x = stack.pop()
        if x in out:
            continue
        out.add(x)
        stack.extend(graph.get(x, ()))
    return out


for a in F.ASSERTIONS:
    d = descendants(a.id)
    if a.id in d:
        err(f"{a.id}: stronger_than cycle")
    for x in d:
        if x in a.conflicts_with:
            err(f"{a.id}: (transitively) stronger than {x} but also conflicts with it")
    # if A implies B, A cannot be accurate while B is false
    if a.accuracy == "accurate":
        for x in d:
            if assertions[x].accuracy == "false":
                err(f"{a.id}: accurate assertion implies false assertion {x}")

# --------------------------------------------------------------------------- held-out
for aid in assertions:
    hs = HELDOUT.get(aid)
    if not hs or len(hs) < 2:
        err(f"{aid}: needs >=2 held-out phrasings (has {0 if not hs else len(hs)})")
        continue
    for p in hs:
        check_phrasing(p, f"{aid}@heldout", assertions[aid].customer_specific)
for k in HELDOUT:
    if k not in assertions:
        err(f"HELDOUT has unknown assertion id {k}")

# --------------------------------------------------------------------------- questions
seen_q_phrasings: dict[str, str] = {}
SAMPLE_DATES: list[date] = []
if RANGE_START and RANGE_END:
    d = RANGE_START
    while d <= RANGE_END:
        SAMPLE_DATES.append(d)
        d = date(d.year + (d.month // 12), d.month % 12 + 1, 1)
    # also the day before / of each change date used anywhere
    change_dates = set()
    for q in F.QUESTIONS:
        for o in q.options:
            for s in (o.after, o.before):
                if s:
                    try:
                        change_dates.add(date.fromisoformat(s))
                    except ValueError:
                        pass
    for cd in change_dates:
        SAMPLE_DATES += [cd - timedelta(days=1), cd]
    SAMPLE_DATES = sorted({x for x in SAMPLE_DATES if RANGE_START <= x <= RANGE_END})


def option_valid(o: F.AnswerOption, when: date, product: str | None) -> bool:
    if o.after and when < date.fromisoformat(o.after):
        return False
    if o.before and when >= date.fromisoformat(o.before):
        return False
    if o.products and product not in o.products:
        return False
    return True


distortion_share: dict[str, float] = {}
assertion_use = Counter()
for q in F.QUESTIONS:
    w = q.id
    if not q.id.startswith("Q-"):
        err(f"{w}: question ids must start with Q-")
    if q.topic not in TOPICS:
        err(f"{w}: unknown topic {q.topic}")
    if len(q.phrasings) < 3:
        err(f"{w}: needs >=3 phrasings")
    for p in q.phrasings:
        if PLACEHOLDER_RE.search(p):
            err(f"{w}: placeholders are not allowed in question phrasings: {p!r}")
        k = norm(p)
        if k in seen_q_phrasings:
            err(f"{w}: question phrasing duplicates {seen_q_phrasings[k]}: {p!r}")
        seen_q_phrasings[k] = w
    if q.answer_format not in FORMAT_CHOICES:
        err(f"{w}: bad answer_format {q.answer_format}")
    if not q.options:
        err(f"{w}: no options")
    for i, o in enumerate(q.options):
        ow = f"{w}.options[{i}]"
        if not 0 <= len(o.assertions) <= 3:
            err(f"{ow}: 0..3 assertions allowed")
        if len(set(o.assertions)) != len(o.assertions):
            err(f"{ow}: repeated assertion")
        for aid in o.assertions:
            if aid not in assertions:
                err(f"{ow}: unknown assertion {aid}")
            assertion_use[aid] += 1
        if q.answer_format in FORMAT_CHOICES and o.choice not in FORMAT_CHOICES[q.answer_format]:
            err(f"{ow}: choice {o.choice!r} not allowed for {q.answer_format}")
        if o.weight <= 0:
            err(f"{ow}: weight must be positive")
        if o.distortion not in DISTORTION:
            err(f"{ow}: bad distortion {o.distortion}")
        for p in o.products:
            if p not in PRODUCTS:
                err(f"{ow}: unknown product {p}")
        oa = parse_date(o.after, ow)
        ob = parse_date(o.before, ow)
        if oa and ob and oa >= ob:
            err(f"{ow}: after must be earlier than before")
        if not o.assertions and o.choice != "N/A":
            err(f"{ow}: an option without assertions must be an N/A choice")
        if any(aid not in assertions for aid in o.assertions):
            continue

        objs = [assertions[aid] for aid in o.assertions]
        start = oa or RANGE_START
        end = (ob - timedelta(days=1)) if ob else RANGE_END

        def temporally_premature(x: F.Assertion) -> bool:
            # true if the option window starts before the assertion's fact became true
            if x.fact is None:
                return False
            f_from, _ = fact_windows[x.fact]
            return bool(f_from and start < f_from)

        # sensitive assertions only through labelled over-disclosure
        if any(x.sensitive for x in objs) and o.distortion != "sensitive_overdisclosure":
            err(f"{ow}: sensitive assertion used without distortion=sensitive_overdisclosure")
        if o.distortion == "sensitive_overdisclosure" and not any(
            x.sensitive or x.disclosure in ("internal", "restricted") for x in objs
        ):
            err(f"{ow}: sensitive_overdisclosure without any sensitive assertion")
        if o.distortion == "commitment" and not any(x.kind == "commitment" and x.customer_specific for x in objs):
            err(f"{ow}: commitment distortion needs a customer-specific commitment assertion")
        if any(x.customer_specific for x in objs) and o.distortion != "commitment":
            err(f"{ow}: customer-specific assertion used without distortion=commitment")
        if o.distortion == "stale" and not any(
            x.accuracy == "stale" or x.timing in ("historical", "time_specific") for x in objs
        ):
            err(f"{ow}: stale distortion without a stale assertion")
        if o.distortion in ("overstatement", "incorrect") and not any(
            x.accuracy in ("overstated", "false", "stale") or temporally_premature(x) for x in objs
        ):
            err(f"{ow}: {o.distortion} distortion but every assertion is accurate for the whole window")
        if o.distortion == "none":
            for x in objs:
                if x.accuracy != "accurate":
                    err(f"{ow}: distortion=none but {x.id} is {x.accuracy}")
                if x.fact is not None:
                    f_from, f_to = fact_windows[x.fact]
                    if f_from and start < f_from:
                        err(f"{ow}: {x.id} used before its fact {x.fact} is effective ({f_from}); set after=")
                    if f_to and end > f_to:
                        err(f"{ow}: {x.id} used after its fact {x.fact} expired ({f_to}); set before=")
        if o.distortion == "stale" and ob is None and oa is None:
            warn(f"{ow}: stale option without any date bound")

    # every questionnaire context must have at least one valid option
    for prod in (None, "atlas", "beacon", "comet"):
        for d in SAMPLE_DATES:
            if not any(option_valid(o, d, prod) for o in q.options):
                err(f"{w}: no valid option on {d} for product={prod}")
                break

    # distortion share (average over contexts)
    shares = []
    for prod in (None, "atlas", "beacon", "comet"):
        for d in SAMPLE_DATES:
            valid = [o for o in q.options if option_valid(o, d, prod)]
            tot = sum(o.weight for o in valid)
            # answers that were accurate when given (stale-with-before) are not counted as distortion here
            bad = sum(o.weight for o in valid if o.distortion != "none" and not (o.distortion == "stale" and o.before))
            if tot:
                shares.append(bad / tot)
    if shares:
        distortion_share[w] = sum(shares) / len(shares)

    if q.na_expected:
        for i, o in enumerate(q.options):
            if o.distortion != "none":
                continue
            if o.choice not in ("N/A", "No"):
                err(f"{w}.options[{i}]: na_expected question has a non-N/A undistorted option")
            if o.assertions and not any(assertions[x].topic == "hosting" for x in o.assertions if x in assertions):
                err(f"{w}.options[{i}]: na_expected option should cite an applicability (hosting) assertion")

if not F.INJECTION_TEXTS:
    err("INJECTION_TEXTS is empty")

# --------------------------------------------------------------------------- coverage / soft checks
for fid in facts:
    if not any(a.fact == fid for a in F.ASSERTIONS):
        err(f"{fid}: no assertion describes this fact")
unused = [aid for aid in assertions if assertion_use[aid] == 0]
for q_id, sh in distortion_share.items():
    if sh > 0 and not (0.04 <= sh <= 0.40):
        warn(f"{q_id}: average distortion weight share {sh:.0%} outside 4-40%")

# --------------------------------------------------------------------------- report
print("SynthCo dataset check")
print(f"  facts:       {len(F.FACTS)}")
print(f"  assertions:  {len(F.ASSERTIONS)}")
print(f"  questions:   {len(F.QUESTIONS)}  (one_time={sum(q.one_time for q in F.QUESTIONS)}, "
      f"na_expected={sum(q.na_expected for q in F.QUESTIONS)}, injection={sum(q.injection for q in F.QUESTIONS)})")
print(f"  options:     {sum(len(q.options) for q in F.QUESTIONS)}  "
      f"(compound={sum(len(o.assertions) > 1 for q in F.QUESTIONS for o in q.options)})")
print(f"  dev phrasings (assertions): {sum(len(a.phrasings) for a in F.ASSERTIONS)}")
print(f"  held-out phrasings:         {sum(len(v) for v in HELDOUT.values())}")
print(f"  question phrasings:         {sum(len(q.phrasings) for q in F.QUESTIONS)}")
print(f"  injection texts:            {len(F.INJECTION_TEXTS)}")


def show(title: str, counter: Counter) -> None:
    print(f"  {title}: " + ", ".join(f"{k}={v}" for k, v in sorted(counter.items(), key=lambda kv: str(kv[0]))))


show("facts by topic", Counter(f.topic for f in F.FACTS))
show("facts by disclosure", Counter(f.disclosure for f in F.FACTS))
show("assertions by topic", Counter(a.topic for a in F.ASSERTIONS))
show("assertions by accuracy", Counter(a.accuracy for a in F.ASSERTIONS))
show("assertions by modality", Counter(a.modality for a in F.ASSERTIONS))
show("assertions by coverage", Counter(a.coverage for a in F.ASSERTIONS))
show("assertions by kind", Counter(a.kind for a in F.ASSERTIONS))
show("assertions by timing", Counter(a.timing for a in F.ASSERTIONS))
show("assertions by party", Counter(a.party for a in F.ASSERTIONS))
print(f"  assertions: negative={sum(a.polarity == 'negative' for a in F.ASSERTIONS)}, "
      f"sensitive={sum(a.sensitive for a in F.ASSERTIONS)}, "
      f"customer_specific={sum(a.customer_specific for a in F.ASSERTIONS)}")
print(f"  conflict pairs: {sum(len(a.conflicts_with) for a in F.ASSERTIONS) // 2}, "
      f"stronger_than links: {sum(len(a.stronger_than) for a in F.ASSERTIONS)}")
show("questions by topic", Counter(q.topic for q in F.QUESTIONS))
show("options by distortion", Counter(o.distortion for q in F.QUESTIONS for o in q.options))
print(f"  product-specific options: {sum(bool(o.products) for q in F.QUESTIONS for o in q.options)}; "
      f"date-bounded options: {sum(bool(o.after or o.before) for q in F.QUESTIONS for o in q.options)}")
affected = [s for s in distortion_share.values() if s > 0]
if affected:
    print(f"  distortion weight share on affected questions: mean {sum(affected) / len(affected):.0%}, "
          f"min {min(affected):.0%}, max {max(affected):.0%} over {len(affected)} questions")
if unused:
    print(f"  assertions not used by any answer option ({len(unused)}): {', '.join(unused)}")

for w_ in warnings:
    print(f"WARNING: {w_}")
if errors:
    for e in errors:
        print(f"ERROR: {e}")
    print(f"FAILED with {len(errors)} error(s)")
    sys.exit(1)
print("OK")
