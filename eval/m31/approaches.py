"""Approaches A-D over the same extracted claims (see docs/evidence/m3.1/design.md §1).

Every approach yields an Outcome: nodes (sets of claims that relations are stated between), a
grouping of nodes into proposed consolidations, adjudicated relation edges, and the candidate
pairs it nominated. Nothing here approves anything.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from gold import GoldCorpus
from sqp.normalization import engine
from sqp.normalization.cluster import candidate_pairs, jaccard
from sqp.normalization.engine import _RESTRICT_FLAGS, classify

EQ, STR, CON, POT, SCOPE, COMP, UNREL, IND = (
    "Equivalent",
    "Stronger",
    "Contradictory",
    "Potential conflict",
    "Different scope",
    "Complementary",
    "Unrelated",
    "Indeterminate",
)
VOCAB = (EQ, STR, "Weaker", CON, POT, SCOPE, COMP, UNREL, IND)


@dataclass(frozen=True)
class Edge:
    label: str  # one of VOCAB (Weaker is normalised to Stronger with the direction in `stronger`)
    stronger: int | None = None  # node index of the stronger side
    detail: str = ""
    source: str = "rule"  # rule | model | invalid_model_output | cap


@dataclass
class Outcome:
    approach: str
    base: engine.Result
    nodes: list[list[int]]
    node_text: list[str]
    node_restricted: list[bool]
    group_of: list[int]
    edges: dict[tuple[int, int], Edge]
    nominated: set[tuple[int, int]] | None
    ambiguous: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    seconds: float = 0.0
    params: dict = field(default_factory=dict)


_KIND = {
    "contradiction": CON,
    "value_conflict": CON,
    "overstatement": STR,
    "stronger_weaker": STR,
    "outdated": SCOPE,  # different period: not a contradiction (M3.1 brief §5)
    "scope_variant": SCOPE,
}


def _label(kind: str, detail: str) -> str:
    # "overstatement" covers two engine cases: a universal positive against a negative exception (the
    # two cannot both hold: Contradictory) and a universal against a limited positive (Stronger).
    if kind == "overstatement" and detail.startswith("A universal statement and an exception"):
        return CON
    return _KIND[kind]


def _rule_edge(fa, fb, i: int, j: int) -> Edge:
    kind, detail, stronger = classify(fa, fb)
    s = None if stronger is None else (i if stronger == 0 else j)
    return Edge(_label(kind, detail), s, f"{kind}: {detail}")


def _restricted(f) -> bool:
    return any(x in f.flags for x in _RESTRICT_FLAGS)


def _engine_outcome(name: str, gc: GoldCorpus, mode: str) -> Outcome:
    t0 = time.perf_counter()
    cfg = engine.Config(**{**gc.config.__dict__, "mode": mode})
    res = engine.run(gc.records, cfg)
    nodes = [list(c.claims) for c in res.clusters]
    edges = {}
    for x in res.conflicts:
        a, b = sorted((x.a, x.b))
        edges[(a, b)] = Edge(_label(x.kind, x.detail), x.stronger, f"{x.kind}: {x.detail}")
    nominated = None
    if mode == "exact":
        subjects = [c.features.subject for c in res.clusters]
        nominated = {(i, j) for i, j, _ in candidate_pairs(subjects, cfg.conflict_similarity, max_posting=cfg.max_posting)}
    return Outcome(
        name,
        res,
        nodes,
        [res.claims[n[0]].text for n in nodes],
        [_restricted(c.features) for c in res.clusters],
        list(range(len(nodes))),
        edges,
        nominated,
        seconds=time.perf_counter() - t0,
        params={"mode": mode},
    )


def approach_a(gc: GoldCorpus) -> Outcome:
    return _engine_outcome("A_exact", gc, "exact")


def approach_b(gc: GoldCorpus) -> Outcome:
    return _engine_outcome("B_scope_aware", gc, "scope_aware")


# --- C and D: semantic discovery, adjudication, clique consolidation ---------------------------------

Adjudicate = Callable[[int, int], Edge]


@dataclass
class Discovery:
    k: int = 10
    floor: float = 0.80
    lexical: float = 0.4  # also nominate A's lexical candidates (subject Jaccard)
    anchors: int = 6


def discover(base: engine.Result, d: Discovery) -> tuple[set[tuple[int, int]], dict[tuple[int, int], float]]:
    from embed import embed, neighbours

    texts = [base.claims[c.claims[0]].text for c in base.clusters]
    vecs = embed(texts)
    sem = {(i, j): s for i, j, s in neighbours(vecs, d.k, d.floor)}
    lex = {(i, j) for i, j, _ in candidate_pairs([c.features.subject for c in base.clusters], d.lexical)}
    return set(sem) | lex, sem


def consolidate(
    base: engine.Result, nominated: set[tuple[int, int]], adjudicate: Adjudicate, anchors: int
) -> tuple[list[int], dict[tuple[int, int], Edge], list[dict]]:
    """Clique rule: join a group only if Equivalent with every anchor (first `anchors` members)."""
    clusters = base.clusters
    n = len(clusters)
    edges: dict[tuple[int, int], Edge] = {}

    def adj(i: int, j: int) -> Edge:
        a, b = (i, j) if i < j else (j, i)
        if (a, b) not in edges:
            edges[(a, b)] = adjudicate(a, b)
        return edges[(a, b)]

    # Adjudicate every nominated pair once (this is where relations come from).
    if hasattr(adjudicate, "prefetch"):
        adjudicate.prefetch(sorted(nominated))
    for a, b in sorted(nominated):
        adj(a, b)

    restricted = [_restricted(c.features) for c in clusters]
    eq_nb: dict[int, list[int]] = {}
    for (a, b), e in edges.items():
        if e.label == EQ and not restricted[a] and not restricted[b]:
            eq_nb.setdefault(a, []).append(b)
            eq_nb.setdefault(b, []).append(a)
    if hasattr(adjudicate, "phase"):
        adjudicate.phase = "anchor"  # accounting: later calls are clique anchor checks
    order = sorted(range(n), key=lambda i: (-clusters[i].occurrences, i))
    rank = {c: r for r, c in enumerate(order)}
    group_of = [-1] * n
    ambiguous: list[dict] = []
    gid = 0
    for i in order:
        if group_of[i] != -1:
            continue
        members = [i]
        group_of[i] = gid
        for c in sorted(eq_nb.get(i, []), key=lambda x: rank[x]):
            if group_of[c] != -1:
                continue
            checks = [adj(m, c) for m in members[:anchors]]
            if all(e.label == EQ for e in checks):
                members.append(c)
                group_of[c] = gid
            else:
                ambiguous.append(
                    {"candidate": c, "group_leader": i, "disagreeing": [m for m, e in zip(members, checks) if e.label != EQ]}
                )
        gid += 1
    return group_of, edges, ambiguous


def rule_adjudicator(base: engine.Result, equiv_subject: float, relation_subject: float) -> Adjudicate:
    cl = base.clusters

    def f(i: int, j: int) -> Edge:
        fa, fb = cl[i].features, cl[j].features
        sim = jaccard(fa.subject, fb.subject)
        if fa.key() == fb.key():
            return Edge(EQ if sim >= equiv_subject else UNREL, None, f"same feature key, subject {sim:.2f}")
        if sim < relation_subject:
            return Edge(UNREL, None, f"subject {sim:.2f}")
        return _rule_edge(fa, fb, i, j)

    return f


def _semantic(name: str, gc: GoldCorpus, d: Discovery, make_adj, params: dict) -> Outcome:
    t0 = time.perf_counter()
    base = engine.run(gc.records, engine.Config(**{**gc.config.__dict__, "mode": "exact"}))
    nominated, sem = discover(base, d)
    adjudicate, usage = make_adj(base)
    group_of, edges, ambiguous = consolidate(base, nominated, adjudicate, d.anchors)
    nodes = [list(c.claims) for c in base.clusters]
    out = Outcome(
        name,
        base,
        nodes,
        [base.claims[n[0]].text for n in nodes],
        [_restricted(c.features) for c in base.clusters],
        group_of,
        edges,
        nominated,
        ambiguous,
        usage() if callable(usage) else usage,
        time.perf_counter() - t0,
        params | {"k": d.k, "floor": d.floor, "lexical": d.lexical, "anchors": d.anchors,
                  "semantic_pairs": len(sem), "nominated_pairs": len(nominated)},
    )
    return out


def approach_c(gc: GoldCorpus, d: Discovery | None = None, equiv_subject: float = 0.34, relation_subject: float = 0.25) -> Outcome:
    d = d or Discovery()
    return _semantic(
        "C_semantic_rules",
        gc,
        d,
        lambda base: (rule_adjudicator(base, equiv_subject, relation_subject), {}),
        {"equiv_subject": equiv_subject, "relation_subject": relation_subject},
    )


def approach_d(gc: GoldCorpus, d: Discovery | None = None, **kw) -> Outcome:
    from llm import LLMAdjudicator

    d = d or Discovery()

    def make(base):
        llm = LLMAdjudicator(base, gc, fallback=rule_adjudicator(base, 0.34, 0.25), **kw)
        return llm, llm.usage

    return _semantic("D_semantic_llm", gc, d, make, kw)
