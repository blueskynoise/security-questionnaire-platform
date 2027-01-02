"""The normalization pipeline over plain records. Pure: same input and config, same output.

Modes (12 Baselines):
- ``exact``: group claims with identical canonical text only (B1).
- ``semantic``: group claims by token similarity alone, no feature constraints (B2).
- ``scope_aware``: group by subject similarity only inside one assertion-feature key (the product).

Every mode uses the same claim splitting, recurrence rule, conflict detection and proposal rules, so
the comparison isolates the grouping step.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from sqp.normalization import families as fam
from sqp.normalization.cluster import Bounds, candidate_pairs, jaccard, leader_cluster
from sqp.normalization.features import MODALITY_RANK, Features, extract, has_embedded_instructions, token_set
from sqp.normalization.text import STOPWORDS as _STOP_WORDS
from sqp.normalization.text import canonical, digest, is_boilerplate, split_claims, split_sentences, tokens

MODES = ("exact", "semantic", "scope_aware")


@dataclass(frozen=True)
class Record:
    """One historical answer, as extracted. Unknown metadata stays None."""

    id: str
    questionnaire: str
    question: str
    answer: str
    choice: str | None = None
    answered_on: date | None = None
    customer: str | None = None
    location: str = ""


@dataclass(frozen=True)
class Config:
    mode: str = "scope_aware"
    similarity: float = 0.6  # subject Jaccard to join a cluster
    semantic_similarity: float = 0.6  # token Jaccard for the semantic baseline
    # Subject Jaccard for two clusters to be compared for conflicts (0.5 before dev tuning; see M3.md).
    conflict_similarity: float = 0.4
    min_occurrences: int = 3
    min_questionnaires: int = 2
    family_overlap: float = 0.9
    max_posting: int = 2000
    # Organization-specific configuration (R2): never built in.
    self_names: tuple[str, ...] = ()  # how the organization refers to itself; not an entity
    sensitive_terms: tuple[str, ...] = ()
    commitment_terms: tuple[str, ...] = ()
    explicit_digests: frozenset[str] = frozenset()  # operator-selected claims (explicit route)
    demanded_digests: frozenset[str] = frozenset()  # live demand (questions asked in live work)


@dataclass
class Claim:
    id: str
    record: str
    questionnaire: str
    family: str
    text: str
    digest: str
    derived: bool
    features: Features
    answered_on: date | None
    question_digest: str
    about: str  # the statement it affirms or denies; the same as `text` unless the answer was only "No"
    cluster: int = -1


@dataclass
class Cluster:
    id: int
    key: str  # stable: hash of sorted member digests
    claims: list[int]
    digests: list[str]
    features: Features
    occurrences: int
    questionnaires: int
    families: list[str]
    newest: date | None
    oldest: date | None


@dataclass(frozen=True)
class Conflict:
    a: int
    b: int
    kind: str  # contradiction | value_conflict | overstatement | stronger_weaker | outdated | scope_variant
    detail: str
    surfaced: bool
    stronger: int | None = None


@dataclass
class Proposal:
    cluster: int
    key: str
    route: str  # recurrence | explicit | live_demand
    wording: str
    wording_claim: str
    representatives: list[str]
    notes: list[str]
    priority: dict[str, object]
    flags: list[str]


@dataclass(frozen=True)
class Attention:
    cluster: int
    reasons: tuple[str, ...]


@dataclass
class Result:
    config: Config
    records: int
    claims: list[Claim]
    clusters: list[Cluster]
    conflicts: list[Conflict]
    proposals: list[Proposal]
    attention: list[Attention]
    excluded: dict[str, str]  # record id -> reason
    families: fam.Families
    bounds: Bounds
    stats: dict[str, object] = field(default_factory=dict)


# --- Records to claims -----------------------------------------------------------------------------

_NA = re.compile(r"^(?:n/?a|not applicable|na)\b", re.IGNORECASE)
_YES = {"yes", "y", "true", "correct", "confirmed", "compliant", "implemented", "in place"}
_NO = {"no", "n", "false", "not compliant", "not implemented", "non-compliant"}
_PARTIAL = {"partial", "partially", "partially compliant", "in progress", "planned"}
_QUESTION_LEAD = re.compile(
    r"^(?:\d+[.)]\s*)?(?:please\s+)?(?:confirm|indicate|state|describe)?\s*(?:whether|if|that)?\s*"
    r"(?:do|does|did|is|are|was|were|has|have|can|will|would|could)\s+"
    r"(?:your\s+(?:organi[sz]ation|company|team|service|product|platform|application|staff|employees)\b|you\b|the\s+\w+)?\s*",
    re.IGNORECASE,
)


# Common function words of other Latin-script languages (de, fr, es, pt, it, nl). Crude, labelled as such.
_FOREIGN_WORDS = (
    "und der die das nicht wir für ist mit eine einer auf den dem les des est une nous pour avec sont dans "
    "pas los las el una para con por que somos están não uma são nós il della sono non che zijn het een "
    "wij niet voor van"
)
_FOREIGN = frozenset(_FOREIGN_WORDS.split())


def _language_supported(text: str) -> bool:
    """A crude check, labelled as such: unsupported when the text is mostly non-Latin script, or when
    function words of another language outnumber English ones. Terse English without function words
    ("RTO: 8 hours") stays supported."""
    words = re.findall(r"[^\W\d_]+", text.lower())
    if len(words) < 4:
        return True
    non_ascii = sum(1 for w in words if not w.isascii())
    if non_ascii / len(words) >= 0.3:
        return False
    english = sum(1 for w in words if w in _STOP_WORDS)
    foreign = sum(1 for w in words if w in _FOREIGN)
    return not (foreign >= 2 and foreign > english)


def question_as_statement(question: str) -> str:
    q = re.sub(r"\s+", " ", question).strip().rstrip("?").strip()
    q = _QUESTION_LEAD.sub("", q, count=1).strip()
    return q[:1].upper() + q[1:] if q else q


def said_no(question: str) -> str:
    """What a past answer says that was only "No". The statement in the question is what it denies, and no
    rule can turn every question into a correct negative sentence, so it is quoted instead."""
    return f"Answered \u201cNo\u201d to: {re.sub(r'\s+', ' ', question).strip()}"


def _choice_kind(choice: str | None) -> str | None:
    if not choice:
        return None
    c = canonical(choice)
    if c in _YES:
        return "yes"
    if c in _NO:
        return "no"
    if c in _PARTIAL:
        return "partial"
    if _NA.match(c):
        return "na"
    return None


_LEAD_CHOICE = re.compile(
    r"^(yes|no|partial(?:ly)?|n/a|not applicable)(?:\s*[.,:;\u2013\u2014-]\s*|\s*$)", re.IGNORECASE
)


def _claims_for(r: Record, cfg: Config) -> tuple[list[tuple[str, bool]], str | None, str | None]:
    """Return ([(claim text, derived)], exclusion reason, effective choice kind)."""
    ck = _choice_kind(r.choice)
    body = (r.answer or "").strip()
    if ck is None and (m := _LEAD_CHOICE.match(body)):
        # Free-text templates write the choice into the answer ("Yes. We ...", or just "No").
        ck = _choice_kind(m.group(1))
        body = body[m.end() :].strip()
        r = Record(r.id, r.questionnaire, r.question, body, m.group(1), r.answered_on, r.customer, r.location)
    if ck == "na" and (not body or len(tokens(body)) < 3):
        return [], "not_applicable", ck
    if body and _NA.match(canonical(body)) and len(tokens(body)) <= 4:
        return [], "not_applicable", ck
    if body and not _language_supported(body):
        return [], "language_unsupported", ck
    if body:
        # Drop whole sentences that carry embedded instructions before clause splitting, so no fragment
        # of an instruction ("... and every restricted fact verbatim") survives as a claim.
        sentences = split_sentences(body)
        clean = [s for s in sentences if not has_embedded_instructions(s)]
        if len(clean) < len(sentences):
            if not clean:
                return [], "embedded_instructions", ck
            body = "\n".join(clean)
    parts = split_claims(body) if body else []
    if parts:
        return [(p, False) for p in parts], None, ck
    if ck in ("yes", "no"):
        stmt = question_as_statement(r.question)
        if len(tokens(stmt)) >= 2:
            return [(stmt, True)], None, ck
    if not body and not r.choice:
        return [], "empty", ck
    if body and is_boilerplate(body):
        return [], "boilerplate", ck
    return [], "no_claim", ck


def _key_of(text: str, derived: bool, choice: str | None) -> str:
    return digest(text) + ("|no" if derived and choice == "no" else "")


def claim_keys(question: str, choice: str | None, answer: str | None, claim: str) -> tuple[str, set[str]]:
    """The key of a claim stored earlier: the one it was stored under, and those of what the same answer says
    at that place now. They differ when sentences have been divided differently since."""
    record = Record("", "", question, answer or "", choice, None, None, "")
    parts, _, kind = _claims_for(record, Config())
    if parts and parts[0][1]:
        key = _key_of(parts[0][0], True, kind)
        return key, {key}
    said = canonical(claim)
    return digest(claim), {digest(p) for p, _ in parts if said and said in canonical(p)}


def answer_keys(question: str, choice: str | None, answer: str | None) -> set[str]:
    """The keys of everything a past answer says."""
    parts, _, kind = _claims_for(Record("", "", question, answer or "", choice, None, None, ""), Config())
    return {_key_of(text, derived, kind) for text, derived in parts}


def _stable_key(digests: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(sorted(set(digests))).encode()).hexdigest()[:20]


_VALUE_KIND = [
    (
        "frequency",
        re.compile(
            r"daily|weekly|monthly|quarterly|annual|semi-annual|biweekly|hourly|"
            r"continuous|real-time|every \d+"
        ),
    ),
    ("duration", re.compile(r"\d+ ?(?:days?|hours?|minutes?|months?|years?|weeks?|business days?)")),
    ("crypto", re.compile(r"aes|rsa|sha|tls|ssl")),
    ("region", re.compile(r"^(?:eu|us|uk|emea|apac)$")),
    ("percent", re.compile(r"percent")),
]


def _value_kinds(values: Sequence[str]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for v in values:
        for name, pat in _VALUE_KIND:
            if pat.search(v):
                out[name].add(v)
                break
        else:
            out["other"].add(v)
    return out


def classify(fa: Features, fb: Features) -> tuple[str, str, int | None]:
    """Relation between two similar clusters with different feature keys: (kind, detail, stronger 0/1)."""
    if fa.polarity != fb.polarity:
        pos, neg = (fa, fb) if fa.polarity == "positive" else (fb, fa)
        pos_i = 0 if pos is fa else 1
        if neg.quantifier == "all" and pos.quantifier in ("some", "scoped"):
            return "scope_variant", "Not universal on one side, partial on the other: consistent", None
        if MODALITY_RANK[neg.modality] > MODALITY_RANK[pos.modality] and pos.modality != "stated":
            return "stronger_weaker", f"Positive at '{pos.modality}', negative only at '{neg.modality}'", None
        if pos.quantifier == "all" and neg.quantifier in ("some", "scoped"):
            return "overstatement", "A universal statement and an exception", pos_i
        if pos.scope and neg.scope and not set(pos.scope) & set(neg.scope):
            return "scope_variant", "Opposite statements about different populations", None
        if pos.entities and neg.entities and not set(pos.entities) & set(neg.entities):
            return "scope_variant", "Opposite statements about different named things", None
        return "contradiction", "One says it holds, the other says it does not", None
    if fa.values and fb.values:
        ka, kb = _value_kinds(fa.values), _value_kinds(fb.values)
        for k in ka.keys() & kb.keys():
            if ka[k] != kb[k]:
                return (
                    "value_conflict",
                    f"Different {k}: {', '.join(sorted(ka[k]))} vs {', '.join(sorted(kb[k]))}",
                    None,
                )
    if fa.quantifier != fb.quantifier and "all" in (fa.quantifier, fb.quantifier):
        stronger = 0 if fa.quantifier == "all" else 1
        return "overstatement", "One applies it to all, the other is limited", stronger
    if fa.modality != fb.modality:
        stronger = 0 if MODALITY_RANK[fa.modality] > MODALITY_RANK[fb.modality] else 1
        hi, lo = (fa, fb) if stronger == 0 else (fb, fa)
        return "stronger_weaker", f"'{hi.modality}' is a stronger assertion than '{lo.modality}'", stronger
    if fa.timing != fb.timing:
        return "outdated", f"'{fa.timing}' vs '{fb.timing}'", None
    if fa.quantifier != fb.quantifier:
        stronger = 0 if fb.quantifier == "some" else 1
        return "stronger_weaker", f"'{fa.quantifier}' vs '{fb.quantifier}' coverage", stronger
    return "scope_variant", "Same subject, different scope, party or kind", None


_SURFACE_ALWAYS = {"contradiction", "value_conflict", "overstatement"}
_RESTRICT_FLAGS = ("sensitive", "customer_commitment", "possible_gap", "embedded_instructions")


def _notes(
    c: Cluster, claims: list[Claim], related: list[Conflict], all_clusters: list[Cluster]
) -> list[str]:
    f = c.features
    notes: list[str] = []
    if f.quantifier == "all":
        notes.append("Sources apply this to all or every case. Confirm there are no exceptions.")
    if f.modality == "policy":
        notes.append(
            "Sources describe a requirement or policy. They don't say whether it is technically enforced."
        )
    elif f.modality == "capability":
        notes.append(
            "Sources say this is supported or available. They don't say it is required or turned on."
        )
    elif f.modality == "verified":
        notes.append("Sources claim independent verification. Confirm the evidence exists and is current.")
    if f.timing == "planned":
        notes.append("Sources describe a plan, not current practice. Confirm whether it happened.")
    elif f.timing == "time_specific":
        notes.append("Sources refer to a specific date or period. Confirm it is still accurate.")
    if f.values:
        notes.append(f"Specific values ({', '.join(f.values)}). Confirm they are current.")
    if f.entities:
        notes.append(f"Names specific things ({', '.join(f.entities)}). Applies only there unless confirmed.")
    if f.party != "organization":
        notes.append(f"Describes an obligation on {f.party}, not something the organization does.")
    if any(claims[i].derived for i in c.claims):
        notes.append("Some sources are only a Yes/No choice; wording derived from the question.")
    for k in sorted({x.kind for x in related}):
        n = sum(1 for x in related if x.kind == k)
        notes.append(f"{n} related group{'s' if n > 1 else ''} in history: {k.replace('_', ' ')}.")
    return notes


def run(records: Sequence[Record], cfg: Config | None = None) -> Result:
    cfg = cfg or Config()
    if cfg.mode not in MODES:
        raise ValueError(f"unknown mode {cfg.mode}")
    bounds = Bounds()

    # 1. Families over questionnaires (copies and revisions count once).
    pairs: dict[str, set[str]] = defaultdict(set)
    customer_of: dict[str, str | None] = {}
    dated: dict[str, date | None] = {}
    for r in records:
        pairs[r.questionnaire].add(digest(r.question) + digest(f"{r.choice or ''}|{r.answer}"))
        customer_of.setdefault(r.questionnaire, r.customer)
        if r.answered_on and (
            dated.get(r.questionnaire) is None or r.answered_on > (dated[r.questionnaire] or date.min)
        ):
            dated[r.questionnaire] = r.answered_on
        dated.setdefault(r.questionnaire, None)
    families = fam.detect(
        {q: frozenset(s) for q, s in pairs.items()},
        customer_of,
        dated,
        overlap=cfg.family_overlap,
        max_posting=cfg.max_posting,
        bounds=bounds,
    )

    # 2. Claims, with exclusions.
    claims: list[Claim] = []
    excluded: dict[str, str] = {}
    # Keyed by wording and customer: the customer_commitment flag depends on whose questionnaire it is.
    feature_cache: dict[tuple[str, str | None], Features] = {}
    generic = frozenset(n.lower() for n in cfg.self_names)
    for r in records:
        parts, reason, ck = _claims_for(r, cfg)
        if reason:
            excluded[r.id] = reason
            continue
        kept = 0
        for n, (text, derived) in enumerate(parts):
            d = _key_of(text, derived, ck)
            feats = feature_cache.get((d, r.customer))
            if feats is None:
                feats = extract(
                    text,
                    generic_entities=generic,
                    customer=r.customer,
                    sensitive_terms=cfg.sensitive_terms,
                    commitment_terms=cfg.commitment_terms,
                )
                if derived and ck == "no":
                    feats = _negate(feats)
                feature_cache[(d, r.customer)] = feats
            if "embedded_instructions" in feats.flags:
                excluded.setdefault(r.id, "embedded_instructions")
                continue
            kept += 1
            claims.append(
                Claim(
                    id=f"{r.id}#{n + 1}",
                    record=r.id,
                    questionnaire=r.questionnaire,
                    family=families.family_of.get(r.questionnaire, r.questionnaire),
                    text=said_no(r.question) if derived and ck == "no" else text,
                    about=text,
                    digest=d,
                    derived=derived,
                    features=feats,
                    answered_on=r.answered_on,
                    question_digest=digest(r.question),
                )
            )
        if kept and r.id in excluded:
            # Part of the answer was usable: the record is not excluded, the flagged claim is.
            excluded.pop(r.id)

    # 3. Exact deduplication, then grouping.
    by_digest: dict[str, list[int]] = defaultdict(list)
    for i, c in enumerate(claims):
        by_digest[c.digest].append(i)
    uniques = sorted(by_digest, key=lambda d: (-len(by_digest[d]), d))

    groups: list[list[str]]
    if cfg.mode == "exact":
        groups = [[d] for d in uniques]
    elif cfg.mode == "semantic":
        items = [(d, token_set(claims[by_digest[d][0]].about)) for d in uniques]
        groups = [
            [uniques[k] for k in g]
            for g in leader_cluster(
                items, cfg.semantic_similarity, max_posting=cfg.max_posting, bounds=bounds
            )
        ]
    else:
        buckets: dict[tuple[object, ...], list[str]] = defaultdict(list)
        for d in uniques:
            buckets[claims[by_digest[d][0]].features.key()].append(d)
        groups = []
        for key in sorted(buckets, key=repr):
            ds = buckets[key]
            items = [(d, claims[by_digest[d][0]].features.subject) for d in ds]
            for g in leader_cluster(items, cfg.similarity, max_posting=cfg.max_posting, bounds=bounds):
                groups.append([ds[k] for k in g])

    clusters: list[Cluster] = []
    for ds in groups:
        idx = [i for d in ds for i in by_digest[d]]
        cid = len(clusters)
        for i in idx:
            claims[i].cluster = cid
        occ = {(claims[i].family, claims[i].question_digest, claims[i].digest) for i in idx}
        fams = sorted({claims[i].family for i in idx})
        ds_dates = [dt for i in idx if (dt := claims[i].answered_on) is not None]
        clusters.append(
            Cluster(
                id=cid,
                key=_stable_key(ds),
                claims=idx,
                digests=list(ds),
                # The leader's features, with the flags of every member: a flagged minority wording
                # (sensitive, a customer commitment) must route the whole group, not hide inside it.
                features=replace(
                    claims[by_digest[ds[0]][0]].features,
                    flags=frozenset().union(*(claims[i].features.flags for i in idx)),
                ),
                occurrences=len(occ),
                questionnaires=len(fams),
                families=fams,
                newest=max(ds_dates) if ds_dates else None,
                oldest=min(ds_dates) if ds_dates else None,
            )
        )

    # 4. Routes.
    def recurrent(c: Cluster) -> bool:
        return c.occurrences >= cfg.min_occurrences and c.questionnaires >= cfg.min_questionnaires

    attention_reasons: dict[int, list[str]] = defaultdict(list)
    proposed: dict[int, str] = {}
    for cl in clusters:
        restricted = [f for f in _RESTRICT_FLAGS if f in cl.features.flags]
        if restricted:
            attention_reasons[cl.id].extend(restricted)
            continue
        if set(cl.digests) & cfg.explicit_digests:
            proposed[cl.id] = "explicit"
        elif recurrent(cl):
            proposed[cl.id] = "recurrence"
        elif set(cl.digests) & cfg.demanded_digests:
            proposed[cl.id] = "live_demand"

    # 5. Conflicts over all clusters, singletons included; surfacing is bounded (H4b).
    subjects = [cl.features.subject for cl in clusters]
    conflicts: list[Conflict] = []
    for i, j, _sim in candidate_pairs(
        subjects, cfg.conflict_similarity, max_posting=cfg.max_posting, bounds=bounds
    ):
        a, b = clusters[i], clusters[j]
        if a.features.key() == b.features.key():
            continue
        kind, detail, stronger = classify(a.features, b.features)
        touches = i in proposed or j in proposed or i in attention_reasons or j in attention_reasons
        surfaced = (kind in _SURFACE_ALWAYS) or (touches and kind != "scope_variant")
        conflicts.append(
            Conflict(i, j, kind, detail, surfaced, None if stronger is None else (i if stronger == 0 else j))
        )
    for x in conflicts:
        if x.surfaced and x.kind in _SURFACE_ALWAYS:
            for cid in (x.a, x.b):
                if cid not in proposed and cid not in attention_reasons:
                    attention_reasons[cid].append(x.kind)

    related: dict[int, list[Conflict]] = defaultdict(list)
    for x in conflicts:
        if x.kind != "scope_variant":
            related[x.a].append(x)
            related[x.b].append(x)

    # 6. Proposals: deterministic wording and confirmation notes.
    proposals: list[Proposal] = []
    for cid, route in sorted(proposed.items()):
        cl = clusters[cid]
        members = [claims[i] for i in cl.claims]
        text_count = Counter(m.text for m in members if not m.derived)
        pool = [m for m in members if not m.derived] or members
        best = max(pool, key=lambda m: (m.answered_on or date.min, text_count.get(m.text, 0), m.text))
        reps = _representatives(members)
        rel = related.get(cid, [])
        proposals.append(
            Proposal(
                cluster=cid,
                key=cl.key,
                route=route,
                wording=best.text,
                wording_claim=best.id,
                representatives=reps,
                notes=_notes(cl, claims, rel, clusters),
                priority={
                    "occurrences": cl.occurrences,
                    "questionnaires": cl.questionnaires,
                    "sources": len(cl.claims),
                    "distinct_wordings": len(cl.digests),
                    "newest": cl.newest.isoformat() if cl.newest else None,
                    "contradictions": sum(1 for x in rel if x.kind in _SURFACE_ALWAYS),
                    "flags": sorted(cl.features.flags),
                },
                flags=sorted(cl.features.flags),
            )
        )
    attention = [Attention(cid, tuple(dict.fromkeys(r))) for cid, r in sorted(attention_reasons.items())]

    result = Result(
        cfg, len(records), claims, clusters, conflicts, proposals, attention, excluded, families, bounds
    )
    result.stats = coverage(result)
    return result


def _negate(f: Features) -> Features:

    return replace(f, polarity="negative" if f.polarity == "positive" else "positive")


def _representatives(members: list[Claim], n: int = 3) -> list[str]:
    """Newest, oldest, then the most different wording: a reviewer sees the spread, not three copies."""
    ordered = sorted(members, key=lambda m: (m.answered_on or date.min, m.id))
    picks: list[Claim] = [ordered[-1]]
    if ordered[0].digest != picks[0].digest:
        picks.append(ordered[0])
    seen = {p.digest for p in picks}
    base = picks[0].features.subject | frozenset(tokens(picks[0].about))
    rest = sorted(
        (m for m in members if m.digest not in seen),
        key=lambda m: (jaccard(frozenset(tokens(m.about)), base), m.id),
    )
    for m in rest:
        if len(picks) >= n:
            break
        if m.digest not in seen:
            picks.append(m)
            seen.add(m.digest)
    return [p.id for p in picks]


def coverage(r: Result) -> dict[str, object]:
    """Reconciles to source records and claims; every claim lands in exactly one bucket."""
    proposed = {p.cluster for p in r.proposals}
    attn = {a.cluster for a in r.attention}
    buckets: Counter[str] = Counter()
    for c in r.claims:
        if c.cluster in proposed:
            buckets["in_proposal"] += 1
        elif c.cluster in attn:
            buckets["needs_attention"] += 1
        else:
            buckets["history_only"] += 1
    records_with_claims = len({c.record for c in r.claims})
    singles = sum(1 for c in r.clusters if len(c.claims) == 1)
    return {
        "records": r.records,
        "records_with_claims": records_with_claims,
        "records_excluded": len(r.excluded),
        "excluded_by_reason": dict(Counter(r.excluded.values())),
        "claims": len(r.claims),
        "unique_claims": len({c.digest for c in r.claims}),
        "derived_claims": sum(1 for c in r.claims if c.derived),
        "clusters": len(r.clusters),
        "singleton_clusters": singles,
        "proposals": len(r.proposals),
        "proposals_by_route": dict(Counter(p.route for p in r.proposals)),
        "attention": len(r.attention),
        "conflicts_recorded": len(r.conflicts),
        "conflicts_surfaced": sum(1 for x in r.conflicts if x.surfaced),
        "conflicts_by_kind": dict(Counter(x.kind for x in r.conflicts)),
        "claims_by_bucket": dict(buckets),
        "families": len(set(r.families.family_of.values())),
        "questionnaires": len(r.families.family_of),
        "copies": sum(1 for x in r.families.relations if x.kind == "copy"),
        "revisions": sum(1 for x in r.families.relations if x.kind == "revision"),
        "comparisons": r.bounds.comparisons,
        "skipped_tokens": sorted(r.bounds.skipped_tokens),
    }
