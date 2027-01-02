"""How often related wordings land in the same block, with and without the local embedding model."""

from __future__ import annotations

import sys
import time
from itertools import combinations

import corpus
import gold

from sqp.knowledge.embedding import OnnxEmbedder
from sqp.normalization import topics


def main(model: str) -> None:
    emb = OnnxEmbedder(model)
    for pool in ("dev",):
        c = corpus.prepare(gold.synthco(pool, "q50", 1))
        ws = c.wordings
        text = [w.text for w in ws]
        both = [f"{w.question} {w.text}" for w in ws]
        vs = {
            "words": topics.vectors(text),
            "words+q": topics.vectors(both),
            "emb": emb.embed(text),
            "emb+q": emb.embed(both),
            "emb mix": topics.unit(emb.embed(text) + 0.5 * emb.embed([w.question for w in ws])),
        }
        facts = [c.gold.assertions[a].fact if a else None for a in c.labels]
        print(pool, len(ws), "wordings")
        for name, v in vs.items():
            for size in (20, 30, 40):
                t = time.monotonic()
                bs = topics.blocks(v, [w.key for w in ws], size=size)
                where = {i: n for n, b in enumerate(bs) for i in b}
                same = [0, 0]
                fact = [0, 0]
                for i, j in combinations(range(len(ws)), 2):
                    if c.labels[i] and c.labels[i] == c.labels[j]:
                        same[1] += 1
                        same[0] += where[i] == where[j]
                    elif facts[i] and facts[i] == facts[j]:
                        fact[1] += 1
                        fact[0] += where[i] == where[j]
                print(
                    f"  {name:8} size {size}: {len(bs):3} blocks, same claim together {same[0] / same[1]:.3f} of {same[1]}, same fact {fact[0] / fact[1]:.3f} of {fact[1]}, {time.monotonic() - t:.2f}s"
                )


if __name__ == "__main__":
    main(sys.argv[1])
