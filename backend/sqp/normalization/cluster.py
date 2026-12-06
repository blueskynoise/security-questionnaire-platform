"""Bounded clustering primitives: leader clustering over an inverted index, and candidate pair search.

Nothing here compares every item with every other. Candidates come from shared tokens, and a token
shared by more than `max_posting` items is skipped for candidate generation (it still counts in the
similarity score). How many tokens were skipped is reported, so a reviewer can see the bound acting.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass, field


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 1.0
    inter = len(a & b)
    return inter / (len(a) + len(b) - inter) if inter else 0.0


@dataclass
class Bounds:
    comparisons: int = 0
    skipped_tokens: set[str] = field(default_factory=set)


def leader_cluster(
    items: Sequence[tuple[Hashable, frozenset[str]]],
    threshold: float,
    *,
    max_posting: int = 2000,
    bounds: Bounds | None = None,
) -> list[list[int]]:
    """Group items (in the given order) under the first leader they resemble enough.

    Each item joins the most similar existing leader whose Jaccard similarity is at least `threshold`,
    or becomes a leader itself. Order decides leaders, so callers sort deterministically first. Returns
    lists of item indexes, the leader first.
    """
    b = bounds if bounds is not None else Bounds()
    leaders: list[int] = []
    groups: list[list[int]] = []
    postings: dict[str, list[int]] = defaultdict(list)  # token -> leader group indexes
    for i, (_, toks) in enumerate(items):
        best, best_sim = -1, 0.0
        seen: set[int] = set()
        for t in toks:
            plist = postings.get(t)
            if not plist:
                continue
            if len(plist) > max_posting:
                b.skipped_tokens.add(t)
                continue
            for g in plist:
                if g in seen:
                    continue
                seen.add(g)
                b.comparisons += 1
                sim = jaccard(toks, items[leaders[g]][1])
                if sim >= threshold and (sim > best_sim or (sim == best_sim and g < best)):
                    best, best_sim = g, sim
        if best >= 0:
            groups[best].append(i)
        else:
            g = len(leaders)
            leaders.append(i)
            groups.append([i])
            for t in toks:
                postings[t].append(g)
    return groups


def candidate_pairs(
    sets: Sequence[frozenset[str]],
    min_similarity: float,
    *,
    max_posting: int = 2000,
    bounds: Bounds | None = None,
) -> Iterable[tuple[int, int, float]]:
    """Yield (i, j, similarity) for i < j sharing a token, with Jaccard similarity >= min_similarity."""
    b = bounds if bounds is not None else Bounds()
    postings: dict[str, list[int]] = defaultdict(list)
    for i, s in enumerate(sets):
        for t in s:
            postings[t].append(i)
    for i, s in enumerate(sets):
        seen: set[int] = set()
        for t in s:
            plist = postings[t]
            if len(plist) > max_posting:
                b.skipped_tokens.add(t)
                continue
            for j in plist:
                if j <= i or j in seen:
                    continue
                seen.add(j)
                b.comparisons += 1
                sim = jaccard(s, sets[j])
                if sim >= min_similarity:
                    yield i, j, sim


class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)

    def groups(self) -> list[list[int]]:
        out: dict[int, list[int]] = defaultdict(list)
        for i in range(len(self.parent)):
            out[self.find(i)].append(i)
        return sorted(out.values(), key=lambda g: g[0])
