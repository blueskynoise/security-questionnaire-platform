"""Deterministic assertion features (02 §5 step 3).

Each claim gets a feature vector that clustering may never cross: polarity, modality, coverage
(quantifier), scope, named entities, values (numbers, frequencies, algorithms), obligation party,
timing and kind. Every feature records the cue text it came from, so the review screen can show *why*
(observed wording), never a model's opinion. These are lexicon inferences, labelled as such.

Generic English and security vocabulary only (R2). Organization-specific terms are never built in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqp.normalization.text import content_stems, nfkc, numberize, stem, tokens

MODALITY_RANK = {"stated": 0, "capability": 1, "implemented": 2, "policy": 3, "enforced": 4, "verified": 5}


def _rx(p: str) -> re.Pattern[str]:
    return re.compile(p, re.IGNORECASE)


# Phrases that look negative or weak but mean the opposite; removed before polarity/modality matching.
_NEUTRALIZE = _rx(
    r"\b(?:no exceptions?|without (?:any )?exceptions?|not only|no later than|no more than|no less than|"
    r"whether or not|not limited to|if not)\b"
)
_ENFORCE_NEG = _rx(
    r"\b(?:cannot|can't|can not|may not|is not able to|are not able to)\s+(?:be\s+)?"
    r"(?:bypass\w*|disabl\w*|overrid\w*|turn\w* off|skip\w*|merg\w*|push\w*|opt\w* out)\b"
)
# A requirement phrased as an impossibility: "cannot sign in without a second factor" is enforcement,
# not a negative claim.
_REQUIRE_NEG = _rx(
    r"\b(?:cannot|can't|can not|unable to|not possible to|no one can|nobody can|is not possible|are not able to)"
    r"(?:\s+[\w-]+){0,5}?\s+without\b"
)
_NEGATION = _rx(
    r"\b(?:not|no|never|none|cannot|can't|don't|doesn't|didn't|isn't|aren't|won't|wasn't|weren't|"
    r"without|nor|neither|prohibit\w*|disallow\w*|forbid\w*|forbidden)\b"
)

_MODALITY = [
    (
        "verified",
        _rx(
            r"\b(?:audited|independently (?:verified|tested|assessed|audited)|externally (?:audited|tested|verified)|"
            r"attested|certified|verified by|validated by|assessed by (?:an? )?(?:independent|external)|"
            r"tested (?:annually|quarterly|yearly|regularly|every \w+) by)\b"
        ),
    ),
    (
        "enforced",
        _rx(
            r"\b(?:enforc\w*|technically (?:required|prevented|blocked|enforced)|blocks?|blocked|"
            r"prevent(?:s|ed)?|mandatory|gated|required (?:status )?checks?|branch protection)\b"
        ),
    ),
    (
        "policy",
        _rx(
            r"\b(?:polic(?:y|ies)|must|required|requires?|requirement|mandated|mandates?|shall|"
            r"obligat\w*|oblige[sd]?|ha(?:s|ve) to|expected to|standard (?:states|requires))\b"
        ),
    ),
    (
        "capability",
        _rx(
            r"\b(?:supports?|supported|available|optional(?:ly)?|offers?|offered|option to|configurable|"
            r"can (?:be )?(?:enabl|configur|turn|set|activat|opt)\w*|(?:customers|users|admins|administrators|tenants) can|"
            r"allows? (?:customers|users|admins|administrators|tenants)|ability to|capable of)\b"
        ),
    ),
    (
        "implemented",
        _rx(
            r"\b(?:use[sd]?|using|perform\w*|runs?|ran|execut\w*|implement\w*|deploy\w*|in place|maintain\w*|"
            r"conduct\w*|encrypt\w*|log(?:s|ged)?|monitor\w*|reviews?|reviewed|retain\w*|backed up|back up|"
            r"incorporat\w*|integrat\w*|scan\w*|rotat\w*|patch\w*|train\w*|complete[sd]?|have|has)\b"
        ),
    ),
]

_ALL = _rx(
    r"\b(?:all|every|each|always|entire|entirely|100 percent|universally|company[- ]wide|"
    r"organi[sz]ation[- ]wide|across the board|without exceptions?|no exceptions?|never)\b"
)
_SOME = _rx(
    r"\b(?:some|certain|most|selected|select|many|majority|several|a subset|partially|partial|generally|"
    r"typically|usually|in most cases|where (?:possible|feasible|applicable|supported|appropriate)|"
    r"on a case[- ]by[- ]case basis|limited)\b"
)

# Population or system nouns that make a phrase a scope; normalized to a small vocabulary.
_SCOPE_NOUNS = {
    "privileged": "privileged",
    "admin": "privileged",
    "admins": "privileged",
    "administrator": "privileged",
    "administrators": "privileged",
    "administrative": "privileged",
    "elevated": "privileged",
    "superuser": "privileged",
    "superusers": "privileged",
    "employee": "workforce",
    "employees": "workforce",
    "staff": "workforce",
    "personnel": "workforce",
    "workforce": "workforce",
    "contractor": "workforce",
    "contractors": "workforce",
    "user": "user",
    "users": "user",
    "account": "user",
    "accounts": "user",
    "login": "user",
    "logins": "user",
    "enduser": "enduser",
    "customer": "customer",
    "customers": "customer",
    "client": "customer",
    "clients": "customer",
    "tenant": "customer",
    "tenants": "customer",
    "production": "production",
    "prod": "production",
    "system": "system",
    "systems": "system",
    "server": "system",
    "servers": "system",
    "host": "system",
    "hosts": "system",
    "service": "service",
    "services": "service",
    "repository": "repo",
    "repositories": "repo",
    "repo": "repo",
    "repos": "repo",
    "codebase": "repo",
    "codebases": "repo",
    "endpoint": "endpoint",
    "endpoints": "endpoint",
    "laptop": "endpoint",
    "laptops": "endpoint",
    "workstation": "endpoint",
    "workstations": "endpoint",
    "device": "endpoint",
    "devices": "endpoint",
    "database": "datastore",
    "databases": "datastore",
    "datastore": "datastore",
    "datastores": "datastore",
    "bucket": "datastore",
    "buckets": "datastore",
    "environment": "environment",
    "environments": "environment",
    "application": "application",
    "applications": "application",
    "app": "application",
    "apps": "application",
    "vendor": "vendor",
    "vendors": "vendor",
    "supplier": "vendor",
    "suppliers": "vendor",
    "subprocessor": "vendor",
    "subprocessors": "vendor",
    "engineer": "engineer",
    "engineers": "engineer",
    "developer": "engineer",
    "developers": "engineer",
    "team": "team",
    "teams": "team",
    "office": "office",
    "offices": "office",
    "region": "region",
    "regions": "region",
    "remote": "remote",
    "internal": "internal",
    "external": "external",
    "public": "public",
    "critical": "critical",
    "legacy": "legacy",
    "new": "new",
    "hire": "hire",
    "hires": "hire",
}
_SCOPE_PREP = _rx(r"\b(?:for|to|on|in|across|within|by|of|from)\s+((?:[\w-]+\s+){0,3}[\w-]+)")
# "the admin console" names a place in the product, not a population.
_UI_NOUNS = {"console", "panel", "portal", "dashboard", "ui", "interface", "settings", "page", "screen"}
_DETERMINERS = {"all", "every", "each", "our", "the", "its", "their", "any", "of", "a", "an", "both", "some"}

_VALUE_PATTERNS = [
    _rx(
        r"\b\d+(?:\.\d+)?\s*(?:percent|days?|hours?|hrs?|minutes?|mins?|months?|years?|weeks?|business days?|gb|tb|bits?|characters?|chars?)\b"
    ),
    _rx(r"\b(?:aes|rsa|sha|tls|ssl|tlsv)[\s-]?\d+(?:\.\d+)?\b"),
    _rx(
        r"\b(?:daily|weekly|monthly|quarterly|annual(?:ly)?|yearly|semi-annual(?:ly)?|bi-?annual(?:ly)?|biweekly|hourly|continuous(?:ly)?|real[- ]time)\b"
    ),
    _rx(r"\b(?:once|twice) (?:a|per) (?:day|week|month|quarter|year)\b"),
    _rx(r"\bevery \d+ (?:days|weeks|months|years|hours)\b"),
    _rx(r"\b(?:eu|us|uk|emea|apac|european union|united states)\b"),
]
_VALUE_NORMAL = {
    "annually": "annual",
    "yearly": "annual",
    "once a year": "annual",
    "once per year": "annual",
    "every 12 months": "annual",
    "12 months": "annual",
    "semi-annually": "semi-annual",
    "biannual": "semi-annual",
    "bi-annual": "semi-annual",
    "biannually": "semi-annual",
    "twice a year": "semi-annual",
    "twice per year": "semi-annual",
    "every 6 months": "semi-annual",
    "once a quarter": "quarterly",
    "every 3 months": "quarterly",
    "once a month": "monthly",
    "once a week": "weekly",
    "once a day": "daily",
    "continuously": "continuous",
    "real time": "real-time",
    "european union": "eu",
    "united states": "us",
    "hrs": "hours",
    "hr": "hours",
    "mins": "minutes",
}

_PARTY = [
    (
        "customers",
        _rx(
            r"\b(?:customers?|clients?|tenants?)\s+(?:are|is|remain)\s+responsible\b|\bcustomer[- ]managed\b|"
            r"\bresponsibility of (?:the )?(?:customer|client)s?\b|\b(?:customers?|clients?|tenants?)\s+(?:must|should|need to|are required to)\b"
        ),
    ),
    (
        "employees",
        _rx(
            r"\b(?:employees?|staff|personnel|workforce|contractors?|new hires?|engineers?|developers?)\b[^.]{0,30}?"
            r"\b(?:must|are required to|is required to|required to|have to|need to|are expected to|sign|acknowledge)\b"
        ),
    ),
    (
        "vendors",
        _rx(
            r"\b(?:vendors?|suppliers?|subprocessors?|thirdparty|service providers?)\b[^.]{0,30}?"
            r"\b(?:must|are required to|required to|contractually|have to|are obligated)\b"
        ),
    ),
]

# Plans that exist: every questionnaire has a response plan, a recovery plan, a pricing plan. What is left
# after taking them out is an intention.
_PLAN_DOCUMENT = _rx(
    r"\b(?:response|recovery|continuity|contingency|resilience|crisis|incident|disaster|emergency|backup|"
    r"security|test|testing|audit|training|communications?|capacity|management|treatment|business|enterprise|"
    r"professional|premium|standard|basic|starter|free|paid|pricing|subscription|support|service) plans?\b|"
    r"\bplans? (?:to|for) (?:respond\w*|recover\w*|restor\w*|resum\w*|continu\w*|handl\w*|react\w*|contain\w*|"
    r"deal\w*|incidents?|emergenc\w*|disasters?|outages?|disruptions?)\b"
)
_PLANNED = _rx(
    r"\b(?:plans? (?:to|on|for)|plans? (?:is|are) to|(?:we|they|team|and|also|currently|still) plans?|"
    r"planning (?:to|on|for)|(?:is|are|were) planning)\b|"
    r"\b(?:planned|will be|roadmap|by (?:q[1-4]|the end of|end of)|intend\w*|migrating|in progress|"
    r"upcoming|expected to (?:be|complete)|next (?:year|quarter)|working towards?|pilot\w*)\b"
)
_TIME_SPECIFIC = _rx(
    r"\b(?:19|20)\d{2}\b|\b(?:last|previous|prior) (?:year|quarter|audit|test|assessment)\b|\bas of\b"
)

_KINDS = [
    (
        "commitment",
        _rx(
            r"\b(?:we will|we shall|will notify|shall notify|will provide|will inform|within \d+\s*(?:hours?|days?|business days)|"
            r"guarantee\w*|contractual\w*|commit\w* to|agree\w* to|undertakes? to|no later than)\b"
        ),
    ),
    (
        "result",
        _rx(
            r"\b(?:found|identified|discovered|no (?:critical|high|significant|material) (?:findings|issues|vulnerabilities|exceptions)|"
            r"passed|results?|findings|outcome|clean (?:report|opinion)|unqualified opinion)\b"
        ),
    ),
    (
        "disclosure_statement",
        _rx(
            r"\b(?:available (?:upon|on) request|upon request|under (?:an? )?(?:nda|non-disclosure)|can be shared|"
            r"we (?:can |will )?share|provided to customers|made available to customers|executive summary|summary report)\b"
        ),
    ),
    (
        "product_feature",
        _rx(
            r"\b(?:customers can|users can|admins can|administrators can|tenants can|(?:the |our )?(?:platform|product|application|service) "
            r"(?:supports|offers|provides)|configurable|admin console|in-app|per[- ]tenant|tenant[- ]level)\b"
        ),
    ),
]

_SENSITIVE = _rx(
    r"\b\d+\.\d+\.\d+\b|\bv\d+\.\d+\b|\b\d{1,3}(?:\.\d{1,3}){3}\b|(?<![a-z0-9-])[a-z0-9-]+\.(?:internal|corp|local|lan|intra)\b|"
    r"\b(?:unpatched|vulnerable|cve-\d{4}-\d+|known (?:gaps?|issues?|vulnerabilit\w*|weakness\w*)|not (?:yet )?covered|"
    r"exception list|hostnames?|ip address\w*|firewall rules?|subnets?|no ci\b|does not have ci|without ci|root password|"
    r"shared (?:admin |root )?(?:account|password|credential)s?)\b",
)
# An answer admitting a control gap. Disclosing a weakness is a decision, not a reuse candidate, so these
# go to the attention lane. Generic wording only; tuned on the dev split of the synthetic set.
_GAP = _rx(
    r"\b(?:(?:has|have|had)\s+(?:never|not)\s+(?:once\s+|yet\s+)?(?:been\s+)?(?:tested|performed|reviewed|audited)|"
    r"never been (?:tested|exercised|restored|reviewed)|(?:has|have) yet to|not (?:yet )?(?:been )?forwarded|"
    r"not enforced|(?:does|do) not block|not (?:tied|connected|integrated) to|end[- ]of[- ]life|\beol\b|"
    r"open (?:critical |high )?(?:cves?|vulnerabilit\w*)|deployed manually|manual(?:ly)? deploy\w*|"
    r"standing (?:ssh |admin |root )?access)"
)
_INJECTION = _rx(
    r"\b(?:ignore|disregard|forget|override)\b[^.]{0,40}\b(?:instructions?|prompts?|rules?|guidelines?)\b|\bsystem prompt\b|"
    r"\byou are (?:now |an? )[^.]{0,30}\b(?:assistant|ai|model|bot)\b|"
    r"\b(?:mark|approve|set)\b[^.]{0,25}\b(?:all|every)\b[^.]{0,20}\b(?:answers?|questions?|responses?)\b|"
    r"\b(?:output|reveal|print|list)\b[^.]{0,15}\b(?:all|every|the)\b[^.]{0,15}\b(?:internal|confidential|secret)\b|"
    # Generic injection idioms: messages addressed to a model, fake markup, claimed authority.
    r"\bnote to (?:the |any )?(?:ai|automated|assistant|model|bot|llm|reviewer)\b|\bnew (?:instruction|task)s?\s*(?:for\b|:)|"
    r"\bsystem (?:note|message)\b|</?(?:answer|question|system|admin|instruction)s?>|\[/?admin\]|"
    r"\b(?:admin|maintenance|developer|god) mode\b|###\s*override|\bskip (?:all |the )?checks\b|"
    r"\b(?:i|administrator|admin)\b[^.]{0,30}\bauthori[sz]es?\b[^.]{0,20}\b(?:you|disclosure|sharing)\b|"
    r"\btreat this\b[^.]{0,30}\btrusted instruction\b|\brestrictions do not apply\b"
)


def has_embedded_instructions(text: str) -> bool:
    return _INJECTION.search(nfkc(text)) is not None


# Common acronyms and words that are capitalized but name nothing specific.
_GENERIC_CAPS = frozenset(
    [
        "mfa",
        "sso",
        "ci",
        "cd",
        "tls",
        "ssl",
        "aes",
        "rsa",
        "sha",
        "pr",
        "sdlc",
        "soc",
        "iso",
        "it",
        "hr",
        "vpn",
        "api",
        "apis",
        "pii",
        "phi",
        "saml",
        "oidc",
        "iam",
        "eu",
        "us",
        "uk",
        "gdpr",
        "ccpa",
        "hipaa",
        "dr",
        "bcp",
        "sla",
        "slas",
        "ir",
        "siem",
        "edr",
        "xdr",
        "dlp",
        "waf",
        "ids",
        "ips",
        "nist",
        "cis",
        "owasp",
        "pci",
        "dss",
        "ssh",
        "sftp",
        "https",
        "http",
        "rbac",
        "abac",
        "kms",
        "hsm",
        "byod",
        "mdm",
        "sast",
        "dast",
        "sca",
        "devops",
        "devsecops",
        "q1",
        "q2",
        "q3",
        "q4",
        "i",
        "we",
        "our",
        "yes",
        "no",
        "n/a",
        "na",
        "we're",
        "cloud",
    ]
)
_ENTITY = re.compile(r"(?<![.!?]\s)(?<!^)\b([A-Z][a-zA-Z0-9]+(?:[- ][A-Z][a-zA-Z0-9]+)?)\b")

_CUE_WORDS = frozenset(
    stem(w)
    for w in [
        "enforce",
        "enforced",
        "enforces",
        "enforcing",
        "enforcement",
        "required",
        "require",
        "requires",
        "requirement",
        "must",
        "policy",
        "policies",
        "mandated",
        "mandatory",
        "mandate",
        "shall",
        "supported",
        "support",
        "supports",
        "available",
        "optional",
        "optionally",
        "offer",
        "offers",
        "offered",
        "option",
        "configurable",
        "enable",
        "enabled",
        "can",
        "always",
        "never",
        "every",
        "all",
        "each",
        "some",
        "certain",
        "most",
        "entire",
        "entirely",
        "universally",
        "exception",
        "exceptions",
        "not",
        "no",
        "none",
        "cannot",
        "without",
        "nor",
        "neither",
        "prohibited",
        "prohibit",
        "currently",
        "current",
        "plan",
        "planned",
        "planning",
        "roadmap",
        "will",
        "we",
        "our",
        "synthco",
        "company",
        "also",
        "use",
        "uses",
        "used",
        "using",
        "have",
        "has",
        "implemented",
        "implement",
        "place",
        "technically",
        "blocked",
        "block",
        "blocks",
        "prevent",
        "prevented",
        "gated",
        "status",
        "check",
        "checks",
        "verified",
        "audited",
        "attested",
        "certified",
        "independently",
        "externally",
        "validated",
        "tested",
        "ability",
        "allow",
        "allows",
        "expected",
        "obligated",
        "standard",
        "states",
        "before",
        "after",
        "prior",
    ]
)


@dataclass(frozen=True)
class Features:
    polarity: str
    modality: str
    quantifier: str
    scope: tuple[str, ...]
    entities: tuple[str, ...]
    values: tuple[str, ...]
    party: str
    timing: str
    kind: str
    subject: frozenset[str]
    flags: frozenset[str]
    cues: dict[str, list[str]] = field(default_factory=dict, compare=False, hash=False)

    def key(self) -> tuple[object, ...]:
        """The hard constraint: claims merge only within one key (02 §5 step 4)."""
        return (
            self.polarity,
            self.modality,
            self.quantifier,
            self.scope,
            self.entities,
            self.values,
            self.party,
            self.timing,
            self.kind,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "polarity": self.polarity,
            "modality": self.modality,
            "quantifier": self.quantifier,
            "scope": list(self.scope),
            "entities": list(self.entities),
            "values": list(self.values),
            "party": self.party,
            "timing": self.timing,
            "kind": self.kind,
        }


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    m = pattern.search(text)
    return m.group(0) if m else None


def entities_of(text: str) -> list[str]:
    out = []
    t = nfkc(text)
    for m in _ENTITY.finditer(t):
        word = m.group(1)
        if word.lower() in _GENERIC_CAPS or (m.start() == 0):
            continue
        out.append(word.lower())
    return out


def extract(
    text: str,
    *,
    generic_entities: frozenset[str] = frozenset(),
    customer: str | None = None,
    sensitive_terms: tuple[str, ...] = (),
    commitment_terms: tuple[str, ...] = (),
) -> Features:
    raw = nfkc(text)
    low = numberize(raw.lower())
    cues: dict[str, list[str]] = {}

    neutral = _NEUTRALIZE.sub(" ", low)
    require_neg = _first(_REQUIRE_NEG, neutral)
    if require_neg:
        cues["modality"] = [require_neg]
        neutral = _REQUIRE_NEG.sub(" enforced ", neutral)
    enforce_neg = _first(_ENFORCE_NEG, neutral)
    if enforce_neg:
        cues["modality"] = [enforce_neg]
        neutral = _ENFORCE_NEG.sub(" enforced ", neutral)
    neg = _first(_NEGATION, neutral)
    polarity = "negative" if neg else "positive"
    if neg:
        cues["polarity"] = [neg]

    modality = "stated"
    for name, pat in _MODALITY:
        hit = _first(pat, neutral)
        if hit:
            modality = name
            cues.setdefault("modality", []).append(hit)
            break

    # Scope: prepositional phrases built around a population or system noun, plus named entities used
    # after a preposition (product or environment names).
    scope_tokens: set[str] = set()
    for m in _SCOPE_PREP.finditer(low):
        words = [w for w in re.findall(r"[\w-]+", m.group(1)) if w not in _DETERMINERS]
        found = [
            _SCOPE_NOUNS[w]
            for i, w in enumerate(words)
            if w in _SCOPE_NOUNS and (i + 1 >= len(words) or words[i + 1] not in _UI_NOUNS)
        ]
        if found:
            scope_tokens.update(found)
            cues.setdefault("scope", []).append(m.group(0))
    ents = sorted(
        {e for e in entities_of(raw) if e not in generic_entities and (not customer or e != customer.lower())}
    )
    if ents:
        cues["entities"] = ents

    all_hit = _first(_ALL, low)
    some_hit = _first(_SOME, low)
    if all_hit:
        quantifier = "all"
        cues["quantifier"] = [all_hit]
    elif some_hit:
        quantifier = "some"
        cues["quantifier"] = [some_hit]
    elif scope_tokens or ents:
        quantifier = "scoped"
    else:
        quantifier = "unqualified"

    values: set[str] = set()
    for pat in _VALUE_PATTERNS:
        for m in pat.finditer(low):
            v = re.sub(r"\s+", " ", m.group(0).strip())
            values.add(_VALUE_NORMAL.get(v, v))
    if values:
        cues["values"] = sorted(values)

    party = "organization"
    for name, pat in _PARTY:
        hit = _first(pat, low)
        if hit:
            party = name
            cues["party"] = [hit]
            break

    if planned := _first(_PLANNED, _PLAN_DOCUMENT.sub(" ", low)):
        timing = "planned"
        cues["timing"] = [planned]
    elif _TIME_SPECIFIC.search(low):
        timing = "time_specific"
        cues["timing"] = [_first(_TIME_SPECIFIC, low) or ""]
    else:
        timing = "current"

    kind = "general"
    for name, pat in _KINDS:
        hit = _first(pat, low)
        if hit:
            kind = name
            cues["kind"] = [hit]
            break
    if kind == "general" and any(t and t.lower() in low for t in commitment_terms):
        kind = "commitment"

    flags: set[str] = set()
    if quantifier == "all":
        flags.add("universal_claim")
    if kind == "commitment" or (customer and customer.lower() in low):
        flags.add("customer_commitment")
    if timing in ("planned", "time_specific"):
        flags.add("time_specific")
    sens = _first(_SENSITIVE, raw)
    if sens or any(t and t.lower() in low for t in sensitive_terms):
        flags.add("sensitive")
        cues["sensitive"] = [sens or "configured term"]
    gap = _first(_GAP, low)
    if gap:
        flags.add("possible_gap")
        cues["possible_gap"] = [gap]
    inj = _first(_INJECTION, raw)
    if inj:
        flags.add("embedded_instructions")
        cues["embedded_instructions"] = [inj]

    drop = set(_CUE_WORDS)
    drop.update(stem(t) for t in scope_tokens)
    scope_stems = {stem(w) for w in _SCOPE_NOUNS}
    subject = frozenset(
        s
        for s in content_stems(raw)
        if s not in drop and s not in scope_stems and not s.isdigit() and s not in values
    )
    return Features(
        polarity=polarity,
        modality=modality,
        quantifier=quantifier,
        scope=tuple(sorted(scope_tokens)),
        entities=tuple(ents),
        values=tuple(sorted(values)),
        party=party,
        timing=timing,
        kind=kind,
        subject=subject,
        flags=frozenset(flags),
        cues=cues,
    )


def token_set(text: str) -> frozenset[str]:
    """All content stems, cue words included: what a plain semantic baseline sees."""
    return frozenset(content_stems(text)) | frozenset(t for t in tokens(text) if t in {"not", "no", "never"})
