"""Wordings with gold labels, in the shape the product gives the consolidation step."""

from __future__ import annotations

import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in ("backend", "eval/m31", "eval/synthco"):
    sys.path.insert(0, str(ROOT / p))

import gold  # noqa: E402

from sqp.history.topics import KEPT_OUT  # noqa: E402
from sqp.normalization import engine, topics  # noqa: E402


@dataclass
class Corpus:
    gold: gold.GoldCorpus
    result: engine.Result
    wordings: list[topics.Wording]
    clusters: list[int]  # wording -> engine cluster
    labels: list[str | None]  # wording -> gold assertion
    claims: list[set[str]]  # wording -> every gold assertion it states (a sentence can state two facts)


def prepare(c: gold.GoldCorpus) -> Corpus:
    """Group exact wordings as the product does, leaving out restricted ones (never sent to a model)."""
    r = engine.run(c.records, engine.Config(mode="exact"))
    ws, ids = topics.from_result(r, {x.id: x.question for x in c.records}, KEPT_OUT)
    labels: list[str | None] = []
    for i in ids:
        seen = Counter(g for k in r.clusters[i].claims if (g := c.gold_of(r.claims[k])))
        labels.append(seen.most_common(1)[0][0] if seen else None)
    also = getattr(c, "also", {})  # first claim of a sentence with two facts -> sentence -> all of them
    claims = []
    for i, label in zip(ids, labels, strict=True):
        found = {label} if label else set()
        for k in r.clusters[i].claims:
            for text, _ in c.sentences.get(r.claims[k].record, ()):
                if text in also and label in also[text]:
                    found |= set(also[text])
        claims.append(found)
    return Corpus(c, r, ws, ids, labels, claims)
