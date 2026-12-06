"""Gold corpora for the M3.1 comparison: one shape for SynthCo and for the sealed holdout2.

A corpus is the extracted records (what the engine sees) plus, per record, the gold sentences
and their assertion ids, the assertion metadata, and labelled relations between assertions.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "eval" / "synthco"))

from sqp.normalization import engine  # noqa: E402

# Gold relation labels (holdout2 vocabulary; SynthCo is mapped onto it).
CONTRADICTORY = "contradictory"
STRONGER = "stronger"  # stored as (stronger, weaker)
DIFFERENT_SCOPE = "different_scope"
HISTORICAL = "historical_change"
COMPLEMENTARY = "complementary"
POTENTIAL = "potential_conflict"
UNRELATED = "unrelated"
EQUIVALENT = "equivalent"

_W = re.compile(r"[a-z0-9]+")


def words(s: str) -> set[str]:
    return set(_W.findall(s.lower()))


@dataclass(frozen=True)
class AssertionInfo:
    id: str
    accuracy: str  # accurate | overstated | understated | stale | false | unknown
    restricted: bool
    fact: str | None = None
    polarity: str | None = None


@dataclass
class GoldCorpus:
    name: str
    records: list[engine.Record]
    sentences: dict[str, list[tuple[str, str | None]]]  # record id -> [(text, assertion or None=injection)]
    assertions: dict[str, AssertionInfo]
    relations: dict[frozenset, tuple[str, str | None]] = field(default_factory=dict)  # pair -> (label, stronger id)
    config: engine.Config = field(default_factory=engine.Config)
    material_fn: object = None  # callable(set[str]) -> bool

    def relation(self, x: str, y: str) -> str:
        if x == y:
            return EQUIVALENT
        r = self.relations.get(frozenset((x, y)))
        return r[0] if r else UNRELATED

    def stronger(self, x: str, y: str) -> bool:
        r = self.relations.get(frozenset((x, y)))
        return bool(r and r[0] == STRONGER and r[1] == x)

    def material(self, ids: set[str]) -> bool:
        if self.material_fn is not None:
            return self.material_fn(ids)  # type: ignore[operator]
        return len(ids) > 1

    def gold_of(self, claim: engine.Claim) -> str | None:
        """Assertion id for an engine claim (same rule as M3's evaluate.gold_of), or None."""
        if claim.derived:
            return None
        sents = self.sentences.get(claim.record) or []
        cw = words(claim.text)
        best, score = None, 0.0
        for text, a in sents:
            sw = words(text)
            sc = len(cw & sw) / max(1, len(cw | sw))
            if sc > score:
                best, score = (text, a), sc
        if best is None or score < 0.2 or best[1] is None:
            return None
        return best[1]


# --- SynthCo ---------------------------------------------------------------------------------------


def synthco(pool: str, profile: str = "q100", seed: int = 1) -> GoldCorpus:
    import evaluate as EV  # eval/synthco/evaluate.py
    import facts as F
    import generator as G

    c = G.generate(profile, seed, pool)
    recs, rows = EV.records(c)
    sentences = {rid: [(s.text, s.assertion) for s in r.sentences] for rid, r in rows.items()}
    A = {a.id: a for a in F.ASSERTIONS}
    info = {
        a.id: AssertionInfo(a.id, a.accuracy, bool(a.sensitive or a.customer_specific), a.fact, a.polarity)
        for a in F.ASSERTIONS
    }
    rel: dict[frozenset, tuple[str, str | None]] = {}
    for a in F.ASSERTIONS:
        for b in a.conflicts_with:
            rel[frozenset((a.id, b))] = (CONTRADICTORY, None)
    for a in F.ASSERTIONS:
        for b in a.stronger_than:
            rel.setdefault(frozenset((a.id, b)), (STRONGER, a.id))
    # Derived (not authored as such): same fact, otherwise unrelated, differing scope or timing.
    by_fact: dict[str, list] = {}
    for a in F.ASSERTIONS:
        if a.fact:
            by_fact.setdefault(a.fact, []).append(a)
    for group in by_fact.values():
        for i, x in enumerate(group):
            for y in group[i + 1 :]:
                k = frozenset((x.id, y.id))
                if k in rel:
                    continue
                if x.timing != y.timing and "historical" in (x.timing, y.timing):
                    rel[k] = (HISTORICAL, None)
                elif x.scope != y.scope and x.accuracy == y.accuracy == "accurate":
                    rel[k] = (DIFFERENT_SCOPE, None)
    return GoldCorpus(
        name=f"synthco-{pool}-{profile}",
        records=recs,
        sentences=sentences,
        assertions=info,
        relations=rel,
        config=EV.config("exact"),
        material_fn=lambda ids: EV._material(set(i for i in ids if i in A)),
    )


# --- holdout2 --------------------------------------------------------------------------------------


def holdout2(path: Path | None = None) -> GoldCorpus:
    d = path or ROOT / "eval" / "holdout2"
    corpus = json.loads((d / "corpus.json").read_text())
    alist = json.loads((d / "assertions.json").read_text())
    rlist = json.loads((d / "relations.json").read_text())
    info = {
        a["id"]: AssertionInfo(a["id"], a.get("accuracy") or "unknown", bool(a.get("restricted")))
        for a in alist
    }
    rel: dict[frozenset, tuple[str, str | None]] = {}
    for r in rlist:
        k = frozenset((r["a"], r["b"]))
        if len(k) != 2:
            continue
        rel[k] = (r["relation"], r["a"] if r["relation"] == STRONGER else None)
    recs, sentences, customers = [], {}, set()
    for q in corpus["questionnaires"]:
        day = date.fromisoformat(q["answered_on"]) if q.get("answered_on") else None
        if q.get("customer"):
            customers.add(q["customer"])
        for n, row in enumerate(q["rows"], 1):
            rid = row.get("row_id") or f"{q['id']}#{n}"
            sents = [(s["text"], None if s["assertion"] == "INJECTION" else s["assertion"]) for s in row["sentences"]]
            recs.append(
                engine.Record(
                    id=rid,
                    questionnaire=q["id"],
                    question=row["question"],
                    answer=" ".join(t for t, _ in sents),
                    choice=row.get("choice"),
                    answered_on=day,
                    customer=q.get("customer"),
                    location=f"{q['id']} row {n}",
                )
            )
            sentences[rid] = sents
    cfg = engine.Config(
        mode="exact",
        self_names=(corpus.get("vendor") or "",) if corpus.get("vendor") else (),
        sensitive_terms=(),
        commitment_terms=tuple(sorted(customers)),
    )
    return GoldCorpus("holdout2", recs, sentences, info, rel, cfg)


def load(name: str) -> GoldCorpus:
    if name == "dev":
        return synthco("dev")
    if name == "regression":
        return synthco("heldout")
    if name == "holdout2":
        return holdout2()
    if name.startswith("small-"):
        return synthco(name.split("-", 1)[1], profile="small")
    raise SystemExit(f"unknown dataset {name}")
