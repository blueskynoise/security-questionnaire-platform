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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray

from sqp.normalization import engine
from sqp.normalization.cluster import leader_cluster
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
        statements = [Statement(as_sentence(ws[i].text), [i], time=_time(ws[i].features)) for i in members]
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


def _time(f: Features) -> str:
    return {"planned": "planned", "historical": "past", "time_specific": "dated"}.get(f.timing, "current")


# --- Checking what a model returned ------------------------------------------------------------------

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# What a customer name is replaced with before text leaves (`sqp.processing.identifiers`).
_STAND_IN = re.compile(r"\bCustomer-[0-9a-f]{8}\b")
_ABSOLUTE = re.compile(r"\b(?:all|every|always|never|any|only|100|entire|everyone)\b", re.IGNORECASE)
_A_YEAR = re.compile(r"\b(?:12[ -]months?|365[ -]days?|1[ -]years?)\b")
_HOURS = {"hour": 1, "hr": 1, "day": 24, "week": 168}
_QUANTITY = re.compile(
    r"\b(\d+(?:\.\d+)?)[ -]?"
    r"(percent|%|business day|day|hour|hr|week|minute|min|month|year|character|char|bit)s?(?![a-z])"
)
_RHYTHM = {
    "daily": "24h",
    "weekly": "168h",
    "biweekly": "336h",
    "monthly": "1 month",
    "quarterly": "3 month",
    "semi-annually": "6 month",
    "annually": "1 year",
    "annual": "1 year",
    "yearly": "1 year",
}
_EVERY = re.compile(r"\b(?:every|each|once (?:a|per|every)) (day|week|month|quarter|year)\b")
_PERIOD = {"day": "24h", "week": "168h", "month": "1 month", "quarter": "3 month", "year": "1 year"}
_RHYTHMS = re.compile(r"\b(?:" + "|".join(_RHYTHM) + r")\b")
_VERSION = re.compile(r"\b(aes|rsa|sha|tls|ssl)[ v-]{0,2}(\d+(?:\.\d+)?)")
_REPORT_TYPE = re.compile(r"\btype (iii|ii|i|[123])\b")
_ROMAN = {"i": "1", "ii": "2", "iii": "3"}
# Written forms only: "us" in lower case is a pronoun.
_REGION = re.compile(r"\b(?:(EU|European Union)|(US|U\.S\.|USA|United States)|(UK|United Kingdom))\b")


def measures(text: str) -> dict[str, set[str]]:
    """The quantities a sentence states, by kind, in one spelling. A year, 12 months and 365 days are the
    same period; three months and 90 days are not."""
    raw = nfkc(text)
    low = numberize(raw.lower())
    out: dict[str, set[str]] = defaultdict(set)
    for n, unit_ in _QUANTITY.findall(_A_YEAR.sub("1 year", low)):
        if unit_ in _HOURS:
            out["time"].add(f"{float(n) * _HOURS[unit_]:g}h")
        elif unit_ in ("percent", "%"):
            out["percent"].add(f"{float(n):g}")
        elif unit_ in ("character", "char", "bit"):
            out[unit_[:3]].add(f"{float(n):g}")
        else:
            out["time"].add(f"{float(n):g} {unit_}")
    out["time"].update(_RHYTHM[r] for r in _RHYTHMS.findall(low))
    out["time"].update(_PERIOD[p] for p in _EVERY.findall(low))
    for name, v in _VERSION.findall(low):
        out[name].add(v)
    for t in _REPORT_TYPE.findall(low):
        out["report"].add(_ROMAN.get(t, t))
    for eu, us, _uk in _REGION.findall(raw):
        out["region"].add("eu" if eu else "us" if us else "uk")
    return {k: v for k, v in out.items() if v}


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


