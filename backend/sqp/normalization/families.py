"""Questionnaire families: copies and revisions of one questionnaire (02 §5 step 2).

Two historical questionnaires are in one family when they come from the same customer (or both have no
known customer) and at least `overlap` of their (question, answer) pairs are identical after
canonicalization. Identical pair sets are copies; otherwise the later one is a revision. Recurrence
counts a family once, so a re-import or a lightly edited copy never makes a statement look more
demanded than it is.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from sqp.normalization.cluster import Bounds, UnionFind, candidate_pairs


@dataclass(frozen=True)
class Relation:
    a: str
    b: str
    kind: str  # copy | revision
    overlap: float


@dataclass(frozen=True)
class Families:
    family_of: Mapping[str, str]  # questionnaire -> family id (its earliest member)
    relations: tuple[Relation, ...]


def detect(
    pairs_by_questionnaire: Mapping[str, frozenset[str]],
    customer_of: Mapping[str, str | None],
    dated: Mapping[str, date | None],
    *,
    overlap: float = 0.9,
    max_posting: int = 2000,
    bounds: Bounds | None = None,
) -> Families:
    ids: Sequence[str] = sorted(pairs_by_questionnaire)
    sets = [pairs_by_questionnaire[q] for q in ids]
    uf = UnionFind(len(ids))
    relations: list[Relation] = []
    # Jaccard >= overlap is stricter than "overlap of the larger set", so search with a looser bound
    # and apply the real test below.
    for i, j, _ in candidate_pairs(sets, overlap / (2 - overlap), max_posting=max_posting, bounds=bounds):
        a, b = ids[i], ids[j]
        ca, cb = customer_of.get(a), customer_of.get(b)
        if (ca or None) != (cb or None):
            continue
        sa, sb = sets[i], sets[j]
        if not sa or not sb:
            continue
        ov = len(sa & sb) / max(len(sa), len(sb))
        if ov < overlap:
            continue
        uf.union(i, j)
        older, newer = sorted((a, b), key=lambda q: (dated.get(q) or date.min, q))
        relations.append(Relation(older, newer, "copy" if sa == sb else "revision", round(ov, 4)))
    family_of: dict[str, str] = {}
    for group in uf.groups():
        members = [ids[k] for k in group]
        root = min(members, key=lambda q: (dated.get(q) or date.max, q))
        for q in members:
            family_of[q] = root
    return Families(family_of, tuple(sorted(relations, key=lambda r: (r.a, r.b))))
