"""Measure the consolidation step on synthetic history with known truth.

  python eval/x4/run.py step  <dir> --set dev      write the requests that still need an answer
  python eval/x4/run.py score <dir> --set dev      compare the topics with the gold labels

The requests are exactly what the product sends (same prompt, schema and item layout). No API is called:
fresh model sessions answer the files in <dir>/requests into <dir>/answers, and `step` is repeated until
nothing is missing (topics split over two blocks are read again together). Gold labels never leave this
process. `--rules` scores the arrangement the product makes without any model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import corpus
import gold

from sqp.ai.providers.anthropic import render_items
from sqp.knowledge.embedding import OnnxEmbedder
from sqp.library.prompts import ARRANGE
from sqp.normalization import differences, topics


# What each synthetic company calls itself. In the product this is the name of the workspace.
COMPANY = {
    "dev": "SynthCo",
    "heldout": "SynthCo",
    "holdout2": "Quillmoor Ledger Systems",
    "holdout3": "Brindlewick",
}


def load(name: str) -> corpus.Corpus:
    if name in ("dev", "heldout"):
        return corpus.prepare(gold.synthco(name, "q50", 1))
    if name == "holdout2":
        return corpus.prepare(gold.holdout2())
    sys.path.insert(0, str(corpus.ROOT / "eval" / "holdout3"))
    import holdout3  # type: ignore[import-not-found]

    return corpus.prepare(holdout3.corpus())


class Session:
    def __init__(self, root: Path, c: corpus.Corpus, model: str, rules: bool, company: str) -> None:
        self.root, self.c, self.rules = root, c, rules
        self.pending: list[str] = []
        self.read = 0
        for d in ("requests", "answers"):
            (root / d).mkdir(parents=True, exist_ok=True)
        ws = c.wordings
        self.names = differences.names((t for w in ws for t in (w.text, w.question)), own=(company,))
        self.embed = OnnxEmbedder(model).embed
        self.v = topics.unit(self.embed([w.about or w.text for w in ws]) + 0.5 * self.embed([w.question for w in ws]))

    def ask(self, ids: list[int]) -> topics.Judgement | None:
        if self.rules:
            return None
        items = topics.layout(self.c.wordings, ids)
        message = render_items([(k, "", t) for k, _, t in items], True)
        key = hashlib.sha256((ARRANGE.digest + message).encode()).hexdigest()[:12]
        self.read += 1
        answer = self.root / "answers" / f"{key}.json"
        if not answer.exists():
            (self.root / "requests" / f"{key}.md").write_text(
                f"=== SYSTEM ===\n{ARRANGE.text}\n=== OUTPUT SCHEMA ===\n{ARRANGE.schema}\n=== USER ===\n{message}\n"
            )
            self.pending.append(key)
            return None
        reply = json.loads(answer.read_text())
        return topics.check(reply, self.c.wordings, topics.numbering(items), self.names)

    def arrange(self) -> topics.Arrangement:
        return topics.arrange(
            self.c.wordings, self.v, lambda groups: [self.ask(g) for g in groups], embed=self.embed
        )


def recurrent(c: corpus.Corpus, t: topics.Topic) -> bool:
    claims = [
        c.result.claims[k]
        for s in t.statements
        for i in s.members
        for k in c.result.clusters[c.clusters[i]].claims
    ]
    return (
        len({(x.family, x.question_digest, x.digest) for x in claims}) >= 3
        and len({x.family for x in claims}) >= 2
    )


def score(c: corpus.Corpus, a: topics.Arrangement, show: int) -> dict:
    g, L, ws = c.gold, c.labels, c.wordings
    n: Counter[str] = Counter()
    bad: list[str] = []
    missed: dict[str, list[str]] = defaultdict(list)
    topic_of: dict[int, set[int]] = defaultdict(set)
    statement_of: dict[int, set[tuple[int, int]]] = defaultdict(set)
    homes: dict[str, set[int]] = defaultdict(set)
    for tn, t in enumerate(a.topics):
        keep = recurrent(c, t)
        n["topics"] += 1
        n["topics to decide"] += keep
        n[f"  {t.relation}"] += keep
        n["statements in them"] += keep * len(t.statements)
        for sn, s in enumerate(t.statements):
            labels = {L[i] for i in s.members if L[i]}
            stated = [c.claims[i] for i in s.members if c.claims[i]]
            for i in s.members:
                topic_of[i].add(tn)
                statement_of[i].add((tn, sn))
            for x in labels:
                homes[x].add(tn)
            if len(s.members) > 1:
                n["merges"] += 1
                if len(labels) > 1 and not set.intersection(*stated):
                    n["merges mixing gold claims"] += 1
                    kinds = {g.relation(x, y) for x, y in combinations(sorted(labels), 2)}
                    worst = next(
                        (
                            k
                            for k in (
                                gold.CONTRADICTORY,
                                gold.HISTORICAL,
                                gold.STRONGER,
                                gold.DIFFERENT_SCOPE,
                                gold.POTENTIAL,
                                gold.COMPLEMENTARY,
                                gold.UNRELATED,
                            )
                            if k in kinds
                        ),
                        "",
                    )
                    n[f"  mixing {worst}"] += 1
                    bad.append(
                        f"[{worst}] {s.text}\n" + "\n".join(f"      {L[i]}: {ws[i].text}" for i in s.members)
                    )
    present = sorted({x for x in L if x})
    where = {x: [i for i in range(len(ws)) if x in c.claims[i]] for x in present}
    for kind in (gold.CONTRADICTORY, gold.STRONGER, gold.DIFFERENT_SCOPE, gold.HISTORICAL, gold.POTENTIAL):
        for x, y in combinations(present, 2):
            if g.relation(x, y) != kind:
                continue
            n[f"pairs {kind}"] += 1
            tx = {t for i in where[x] for t in topic_of[i]}
            ty = {t for i in where[y] for t in topic_of[i]}
            together = {t for t in tx & ty if a.topics[t].relation != "single"}
            n[f"pairs {kind} side by side"] += bool(together)
            n[f"pairs {kind} called a conflict"] += any(
                a.topics[t].relation in ("conflict", "strength", "time") for t in together
            )
            if not together:
                missed[kind].append(f"{x}: {ws[where[x][0]].text}\n      {y}: {ws[where[y][0]].text}")
    for t in a.topics:
        if t.relation == "conflict" and recurrent(c, t):
            labels = {L[i] for s in t.statements for i in s.members if L[i]}
            kinds = {g.relation(x, y) for x, y in combinations(sorted(labels), 2)}
            n["conflict topics with a gold conflict"] += bool(
                kinds & {gold.CONTRADICTORY, gold.HISTORICAL, gold.STRONGER, gold.POTENTIAL}
            )
    n["gold claims present"] = len(present)
    n["gold claims in one topic"] = sum(len(homes[x]) == 1 for x in present)
    n["reworded statements"] = sum(s.reworded for t in a.topics for s in t.statements)
    n["set aside"] = len(a.set_aside)
    n["wordings"] = len(ws)
    print(f"blocks read {a.asked}, without an answer {a.unanswered}; corrections {dict(a.corrections)}")
    for k, x in n.items():
        print(f"{k}: {x}")
    print("set aside:", Counter(a.set_aside.values()))
    for title, rows in (
        ("Merges mixing gold claims", bad),
        ("Contradictions not side by side", missed[gold.CONTRADICTORY]),
        ("Changes over time not side by side", missed[gold.HISTORICAL]),
    ):
        print(f"\n## {title}")
        for r in rows[:show]:
            print("  -", r)
    return dict(n)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("step", "score"))
    ap.add_argument("dir", type=Path)
    ap.add_argument("--set", default="dev")
    ap.add_argument("--model", required=True, help="directory of the embedding model")
    ap.add_argument("--rules", action="store_true")
    ap.add_argument("--show", type=int, default=12)
    ap.add_argument("--json", type=Path)
    o = ap.parse_args()
    s = Session(o.dir, load(o.set), o.model, o.rules, COMPANY[o.set])
    made = s.arrange()
    if o.action == "step":
        chars = sum(len((o.dir / "requests" / f"{k}.md").read_text()) for k in s.pending)
        print(
            f"{len(s.c.wordings)} wordings, {s.read} requests, {len(s.pending)} waiting ({chars} characters)"
        )
        print("\n".join(s.pending))
    else:
        out = score(s.c, made, o.show)
        if o.json:
            o.json.write_text(json.dumps(out, indent=1) + "\n")