def _supported(text: str, members: Sequence[Wording], scope: str) -> str | None:
    """Why `text` may not stand for `members`, or None. It may say less than they do, never more."""
    if _STAND_IN.search(text):
        return "customer"
    f = extract(text)
    support = " ".join(m.text for m in members)
    stated = measures(support)
    if any(v - stated.get(k, set()) for k, v in measures(text).items()):
        return "new_number"
    if _numbers(text) - _numbers(support):
        return "new_number"
    if any(disagree(Wording("", text, "", f), m) for m in members):
        return "contradicts_source"
    if _ABSOLUTE.search(text) and not _ABSOLUTE.search(support) and f.quantifier == "all":
        return "broader"
    strongest = max(MODALITY_RANK.get(m.features.modality, 0) for m in members)
    if f.modality in ("policy", "enforced", "verified") and MODALITY_RANK[f.modality] > strongest:
        return "stronger"
    named = set.intersection(*(set(m.features.entities) for m in members))
    here = f"{text} {scope}".lower()
    if any(e not in here for e in named):
        return "scope_dropped"
    return None


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(_A_YEAR.sub("1 year", numberize(nfkc(text).lower())))}


def _best_source(ws: Sequence[Wording], members: Sequence[int]) -> str:
    pool = [i for i in members if ws[i].choice is None] or list(members)
    return ws[max(pool, key=lambda i: (ws[i].weight, -len(ws[i].text), ws[i].text))].text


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


def check(output: Any, ws: Sequence[Wording], numbers: Mapping[int, int]) -> Judgement | None:
    """Turn a model's output into topics over `ws`, undoing whatever the evidence does not allow.

    `numbers` maps the item numbers the model saw to wordings. Returns None when the output does not have
    the agreed shape at all. A wording the model left out is arranged by the rules instead: nothing the
    history contains disappears because a model overlooked it."""
    if not isinstance(output, Mapping) or not isinstance(output.get("topics"), list):
        return None
    j = Judgement()
    used: set[int] = set()
    for t in output["topics"]:
        if not isinstance(t, Mapping):
            continue
        made: list[Statement] = []
        for s in _rows(t.get("statements")):
            if not isinstance(s, Mapping) or not isinstance(s.get("from"), list):
                continue
            ids = list(dict.fromkeys(numbers[n] for n in s["from"] if type(n) is int and n in numbers))
            if len(ids) != len(s["from"]):
                j.corrections["unknown_item"] += 1
            if ids:
                made += _statement(s, ids, ws, j.corrections)
        made = _distinct(made)
        if not made:
            continue
        used.update(i for s in made for i in s.members)
        relation = _option(t.get("relation"), MODEL_RELATIONS, "single")
        if len(made) == 1:
            relation = "single"
        elif relation == "single":
            relation = _relation(ws, made)
            relation = "strength" if relation == "similar" else relation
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


def _statement(
    s: Mapping[str, Any], ids: list[int], ws: Sequence[Wording], corrections: Counter[str]
) -> list[Statement]:
    """One proposed statement, or several when its sources plainly say different things."""
    parts: list[list[int]] = []
    for i in sorted(ids, key=lambda i: (-ws[i].weight, i)):
        for p in parts:
            if not any(disagree(ws[i], ws[k]) for k in p):
                p.append(i)
                break
        else:
            parts.append([i])
    if len(parts) > 1:
        corrections["merge_undone"] += 1
    text, scope = _string(s.get("text"), MAX_TEXT), _note(s.get("scope"), 120)
    out = []
    for p in parts:
        members = [ws[i] for i in p]
        why = _supported(text, members, scope) if text else "empty"
        if why:
            corrections[f"wording_{why}"] += 1
        out.append(
            Statement(
                text=_best_source(ws, p) if why else text,
                members=sorted(p),
                scope=scope,
                time=_option(s.get("time"), TIMES, "current"),
                share=_option(s.get("share"), SHARE, "unsure"),
                check=_note(s.get("check"), 300),
                reworded=not why and all(text != m.text for m in members),
            )
        )
    return out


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
