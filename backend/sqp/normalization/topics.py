"""Topics: recurring wordings arranged so that a person makes one decision per subject (X4).

Pure functions, shared by the rule-based analysis and by the AI-assisted one:

- `vectors` and `blocks` put related wordings next to each other, so a model sees them together and
  reads only what changed since the last time.
- `by_rules` arranges wordings without any model.
- `check` verifies what a model returned, against the wordings it was given. The model groups and
  words; it never decides what is true, and a grouping or wording the evidence contradicts is undone.

Nothing here approves anything. A topic is a question put to a person, with the evidence on each side.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from functools import reduce
from itertools import combinations
from operator import or_
from typing import Any

import numpy as np
from numpy.typing import NDArray

from sqp.normalization import differences, engine
from sqp.normalization.cluster import leader_cluster
from sqp.normalization.differences import Facts, Stance, measures, stance
from sqp.normalization.engine import classify
from sqp.normalization.features import MODALITY_RANK, Features, extract
from sqp.normalization.text import as_sentence, canonical, content_stems, nfkc, numberize

Vectors = NDArray[np.float32]

AREAS = (
    "access",
    "encryption",
    "data_protection",
    "privacy",
    "hosting",
    "network",
    "application_security",
    "vulnerability",
    "monitoring",
    "incident_response",
    "continuity",
    "people",
    "devices",
    "vendors",
    "compliance",
    "governance",
    "product",
    "other",
)
# How the statements of one topic relate. "similar" exists only without a model: the rules found different
# wordings and no difference in meaning, which is weaker than knowing they mean the same. So does
# "question": different things said in answer to one question, which may or may not all be true.
RELATIONS = ("single", "similar", "question", "conflict", "strength", "time", "scope")
MODEL_RELATIONS = ("single", "conflict", "strength", "time", "scope")
TIMES = ("current", "planned", "past", "dated")
SHARE = ("anyone", "nda", "internal", "unsure")
SET_ASIDE = ("one_customer", "internal_detail", "no_content", "unclear")

BLOCK_SIZE = 40
BLOCK_ROOM = 50  # a block may grow to this when later imports add wordings to it
MAX_TEXT = 600
MAX_TOGETHER = 8  # statements put into one decision only because they answer the same question


@dataclass(frozen=True)
class Wording:
    """One distinct sentence from past answers, whoever used it and however often."""

    key: str
    text: str
    question: str
    features: Features
    weight: int = 1  # questionnaires that used it
    choice: str | None = None  # "yes" or "no" when the answer was only a choice
    about: str = ""  # what it affirms or denies, used to find what belongs together


def from_result(
    result: engine.Result, questions: Mapping[str, str], without: frozenset[str]
) -> tuple[list[Wording], list[int]]:
    """The distinct wordings of an analysis (grouped by exact wording), and the cluster of each.

    Clusters with a flag in `without` are left out. A wording keeps the question of the first answer that
    used it: that stays the same when more questionnaires arrive, so what was read before is recognized."""
    ws, ids = [], []
    for c in result.clusters:
        if c.features.flags & without:
            continue
        first = result.claims[c.claims[0]]
        ws.append(
            Wording(
                key=c.digests[0],
                text=first.text,
                question=questions.get(first.record, ""),
                features=c.features,
                weight=c.questionnaires,
                choice=("no" if first.digest.endswith("|no") else "yes") if first.derived else None,
                about=first.about,
            )
        )
        ids.append(c.id)
    return ws, ids


@dataclass
class Statement:
    text: str
    members: list[int]
    scope: str = ""
    time: str = "current"
    share: str = "unsure"
    check: str = ""
    # What its past answers don't all say, in words for the person who decides.
    differs: list[str] = field(default_factory=list)
    # False when the text is taken from a past answer rather than written by a model.
    reworded: bool = False


@dataclass
class Topic:
    question: str
    area: str
    relation: str
    statements: list[Statement]
    decide: str = ""


@dataclass
class Judgement:
    topics: list[Topic] = field(default_factory=list)
    set_aside: dict[int, str] = field(default_factory=dict)
    corrections: Counter[str] = field(default_factory=Counter)


# --- Blocks -----------------------------------------------------------------------------------------


def vectors(texts: Sequence[str], dimensions: int = 1024) -> Vectors:
    """Word vectors for when no embedding model is installed: hashed word stems, rare ones weighing more."""
    stems = [content_stems(t) for t in texts]
    seen = Counter(s for row in stems for s in set(row))
    out = np.zeros((len(texts), dimensions), dtype=np.float32)
    for i, row in enumerate(stems):
        for s in row:
            h = int.from_bytes(hashlib.blake2b(s.encode(), digest_size=4).digest(), "big")
            out[i, h % dimensions] += float(np.log(1 + len(texts) / seen[s]))
    return unit(out)


def unit(m: Vectors) -> Vectors:
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12)


def _agglomerate(v: Vectors, size: int) -> list[list[int]]:
    """Merge the most similar groups first, never past `size`. Average similarity between groups."""
    groups: list[list[int]] = [[i] for i in range(len(v))]
    if len(v) <= size:
        return [list(range(len(v)))] if len(v) else []
    sim = (v @ v.T).astype(np.float32)
    total = sim.copy()  # summed similarity between groups
    count = np.ones(len(v), dtype=np.float32)
    mean = sim.copy()
    np.fill_diagonal(mean, -np.inf)
    while True:
        best = int(np.argmax(mean))
        i, j = divmod(best, len(v))
        if mean[i, j] == -np.inf:
            break
        if count[i] + count[j] > size:
            mean[i, j] = mean[j, i] = -np.inf
            continue
        groups[i] += groups[j]
        groups[j] = []
        total[i] += total[j]
        total[:, i] = total[i]
        count[i] += count[j]
        blocked = mean[i] == -np.inf
        mean[i] = total[i] / (count[i] * count)
        mean[i][blocked & (count + count[i] > size)] = -np.inf
        mean[j] = -np.inf
        mean[:, j] = -np.inf
        mean[i][[not g for g in groups]] = -np.inf
        mean[i, i] = -np.inf
        mean[:, i] = mean[i]
    return sorted((sorted(g) for g in groups if g), key=lambda g: g[0])


def blocks(
    v: Vectors,
    keys: Sequence[str],
    previous: Sequence[Sequence[str]] = (),
    *,
    size: int = BLOCK_SIZE,
    room: int = BLOCK_ROOM,
    chunk: int = 1500,
) -> list[list[int]]:
    """Divide wordings into groups of related ones.

    `previous` holds the keys of the last analysis, group by group. Those groups are kept, and a new
    wording joins the one holding its nearest relative when there is room. Only groups that changed have
    to be read again. What fits into one group is never divided."""
    if len(keys) <= size:
        return [list(range(len(keys)))] if keys else []
    index = {k: i for i, k in enumerate(keys)}
    out = [[index[k] for k in b if k in index] for b in previous]
    out = [b for b in out if b]
    placed = {i for b in out for i in b}
    fresh = [i for i in range(len(keys)) if i not in placed]
    if out and fresh:
        home = {i: n for n, b in enumerate(out) for i in b}
        old = sorted(home)
        near = v[fresh] @ v[old].T
        # "Related" depends on how the vectors were made: as alike as most known wordings are to theirs.
        among = v[old] @ v[old].T
        np.fill_diagonal(among, -1.0)
        related = min(0.75, float(np.quantile(among.max(axis=1), 0.25)))
        left = []
        for row, i in enumerate(fresh):
            j = int(np.argmax(near[row]))
            n = home[old[j]]
            if near[row, j] >= related and len(out[n]) < room:
                out[n].append(i)
            else:
                left.append(i)
        fresh = left
    for part in _halve(v, fresh, chunk):
        out += [[part[i] for i in g] for g in _agglomerate(v[part], size)]
    return [sorted(b) for b in out]


def _halve(v: Vectors, ids: list[int], most: int) -> list[list[int]]:
    """Split a long list along its widest direction, so grouping stays quick on a large history."""
    if len(ids) <= most:
        return [ids] if ids else []
    m = v[ids]
    a = m[int(np.argmin(m @ m.mean(axis=0)))]
    b = m[int(np.argmin(m @ a))]
    for _ in range(8):
        left = (m @ a) >= (m @ b)
        if left.all() or not left.any():
            break
        a, b = unit(np.stack([m[left].mean(axis=0), m[~left].mean(axis=0)]))
    order = np.argsort(m @ b - m @ a, kind="stable")
    half = len(ids) // 2
    return _halve(v, [ids[i] for i in order[:half]], most) + _halve(v, [ids[i] for i in order[half:]], most)


# --- The whole arrangement ---------------------------------------------------------------------------

Ask = Callable[[list[list[int]]], "list[Judgement | None]"]
# Two topics from different blocks are read again together when their wordings or their questions are
# this alike. The question is the better sign: it says what the topic is about, whatever the answers say.
SEAM_WORDINGS = 0.86
SEAM_QUESTION = 0.84


@dataclass
class Arrangement:
    topics: list[Topic]
    blocks: list[list[int]]
    set_aside: dict[int, str] = field(default_factory=dict)
    corrections: Counter[str] = field(default_factory=Counter)
    asked: int = 0
    unanswered: int = 0  # groups arranged by the rules because there was no usable result
    by_rules: set[int] = field(default_factory=set)  # topics (positions) no model has read


def arrange(
    ws: Sequence[Wording],
    v: Vectors,
    ask: Ask,
    previous: Sequence[Sequence[str]] = (),
    embed: Callable[[list[str]], Vectors] = vectors,
) -> Arrangement:
    """Arrange all wordings: `ask` about every block, then once more about topics that ended up in
    different blocks although they look alike. `ask` returns None where it has no answer, and the rules
    arrange that group. The same answers give the same result, so it can be repeated from stored ones."""
    parts = blocks(v, [w.key for w in ws], previous)
    out = Arrangement([], parts)
    origin: list[int] = []
    read: list[bool] = []

    def take(groups: list[list[int]], first: int) -> None:
        for n, (ids, j) in enumerate(zip(groups, ask(groups) if groups else [], strict=True), first):
            out.asked += 1
            known = j is not None
            if j is None:
                out.unanswered += 1
                j = Judgement(by_rules(ws, ids))
            out.topics += j.topics
            origin.extend([n] * len(j.topics))
            read.extend([known] * len(j.topics))
            out.set_aside.update(j.set_aside)
            out.corrections.update(j.corrections)

    take(parts, 0)
    joined = _seams(out.topics, origin, read, v, embed)
    if joined:
        again = {t for g in joined for t in g}
        together = [
            sorted({i for t in g for s in out.topics[t].statements for i in s.members}) for g in joined
        ]
        keep = [n for n in range(len(out.topics)) if n not in again]
        out.topics = [out.topics[n] for n in keep]
        read[:] = [read[n] for n in keep]
        take(together, len(parts))
    placed = {i for t in out.topics for s in t.statements for i in s.members}
    out.set_aside = {i: r for i, r in out.set_aside.items() if i not in placed}
    out.by_rules = {n for n, known in enumerate(read) if not known}
    return out


def _seams(
    topics: Sequence[Topic],
    origin: Sequence[int],
    read: Sequence[bool],
    v: Vectors,
    embed: Callable[[list[str]], Vectors],
) -> list[list[int]]:
    if len(set(origin)) < 2:
        return []
    members = [sorted({i for s in t.statements for i in s.members}) for t in topics]
    centre = unit(np.stack([v[m].mean(axis=0) for m in members]))
    asked = embed([t.question for t in topics])
    # How far past its own threshold each sign is, so the two can be compared.
    sim = np.triu(np.maximum(centre @ centre.T - SEAM_WORDINGS, asked @ asked.T - SEAM_QUESTION), 1)
    of: dict[int, set[int]] = {n: {n} for n in range(len(topics))}
    size = {n: len(m) for n, m in enumerate(members)}
    pairs = [(int(a), int(b)) for a, b in np.argwhere(sim > 0)]
    for a, b in sorted(pairs, key=lambda p: (-float(sim[p]), p)):
        # Topics the rules made are not read again: there was no answer for their block either.
        if origin[a] == origin[b] or of[a] is of[b] or not (read[a] and read[b]):
            continue
        both = of[a] | of[b]
        room = size[min(of[a])] + size[min(of[b])]
        if room > BLOCK_ROOM:
            continue
        size[min(both)] = room
        for n in both:
            of[n] = both
    groups = {tuple(sorted(g)) for g in of.values() if len(g) > 1}
    return [list(g) for g in sorted(groups)]


def layout(ws: Sequence[Wording], ids: Sequence[int]) -> list[tuple[str, int | None, str]]:
    """The items of one request: each question, then the wordings that answered it. The order depends on
    the wordings alone, so the same group always makes the same request."""
    by_question: dict[str, list[int]] = defaultdict(list)
    for i in sorted(ids, key=lambda i: (ws[i].question, ws[i].key)):
        by_question[ws[i].question].append(i)
    out: list[tuple[str, int | None, str]] = []
    for q, members in by_question.items():
        out.append(("question", None, q))
        for i in members:
            choice = ws[i].choice
            out.append(("derived", i, f"Answered only: {choice}.") if choice else ("excerpt", i, ws[i].text))
    return out


def numbering(items: Sequence[tuple[str, int | None, str]]) -> dict[int, int]:
    return {n: i for n, (_, i, _) in enumerate(items, 1) if i is not None}


# --- Without a model --------------------------------------------------------------------------------


def _usual_question(ws: Sequence[Wording], members: Sequence[int]) -> str:
    votes: Counter[str] = Counter()
    for i in members:
        votes[ws[i].question] += ws[i].weight
    return max(votes, key=lambda q: (votes[q], -len(q), q)) if votes else ""


def _relation(ws: Sequence[Wording], statements: Sequence[Statement]) -> str:
    if len(statements) < 2:
        return "single"
    kinds = set()
    for n, a in enumerate(statements):
        for b in statements[n + 1 :]:
            fa, fb = ws[a.members[0]].features, ws[b.members[0]].features
            if fa.key() != fb.key():
                kinds.add(classify(fa, fb)[0])
    if kinds & {"contradiction", "value_conflict"}:
        return "conflict"
    if "overstatement" in kinds:
        return "strength"
    if "outdated" in kinds:
        return "time"
    if "stronger_weaker" in kinds:
        return "strength"
    return "scope" if any(ws[s.members[0]].features.entities for s in statements) else "similar"


def by_rules(ws: Sequence[Wording], ids: Sequence[int] | None = None, similarity: float = 0.5) -> list[Topic]:
    """Arrange wordings by shared subject words, then by the question they answer: whoever decides one
    answer to a question should see the others, which may say the opposite in other words. Every wording
    stays a statement of its own: without a model, nothing here claims that two wordings mean the same."""
    chosen = sorted(
        range(len(ws)) if ids is None else ids, key=lambda i: (-ws[i].weight, ws[i].text, ws[i].key)
    )
    groups = leader_cluster([(ws[i].key, ws[i].features.subject) for i in chosen], similarity)
    topics: list[Topic] = []
    asked: dict[str, list[Topic]] = defaultdict(list)
    for g in groups:
        members = [chosen[k] for k in g]
        statements = [
            Statement(as_sentence(ws[i].text), [i], time=_time(ws[i].features), check=only_no([ws[i]]))
            for i in members
        ]
        t = Topic(_usual_question(ws, members), "other", _relation(ws, statements), statements)
        same = asked[canonical(t.question)] if t.question else []
        home = next((x for x in same if len(x.statements) + len(statements) <= MAX_TOGETHER), None)
        if home is None:
            topics.append(t)
            same.append(t)
        else:
            # Within a subject the wordings were compared. Across subjects nothing is known except that they
            # answer the same question, so whoever decides is told that they may not all be true.
            found = {home.relation, t.relation}
            home.relation = next((r for r in ("conflict", "strength", "time") if r in found), "question")
            home.statements += statements
    return topics


ONLY_NO = "Past answers only say \u201cNo\u201d here. Write out what that means before you use it."


def only_no(ws: Sequence[Wording]) -> str:
    """What to check on a statement whose past answers say nothing but "No"."""
    return ONLY_NO if all(w.choice == "no" for w in ws) else ""


def _time(f: Features) -> str:
    return {"planned": "planned", "historical": "past", "time_specific": "dated"}.get(f.timing, "current")


# --- Checking what a model returned ------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# What a customer name is replaced with before text leaves (`sqp.processing.identifiers`).
_STAND_IN = re.compile(r"\bCustomer-[0-9a-f]{8}\b")


def disagree(a: Wording, b: Wording) -> bool:
    """Whether the sentences themselves show that two claims differ: they state different quantities of
    the same kind, or say the opposite in nearly the same words. Anything subtler is left to the reader;
    "no system is left out" is not the opposite of "all systems are covered"."""
    ma, mb = measures(a.text), measures(b.text)
    if any(not ma[k] & mb[k] for k in ma.keys() & mb.keys()):
        return True
    fa, fb = a.features, b.features
    if fa.polarity == fb.polarity or not (fa.subject and fb.subject):
        return False
    return len(fa.subject & fb.subject) >= 0.7 * len(fa.subject | fb.subject)


# Words people use for one another when they say how long something is kept.
_SAME_WORD = {
    s: "keep"
    for w in ("keep", "kept", "retain", "retained", "retention", "store", "stored")
    for s in content_stems(w)
}


def clash(a: str, b: str, names: Collection[str] = ()) -> bool:
    """Whether two statements about the same thing can't both be true of the same product: the same words
    with another quantity, or with a denial. Whoever approves both is asked, whatever a model called them."""
    x, y = stance(a, names), stance(b, names)
    if x.names != y.names or x.time != y.time or x.people and y.people and not x.people & y.people:
        return False
    p, q = (frozenset(_SAME_WORD.get(w, w) for w in s.topic) for s in (x, y))
    if len(p & q) < max(0.5 * min(len(p), len(q)), 0.4 * len(p | q)):
        return False
    return differences.material(x, y) in ("quantity", "contradiction", "strength") or x.denies != y.denies


@dataclass(frozen=True)
class Reading:
    """The wordings a reply is checked against, and what each commits to."""

    ws: Sequence[Wording]
    names: frozenset[str]
    stances: dict[int, Stance]


def read(ws: Sequence[Wording], ids: Sequence[int], names: frozenset[str] | None = None) -> Reading:
    """`names` are the names these wordings may use (`differences.names`), found in them when not given."""
    if names is None:
        names = differences.names(t for i in ids for t in (ws[i].text, ws[i].question))
    return Reading(ws, names, {i: stance(ws[i].text, names) for i in ids})


def apart(
    r: Reading,
    a: int,
    b: int,
    elsewhere: Mapping[int, Facts] | None = None,
    carried: frozenset[str] = frozenset(),
) -> str | None:
    """Why two wordings can't be one statement, or None. `elsewhere` holds, per wording, what other
    statements say for it, and `carried` the names in the text proposed for both."""
    also = elsewhere or {}
    x, y = r.ws[a], r.ws[b]
    if disagree(x, y):
        return "contradiction"
    if x.choice and y.choice:
        return differences.rival(r.stances[a], r.stances[b]) if x.choice == y.choice == "yes" else None
    if x.choice or y.choice:
        answer, other = (a, b) if x.choice else (b, a)
        if r.ws[answer].choice == "no":
            return None if r.stances[other].denies or r.stances[other].hinders else "choice"
        return differences.exceeds(r.stances[answer], r.stances[other])
    return differences.material(
        r.stances[a], r.stances[b], also.get(a, Facts()), also.get(b, Facts()), carried
    )


def _said_for(elsewhere: Mapping[int, Facts] | None, i: int) -> frozenset[str]:
    return elsewhere[i].names if elsewhere and i in elsewhere else frozenset()


def _supported(
    text: str,
    r: Reading,
    members: Sequence[int],
    scope: str,
    elsewhere: Mapping[int, Facts] | None = None,
) -> str | None:
    """Why `text` may not stand for `members`, or None. It may say less than any of them, never more."""
    if _STAND_IN.search(text):
        return "customer"
    ws = [r.ws[i] for i in members]
    f = extract(text)
    here = stance(text, r.names)
    # A bare yes or no states nothing of its own; the sentences beside it do.
    spoken = [i for i in members if r.ws[i].choice is None] or list(members)
    each = [r.stances[i] for i in spoken]
    if any(differences.beyond(v, x.measures.get(k, set())) for k, v in here.measures.items() for x in each):
        return "new_number"
    if _numbers(text) - _numbers(" ".join(w.text for w in ws)):
        return "new_number"
    if any(disagree(Wording("", text, "", f), w) for w in ws):
        return "contradicts_source"
    if all(w.choice == "no" for w in ws) and not (here.denies or here.hinders):
        return "contradicts_source"
    if here.all and not all(x.all for x in each):
        return "broader"
    if here.only and not all(x.only for x in each):
        return "broader"
    if here.every_product and not any(x.every_product for x in each):
        return "broader"
    strongest = max(MODALITY_RANK.get(w.features.modality, 0) for w in ws)
    if f.modality in ("policy", "enforced", "verified") and MODALITY_RANK[f.modality] > strongest:
        return "stronger"
    if here.time == "now" and all(x.time in ("planned", "past") for x in each):
        return "time_dropped"
    low = f"{text} {scope}".lower()
    if any(e not in low for e in set.intersection(*(set(r.ws[i].features.entities) for i in spoken))):
        return "scope_dropped"
    # Where a sentence names none, its own words hold without a name. Any other says it of what it names.
    carried = stance(low, r.names).names
    named = [x.names - _said_for(elsewhere, i) for i, x in zip(spoken, each, strict=True)]
    if (
        all(named)
        and not carried
        or any(n and not carried <= x.names for n, x in zip(named, each, strict=True))
    ):
        return "scope_dropped"
    if all(x.limited for x in each) and not stance(f"{text} {scope}").limited:
        return "limit_dropped"
    # What another statement already says for a sentence isn't missing here.
    whole = [
        x
        for i, x in zip(spoken, each, strict=True)
        if not (elsewhere and elsewhere.get(i, Facts()) != Facts())
    ]
    return differences.misquotes(stance(f"{text} {scope}", r.names), whole) if whole else None


def _numbers(text: str) -> set[str]:
    return {
        n.replace(",", "")
        for n in _NUMBER.findall(differences.A_YEAR.sub("1 year", numberize(nfkc(text).lower())))
    }


def _fair_source(
    r: Reading, members: Sequence[int], scope: str = "", elsewhere: Mapping[int, Facts] | None = None
) -> str | None:
    """The most used wording that says no more than the others, if there is one."""
    ws = r.ws
    pool = [i for i in members if ws[i].choice is None] or list(members)
    pool.sort(key=lambda i: (-ws[i].weight, len(ws[i].text), ws[i].text))
    if len(pool) == 1:
        return ws[pool[0]].text
    return next(
        (ws[i].text for i in pool if _supported(ws[i].text, r, members, scope, elsewhere) is None), None
    )


def _usual_source(r: Reading, members: Sequence[int]) -> str:
    pool = [i for i in members if r.ws[i].choice is None] or list(members)
    return r.ws[min(pool, key=lambda i: (-r.ws[i].weight, len(r.ws[i].text), r.ws[i].text))].text


def _by_reach(r: Reading, members: Sequence[int]) -> list[list[int]]:
    """Wordings that say it of everything, or of nothing else, apart from those that don't."""
    groups: dict[tuple[bool, bool], list[int]] = {}
    for i in sorted(members, key=lambda i: r.ws[i].choice is not None):
        x = r.stances[i]
        key = (x.all, x.only)
        if r.ws[i].choice is not None and groups:
            key = next(iter(groups))
        groups.setdefault(key, []).append(i)
    return list(groups.values())


