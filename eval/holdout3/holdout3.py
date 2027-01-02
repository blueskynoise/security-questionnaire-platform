"""Builds past questionnaires from `corpus.json`, an independently written set of claims with known truth.

The corpus was written by a separate session that had seen neither the prompt nor the other evaluation
sets. It is for measuring a finished change, never for tuning one. The questionnaires are drawn from it
with a fixed seed: which customers asked which questions, in which words, and what was answered when.
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

import gold

from sqp.normalization import engine

QUESTIONNAIRES = 30
FIRST, LAST = date(2023, 2, 1), date(2026, 9, 30)


def corpus(seed: int = 3) -> gold.GoldCorpus:
    data = json.loads((Path(__file__).parent / "corpus.json").read_text())
    claims = {c["id"]: c for c in data["claims"]}
    rng = random.Random(seed)
    records, sentences = [], {}
    span = (LAST - FIRST).days
    for n in range(QUESTIONNAIRES):
        day = FIRST + timedelta(days=round(span * n / (QUESTIONNAIRES - 1)))
        customer = data["organization"]["customers"][n % len(data["organization"]["customers"])]
        for k, q in enumerate(data["questions"]):
            if rng.random() > 0.7:
                continue
            fits = [
                a
                for a in q["answers"]
                if not (a["after"] and day < _day(a["after"])) and not (a["before"] and day >= _day(a["before"]))
            ]
            if not fits:
                continue
            answer = rng.choices(fits, [a["weight"] for a in fits])[0]
            said: list[tuple[str, str | None]] = []
            for c in answer["claims"]:
                if c.startswith("compound:"):
                    both = data["compound"][int(c.split(":")[1])]
                    # One sentence, two claims: scored under the first, as the engine sees one wording.
                    said.append((both["text"], both["claims"][0]))
                else:
                    said.append((rng.choice(claims[c]["wordings"]), c))
            rid = f"H{n:02d}-{k:02d}"
            records.append(
                engine.Record(
                    id=rid,
                    questionnaire=f"H{n:02d}",
                    question=rng.choice(q["phrasings"]),
                    answer=" ".join(t for t, _ in said),
                    choice=answer["choice"],
                    answered_on=day,
                    customer=customer,
                    location=rid,
                )
            )
            sentences[rid] = said
    rel: dict[frozenset, tuple[str, str | None]] = {
        frozenset((r["a"], r["b"])): (r["kind"], r["stronger"]) for r in data["relations"]
    }
    out = gold.GoldCorpus(
        name="holdout3",
        records=records,
        sentences=sentences,
        assertions={
            c["id"]: gold.AssertionInfo(c["id"], c["accuracy"], c["restricted"]) for c in claims.values()
        },
        relations=rel,
    )
    out.also = {x["text"]: x["claims"] for x in data["compound"]}  # type: ignore[attr-defined]
    return out


def _day(value: str) -> date:
    return date.fromisoformat(value if len(value) == 10 else f"{value}-01"[:10])