def _rows(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _string(value: Any, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _note(value: Any, limit: int) -> str:
    """Text shown beside a statement. One that names a stand-in for a customer means nothing to a reader."""
    text = _string(value, limit)
    return "" if _STAND_IN.search(text) else text


def _option(value: Any, allowed: Sequence[str], default: str) -> str:
    return value if value in allowed else default


def check(
    output: Any, ws: Sequence[Wording], numbers: Mapping[int, int], names: frozenset[str] | None = None
) -> Judgement | None:
    """Turn a model's output into topics over `ws`, undoing whatever the evidence does not allow.

    `numbers` maps the item numbers the model saw to wordings. Returns None when the output does not have
    the agreed shape at all. A wording the model left out is arranged by the rules instead: nothing the
    history contains disappears because a model overlooked it."""
    if not isinstance(output, Mapping) or not isinstance(output.get("topics"), list):
        return None
    j = Judgement()
    used: set[int] = set()
    r = read(ws, sorted(set(numbers.values())), names)
    others = _said(output["topics"], numbers, r.names)
    for t in output["topics"]:
        if not isinstance(t, Mapping):
            continue
        made: list[Statement] = []
        found: set[str] = set()  # how the parts of a merge that was undone relate
        for s in _rows(t.get("statements")):
            if not isinstance(s, Mapping) or not isinstance(s.get("from"), list):
                continue
            ids = list(dict.fromkeys(numbers[n] for n in s["from"] if type(n) is int and n in numbers))
            if len(ids) != len(s["from"]):
                j.corrections["unknown_item"] += 1
            if ids:
                made += _statement(s, ids, r, others(s, ids), j.corrections, found)
        made = _distinct(made)
        if not made:
            continue
        used.update(i for s in made for i in s.members)
        relation = _option(t.get("relation"), MODEL_RELATIONS, "single")
        if len(made) == 1:
            relation = "single"
        else:
            if relation == "single" and not found:
                relation = _relation(ws, made)
                relation = "strength" if relation == "similar" else relation
            if relation not in ("conflict", "strength", "time") and any(
                clash(a.text, b.text, r.names) for a, b in combinations(made, 2)
            ):
                j.corrections["relation_conflict"] += 1
                relation = "conflict"
            # What sets the parts of an undone merge apart may matter more than what the model saw.
            relation = next((x for x in MODEL_RELATIONS[1:] if x in found | {relation}), relation)
        members = [i for s in made for i in s.members]
        question = _note(t.get("question"), 200) or _usual_question(ws, members)
        j.topics.append(
            Topic(
                question,
                _option(t.get("area"), AREAS, "other"),
                relation,
                made,
                _note(t.get("decide"), 300) if len(made) > 1 or any(s.check for s in made) else "",
            )
        )
    for x in _rows(output.get("set_aside")):
        if isinstance(x, Mapping) and isinstance(x.get("items"), list):
            for n in x["items"]:
                i = numbers.get(n) if type(n) is int else None
                if i is not None and i not in used:
                    j.set_aside[i] = _option(x.get("reason"), SET_ASIDE, "unclear")
    missed = [i for i in numbers.values() if i not in used and i not in j.set_aside]
    if missed:
        j.corrections["left_out"] += len(missed)
        j.topics += by_rules(ws, missed)
    return j


def _said(
    rows: Sequence[Any], numbers: Mapping[int, int], names: frozenset[str]
) -> Callable[[Any, Sequence[int]], dict[int, Facts]]:
    """For a statement of a reply: what the reply's other statements say for each of its wordings."""
    uses: dict[int, list[tuple[int, Facts]]] = defaultdict(list)
    for t in rows:
        for s in _rows(t.get("statements")) if isinstance(t, Mapping) else []:
            if isinstance(s, Mapping):
                said = stance(f"{_string(s.get('text'), MAX_TEXT)} {_note(s.get('scope'), 120)}", names)
                for n in {n for n in _rows(s.get("from")) if type(n) is int and n in numbers}:
                    uses[numbers[n]].append((id(s), said))

    def others(s: Any, ids: Sequence[int]) -> dict[int, Facts]:
        return {i: reduce(or_, (said for at, said in uses[i] if at != id(s)), Facts()) for i in ids}

    return others


def _statement(
    s: Mapping[str, Any],
    ids: list[int],
    r: Reading,
    elsewhere: Mapping[int, Facts],
    corrections: Counter[str],
    found: set[str],
) -> list[Statement]:
    """One proposed statement, or several when its sources claim different things. How those relate is added
    to `found`."""
    ws = r.ws
    text, scope = _string(s.get("text"), MAX_TEXT), _note(s.get("scope"), 120)
    carried = stance(f"{text} {scope}", r.names).names
    parts: list[list[int]] = []
    # Sentences first: a bare yes joins the one it can stand behind.
    for i in sorted(ids, key=lambda i: (ws[i].choice is not None, -ws[i].weight, i)):
        against: list[tuple[int, str]] = []
        for p in parts:
            differ = ((k, apart(r, i, k, elsewhere, carried)) for k in p)
            rival = next(((k, w) for k, w in differ if w), None)
            if rival is None:
                p.append(i)
                break
            against.append(rival)
        else:
            parts.append([i])
            for k, w in against:
                corrections[f"kept_apart_{w}"] += 1
                found.add(_relates(w, r.stances[i], r.stances[k]))
    time = _option(s.get("time"), TIMES, "current")
    out: list[Statement] = []
    waiting = list(parts)
    while waiting:
        p = waiting.pop(0)
        members = [ws[i] for i in p]
        spoken = [r.stances[i] for i in p if ws[i].choice is None]
        partly = {d for n, a in enumerate(spoken) for b in spoken[n + 1 :] for d in differences.minor(a, b)}
        partly |= _unsaid(r, p)
        partly = partly or _uneven([ws[i].text for i in p if ws[i].choice is None])
        # A limit or a time the model read from all sentences together may belong to another part.
        limit = scope if len(p) == len(ids) or _about(scope, members) else ""
        when = time if len(p) == len(ids) or not spoken else _TIME_OF[spoken[0].time]
        why = _supported(text, r, p, limit, elsewhere) if text else "empty"
        if not why and len(p) != len(ids):
            # It was written for all of them, and may say what the others do.
            here = stance(f"{text} {limit}", r.names)
            if any(
                differences.material(x, here, elsewhere.get(i, Facts()), carried=here.names)
                for i, x in zip([i for i in p if ws[i].choice is None], spoken, strict=True)
            ):
                why = "other_claim"
        if not why and any(o.text == text for o in out):
            why = "repeated"  # it speaks for a part already, and the reader has to see what differs
        own, notes = None, [d for d in differences.NOTES if d in partly]
        if why:
            corrections[f"wording_{why}"] += 1
            own = _fair_source(r, p, limit, elsewhere)
            if own is None and len(reaches := _by_reach(r, p)) > 1:
                # No sentence here says only what all of them say, so none can speak for the others.
                corrections["kept_apart_reach"] += 1
                found.add("strength")
                waiting = [*reaches, *waiting]
                continue
        if why and own is None and not notes:
            notes = ["detail"]
        out.append(
            Statement(
                text=(own or _usual_source(r, p)) if why else text,
                members=sorted(p),
                scope=limit,
                time=when,
                share=_option(s.get("share"), SHARE, "unsure"),
                check=_note(s.get("check"), 300) or (only_no(members) if why else ""),
                differs=[differences.NOTES[d] for d in notes],
                reworded=not why and all(text != m.text for m in members),
            )
        )
    if len(out) > 1:
        corrections["merge_undone"] += 1
    return out


# Words that add nothing to a claim.
_FILL = frozenset(content_stems("using used use via also currently current keep kept retain retained"))
# Numbers and periods are compared as figures: "annually" and "every year" are not two different words.
_FIGURES = frozenset(
    content_stems(
        "every each once per hourly hour hours daily day days weekly week weeks monthly month months "
        "quarterly quarter yearly annually annual year years one two three four five six ten twelve"
    )
)


def _uneven(texts: Sequence[str]) -> set[str]:
    """What to tell a reader about sentences that differ in words no rule knows: one says all that another
    says and more, or they are nearly the same but for a word. People who mean the same thing seldom write
    like that, and a model that merged them may have missed what the words add."""
    each = [frozenset(w.rstrip("e") for w in content_stems(t) if w not in _FILL) for t in texts]
    bare = [frozenset(w for w in x if w not in _FIGURES and not w.isdigit()) for x in each]
    found = {
        d
        for n in range(len(texts))
        for k in range(n + 1, len(texts))
        if _gap(bare[n], bare[k]) and (d := _gap(each[n], each[k]))
    }
    return {"more"} if "more" in found else found


def _gap(a: frozenset[str], b: frozenset[str]) -> str:
    if a < b or b < a:
        return "more"
    return "detail" if a != b and len(a & b) >= max(3, 0.6 * len(a | b)) else ""


def _unsaid(r: Reading, members: Sequence[int]) -> set[str]:
    """What to tell a reader about a bare "yes" beside a sentence that says something does not happen."""
    yes = [r.stances[i] for i in members if r.ws[i].choice == "yes"]
    said = [r.stances[i] for i in members if r.ws[i].choice is None]
    return {"denies"} if any(x.denies and not (q.denies or q.hinders) for q in yes for x in said) else set()


NEW_SINCE = (
    "Something similar was decided before. This came in later and isn't quite the same. Compare the two."
)


def later(
    ws: Sequence[Wording], members: Sequence[int], decided: Sequence[str]
) -> tuple[list[Statement], set[str], dict[int, int]]:
    """What past answers found after `decided` was decided say differently from all of it: statements of
    their own, checked against each other like any others, and how those relate. And for each of the others,
    which decided statement it repeats: one that says neither more nor less if there is one, then the one
    whose words are closest, then the first."""
    names = differences.names([*decided, *(t for i in members for t in (ws[i].text, ws[i].question))])
    r = read(ws, members, names)

    def differs(i: int, text: str) -> bool:
        known = stance(text, names)
        if ws[i].choice == "no":
            return not (known.denies or known.hinders)
        if ws[i].choice:
            return bool(differences.rival(r.stances[i], known)) or known.denies and not r.stances[i].denies
        return bool(differences.news(r.stances[i], known)) or disagree(
            ws[i], Wording("", text, "", extract(text))
        )

    def closeness(i: int, text: str) -> tuple[bool, float]:
        a, b = set(content_stems(ws[i].text)), set(content_stems(text))
        return not differences.news(stance(text, names), r.stances[i]), len(a & b) / (len(a | b) or 1)

    repeats: dict[int, int] = {}
    for i in members:
        if same := [n for n, text in enumerate(decided) if not differs(i, text)]:
            repeats[i] = max(same, key=lambda n: closeness(i, decided[n]))
    new = sorted(i for i in members if i not in repeats)
    if not new:
        return [], set(), repeats
    relations: set[str] = set()
    out = _statement({}, new, r, {}, Counter(), relations)
    for s in out:
        s.text, s.check, s.share = as_sentence(s.text), NEW_SINCE, "unsure"
        s.time = _TIME_OF[r.stances[s.members[0]].time]
    return out, relations, repeats


def _relates(why: str, a: Stance, b: Stance) -> str:
    """How two claims that differ in this respect relate, for whoever decides."""
    if why == "product":
        if a.names and b.names and not (a.every_product or b.every_product or a.only or b.only):
            return "scope"  # each can be true of its own product
        return "conflict" if a.only or b.only else "strength"
    if why in ("people", "applicability", "strength", "choice"):
        return "strength"
    return "time" if why == "time" else "conflict"


_TIME_OF = {"now": "current", "planned": "planned", "past": "past", "dated": "dated"}


def _about(scope: str, members: Sequence[Wording]) -> bool:
    words = set(content_stems(scope))
    return bool(words) and all(words <= set(content_stems(m.text)) for m in members if m.choice is None)


def _distinct(statements: list[Statement]) -> list[Statement]:
    """Statements of one topic resting on exactly the same wordings are one statement."""
    seen: dict[tuple[int, ...], Statement] = {}
    for s in statements:
        seen.setdefault(tuple(s.members), s)
    return list(seen.values())


def by_wording(topics: Sequence[Topic]) -> dict[int, list[int]]:
    """Which topics each wording supports. A sentence that states two facts supports two."""
    out: dict[int, list[int]] = defaultdict(list)
    for n, t in enumerate(topics):
        for i in sorted({i for s in t.statements for i in s.members}):
            out[i].append(n)
    return out
