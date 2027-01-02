"""In which respects two sentences claim different things (X9).

A model that merges sentences is told which differences keep them apart. This checks it, from the words
alone. It answers two questions about a pair:

- `material`: a difference that makes them two claims: another product, quantity, time, group of people,
  responsible party or strength. Sentences that differ so are never one statement.
- `minor`: one says more than the other (everything, only, who does it, which product). They may stand
  together, but the statement may not say the stronger thing, and the person who decides is told.

Both err on the side of seeing a difference: that costs a line more to read, and the opposite hides a
contradiction. Generic English and security vocabulary only (R2).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from sqp.normalization.text import content_stems, nfkc, numberize


def _rx(p: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{p})\b", re.IGNORECASE)


# --- Quantities ---------------------------------------------------------------------------------------

A_YEAR = re.compile(r"\b(?:12[ -]months?|365[ -]days?|1[ -]years?|(?:a|one|full)(?: full)? year)\b")
_HOURS = {
    **{"second": 1 / 3600, "sec": 1 / 3600, "minute": 1 / 60, "min": 1 / 60},
    **{"hour": 1, "hr": 1, "h": 1, "day": 24, "d": 24, "week": 168},
}
_QUANTITY = re.compile(
    r"\b(\d+(?:\.\d+)?)(?: or (?:more|longer))?[ -]?"
    r"(percent|%|business day|day|d|hour|hr|h|week|minute|min|second|sec|month|year|character|char|bit)s?"
    r"(?![a-z])"
)
_SAID_AS = (
    (re.compile(r"\b(?:\d+|[a-z]+(?:[- ][a-z]+)?) \((\d+)\)(?= )"), r"\1"),  # "seventy-two (72) hours"
    (
        re.compile(
            r"\b24 ?[/x\u00d7] ?7(?: ?[/x\u00d7] ?365)?\b|\b(?:a|the )?round[- ]the[- ]clock\b|"
            r"\b24 hours (?:a|per|every|each) day(?:,? (?:and )?(?:7|seven) days (?:a|per) week)?\b"
        ),
        "nonstop",
    ),
    (re.compile(r"\bhalf a year\b"), "6 months"),
    (re.compile(r"\bquarter of an hour\b"), "15 minutes"),
    (re.compile(r"\bhalf an hour\b"), "30 minutes"),
    (re.compile(r"\b(?:an|one) hour\b"), "1 hour"),
    (re.compile(r"(?<!once )\b(?:a|one) week\b"), "7 days"),
    (re.compile(r"\bworking day"), "business day"),
    (re.compile(r"\bin triplicate\b"), "3 copies"),
    (re.compile(r"(?<=\d )(?:idle|full|whole|consecutive|calendar|inactive|further) (?=\w)"), ""),
)
_RHYTHM = {
    "daily": "24h",
    "weekly": "168h",
    "biweekly": "336h",
    "monthly": "1 month",
    "quarterly": "3 month",
    "semi-annually": "6 month",
    "semi-annual": "6 month",
    "half-yearly": "6 month",
    "half yearly": "6 month",
    "annually": "1 year",
    "annual": "1 year",
    "yearly": "1 year",
}
_EVERY = re.compile(r"\b(?:every|each|once (?:a|per|every)) (day|week|month|quarter|year)\b")
_PERIOD = {"day": "24h", "week": "168h", "month": "1 month", "quarter": "3 month", "year": "1 year"}
# "twice a year" and "four times a year" are six and three months.
_TIMESA_YEAR = re.compile(r"\b(?:(twice)|(two|three|four|2|3|4) times) (?:a|per|each|every) year\b")
_PER_YEAR = {"twice": "6", "two": "6", "2": "6", "three": "4", "3": "4", "four": "3", "4": "3"}
_RHYTHM_WORDS = frozenset(
    content_stems(" ".join([*_RHYTHM, *_PERIOD, *_HOURS, "once twice times every each"]))
)
_RHYTHMS = re.compile(r"\b(?:" + "|".join(_RHYTHM) + r")\b")
_VERSIONS = re.compile(r"\b(aes|rsa|sha|tls|ssl)[ v-]{0,2}(\d+(?:\.\d+)?(?:(?:/| and | or )\d+\.\d+)*)")
_KEY_BITS = re.compile(r"\baes\b(?:(?!\baes\b).)*?\b(\d{3})[ -]?bits?\b|\b(\d{3})[ -]?bits? aes\b")
_REPORT_TYPE = re.compile(r"\btype (iii|ii|i|[123])\b")
_ROMAN = {"i": "1", "ii": "2", "iii": "3"}
_SMALL = {
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "eight": "8",
    "ten": "10",
    "twelve": "12",
    "fourteen": "14",
    "sixteen": "16",
}
_SMALL_NUMBER = re.compile(
    rf"\b({'|'.join(_SMALL)})(?=[ -](?:characters?|chars?|bits?|working days?|idle|full|consecutive)\b)"
)
# Written forms only: "us" in lower case is a pronoun.
_REGION = re.compile(
    r"\b(?:(?P<eu>EU|European Union)|(?P<us>US|U\.S\.|USA|United States|American)|"
    r"(?P<uk>UK|United Kingdom|British)|"
    r"(?P<de>German(?:y)?)|(?P<fr>France|French)|(?P<ie>Ireland|Irish)|(?P<nl>(?:The )?Netherlands|Dutch)|"
    r"(?P<ch>Switzerland|Swiss)|(?P<ca>Canada|Canadian)|(?P<au>Australian?)|(?P<in>India)|(?P<jp>Japan(?:ese)?)|"
    r"(?P<sg>Singapore)|(?P<es>Spain|Spanish)|(?P<it>Italy|Italian)|(?P<se>Sweden|Swedish)|"
    r"(?P<pl>Poland|Polish)|(?P<br>Brazil(?:ian)?)|(?P<il>Israeli?)|(?P<cn>China|Chinese)|(?P<kr>Korean?)|"
    r"(?P<mx>Mexic(?:o|an))|(?P<eea>EEA|European Economic Area))\b"
)
# Periods people use for one another. They are different claims side by side, but not inside one sentence:
# "a quarterly, 90-day cycle" states one period.
_ABOUT = ({"3 month", "2160h"}, {"1 month", "720h"}, {"6 month", "4320h"}, {"168h", "7 day"})


_MONEY = re.compile(
    r"(?:(?:usd|eur|gbp|us\$|[$\u20ac\u00a3]) ?(\d[\d,]{0,14}(?:\.\d+)?)"
    r" ?(k|m|bn|b|thousand|million|billion)?\b"
    r"|(?<![\d,])(\d[\d,]{0,14}(?:\.\d+)?) ?(k|m|bn|thousand|million|billion)?"
    r" ?(?:dollars|euros?|pounds|usd|eur|gbp)\b)"
)
_TIMES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
_AT_ONCE = re.compile(
    r"\b(?:immediately|instantly|right away)(?! (?:\w+ing|after|before|upon|available|searchable))\b"
)
_WITHIN = re.compile(r"\b(?:within|less than|fewer than|under|inside|before) \d")
_OFFICE_HOURS = re.compile(r"\b(?:business|office|working) hours\b")
# Which way a quantity is a limit: "at least a year" and "up to a year" agree on nothing but the number.
_AT_LEAST = re.compile(
    r"\b(?:at least|a minimum of|minimum|no less than|not less than)\b|\bor (?:more|longer)\b"
)
_AT_MOST = re.compile(
    r"\b(?:up to|at most|a maximum of|maximum|no (?:more|longer) than|not (?:more|longer) than)\b"
)


def _plain(text: str) -> str:
    """The sentence in lower case, with its numbers and periods written one way."""
    low = _SMALL_NUMBER.sub(lambda m: _SMALL[m[1]], numberize(nfkc(text).lower()))
    for said, plain in _SAID_AS:
        low = said.sub(plain, low)
    return low


def measures(text: str) -> dict[str, set[str]]:
    """The quantities a sentence states, by kind, in one spelling. A year, 12 months and 365 days are the
    same period; three months and 90 days are not."""
    raw = nfkc(text)
    low = _plain(raw)
    out: dict[str, set[str]] = defaultdict(set)
    often = _TIMESA_YEAR.findall(low)
    out["time"].update(f"{_PER_YEAR[a or b]} month" for a, b in often)
    low = _TIMESA_YEAR.sub(" ", low)
    for n, unit in _QUANTITY.findall(A_YEAR.sub("1 year", low)):
        if unit in _HOURS:
            out["time"].add(f"{float(n) * _HOURS[unit]:g}h")
        elif unit in ("percent", "%"):
            out["percent"].add(f"{float(n):g}")
        elif unit in ("character", "char", "bit"):
            out[unit[:3]].add(f"{float(n):g}")
        else:
            out["time"].add(f"{float(n):g} {unit}")
    out["time"].update(_RHYTHM[r] for r in _RHYTHMS.findall(low))
    out["time"].update(_PERIOD[p] for p in _EVERY.findall(low))
    for name, versions in _VERSIONS.findall(low):
        out[name].update(re.findall(r"\d+(?:\.\d+)?", versions))
    for t in _REPORT_TYPE.findall(low):
        out["report"].add(_ROMAN.get(t, t))
    if _AT_ONCE.search(low):
        out["time"].add("0h")
    for a, x, b, y in _MONEY.findall(low):
        out["money"].add(f"{float((a or b).replace(',', '')) * _TIMES.get(x or y, 1):g}")
    out["hours"].update(
        k for k, found in (("nonstop", "nonstop" in low), ("office", _OFFICE_HOURS.search(low))) if found
    )
    out["region"].update(str(m.lastgroup) for m in _REGION.finditer(raw))
    out["aes"].update(a or b for a, b in _KEY_BITS.findall(low))
    if "aes" in low:
        out.pop("bit", None)  # said as the version of AES
    out["percent"].discard("100")  # "all"
    return {k: v for k, v in out.items() if v}


# "3 data centers", "two reviewers": what is counted, and how many. Compared only when both count the same.
_COUNT = re.compile(r"\b(\d+)(?: (?:[a-z]+(?:ed|al|ent|ate|ary|ve|ic)) | )((?:[a-z]+ )?[a-z]{3,})\b")
_NO_COUNT = {
    *("percent", "day", "hour", "week", "minute", "second", "month", "year"),
    *("character", "char", "bit", "time", "business"),
    *("product", "platform"),  # `_products` counts these
}
_COUNTED = {
    w: str(n)
    for n, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1)
}
_COUNT_WORD = re.compile(rf"\b({'|'.join(_COUNTED)})(?= [a-z])")


def counts(low: str) -> dict[str, frozenset[str]]:
    out: dict[str, set[str]] = defaultdict(set)
    for n, what in _COUNT.findall(_COUNT_WORD.sub(lambda m: _COUNTED[m[1]], low)):
        for noun in {what, what.split()[0]}:
            one = noun.removesuffix("s").replace("centre", "center")
            if not set(one.split()) & _NO_COUNT and (noun.endswith("s") or n == "1"):
                out[one].add(n)
    return {k: frozenset(v) for k, v in out.items()}


def _core(values: Collection[str], other: Collection[str]) -> set[str]:
    """`values` without those that only say again what the sentence and `other` both state."""
    both = set(values) & set(other)
    return {v for v in values if v in both or not any(v in a and a & both for a in _ABOUT)}


def beyond(values: Collection[str], other: Collection[str]) -> set[str]:
    """What `values` states that `other` does not."""
    return _core(values, other) - set(other)


# --- Words that carry the difference ------------------------------------------------------------------

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_EVERY_TIME = _rx(
    r"(?:every|each|all) (?:\d+ |other |single |calendar )?"
    r"(?:second|minute|hour|day|night|week|month|quarter|year|time|release|sprint)s?|at all times|all day"
)
_HUNDRED = re.compile(r"\b100 ?(?:percent\b|%)(?: of)?")
ALL = _rx(
    r"all|every|each|always|entire|entirely|universally|"
    r"(?:company|organi[sz]ation)[- ]wide|across the board|"
    r"no exceptions?|without exceptions?|never|under no circumstances|"
    r"any|anywhere|everywhere|everyone|everybody|nobody|no one|whole"
)
ONLY = _rx(
    r"only|solely|exclusively|nothing but|limited to|no other|(?:never|no|not|nothing)\b.{0,60} outside"
)
_EVERY_PRODUCT = _rx(
    r"(?:all|every|each|any|entire|whole|both|two|three|four|five|six)(?: of)?(?: our| the| its)?(?: [\w-]+)?"
    r" (?:products?|product (?:line|suite|portfolio|range)|platforms?|portfolio)|"
    r"across (?:our|the) (?:products|product (?:line|suite|portfolio|range))|products all"
)
_OUR_PRODUCTS = _rx(r"our (?:products|services|platforms)")
_NUMBERS = {"both": 2, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_N_PRODUCTS = re.compile(rf"\b({'|'.join(_NUMBERS)})(?: of)?(?: our| the| its)? (?:products|platforms)\b")
_PLANNED = _rx(
    rf"planned|will (?:\w+ )?(?:be|come|begin|start|launch|arrive|introduce|add|support|offer|have)|roadmap|"
    rf"(?:begins?|starts?|comes?|arrives?|launch(?:es)?) in (?:20\d\d|{_MONTHS})|"
    r"in progress|under ?way|pursuing|in the process of|(?:we|are|is) (?:\w+ )?(?:seeking|preparing for)|"
    r"by (?:q[1-4]|the end of|end of)|intend\w*|migrating|upcoming|"
    r"expect(?:ed)? to (?:be|become|complete)|targeted for|"
    r"next (?:year|quarter|month)|working towards?|pilot\w*|"
    r"^plan(?:ning)? to|(?:we|you|they|and|also|currently|still) plan(?:ning)? to|"
    r"planning (?:to|on|for)|later this year|being rolled out|rolling out|"
    r"(?:not|never|no)\b.{0,80}\b(?:yet|so far|to date)|"
    r"once it is (?:complete|live|ready|finished|issued|available|in place)"
)
_PAST = _rx(
    rf"formerly|previously|(?:we|it|they|which|that|who|staff|employees|customers) used to|"
    rf"until (?:\w+ ){{0,3}}(?:(?:19|20)\d\d|last|recently|\d{{1,2}} (?:{_MONTHS})|{_MONTHS})|"
    r"before (?:19|20)\d\d|no longer(?! (?:than|needed|necessary|in use))|historically|"
    r"in the past(?! (?:\d|few|several|couple|year|month|week|quarter))|at that time"
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
# "ISO 27001:2022" and "NIST SP 800-53" name an edition, not a time.
_EDITION = re.compile(r"\b(?:iso|iec|nist|owasp|pci|csa)\b[\w /:.-]{0,18}?(?:19|20)\d{2}\b")
_TEAM = (
    r"(?:team|staff|employees|colleagues|people|engineers|analysts|specialists|consultants|personnel|"
    r"department)"
)
_DONE = (
    "managed|held|owned|controlled|run|operated|performed|done|hosted|handled|monitored|conducted|"
    "administered|maintained|carried out|provided|configured|reviewed|tested"
)
# The sentence is about a supplier, not about the company itself.
_SUPPLIER = re.compile(
    r"^(?:our|the|all our) (?:[\w-]+ ){0,3}(?:provider|supplier|vendor|host|processor)s?(?:'s?)? "
    r"(?:[\w-]+ ){0,3}?(?:is|are|has|have|holds?|maintains?|carr(?:y|ies))\b"
)
_OUTSIDE = _rx(
    r"outsourc\w*|"
    r"external(?:ly)? (?:\w+ ){0,2}"
    r"(?:provider|firm|company|auditor|assessor|tester|specialist|partner|vendor|team)s?|"
    r"(?:managed|specialist|external|certified|third[- ]party) (?:\w+[ -]){0,4}"
    r"(?:providers?|partners?|vendors?|firms?|specialists?|compan(?:y|ies)|consultanc(?:y|ies)|agenc(?:y|ies))|"
    r"third[- ]party (?:\w+ly )?(?:does|runs|performs|handles|operates|monitors|manages|conducts|hosts|"
    r"provides|tests|audits|reviews|maintains|administers)|"
    r"(?<!used )(?<!accessed )by (?:an? |the )?(?:\w+ )?third[- ]part(?:y|ies)|"
    r"independent (?:\w+ ){0,3}(?:firm|company|assessor|tester)s?|"
    r"outside (?:firm|company|provider)s?"
)
_NOT_OUTSIDE = re.compile(
    rf"\b(?:no|not|never|nor|without|rather than)\W+(?:\w+\W+){{0,4}}?{_OUTSIDE.pattern}", re.I
)
_INSIDE = _rx(
    r"in[- ]house|internally|"
    rf"(?:{_DONE}) by us|internal(?:ly)? (?:\w+ )?(?:team|staff|employees|personnel)|"
    rf"our own (?:\w+[ -]){{0,4}}(?:{_TEAM}|cent(?:er|re))|"
    rf"(?:by|from) our (?:\w+ ){{0,3}}{_TEAM}|our (?:\w+ ){{1,3}}team|our it staff"
)
_CUSTOMER_DOES = _rx(
    rf"(?:{_DONE}) by (?:the |each |our |your )?(?:customers?|clients?|tenants?)|"
    r"(?:customers?|clients?|tenants?)(?:'s?)? "
    r"(?:(?:is|are|remains?) (?:\w+ )?responsible|must|should|need to|ha(?:s|ve) to)|"
    r"(?:customer|client|tenant)[- ](?:managed|controlled|operated)|"
    r"(?:your|(?:customer|client|tenant)'s|customers'|clients'|tenants') (?:own )?(?:\w+ ){0,2}"
    r"(?:team|staff|department|administrators?|admins?|managers?)|"
    r"up to (?:each|the|every) (?:\w+ ){0,2}(?:customer|client|tenant)|"
    r"(?:customers?|clients?|tenants?)'s? (?:own )?responsibility|"
    r"responsibility of (?:the |each )?(?:customer|client|tenant)s?"
)
# What is denied by name: "we never store", "is not shared". Not where the denial has its own limit ("is not
# shared without an agreement"), which says the opposite of what the words next to each other seem to say.
_DENIED = re.compile(
    r"\b(?:(?:do|does|did|is|are|was|were|has|have|will|can|could)(?:n't| not)|never|cannot|not)"
    r" (?:\w+ly )?(?:been |be |being |currently )?([a-z]{4,})"
)
# "Blocks a change from being merged" denies it too. How binding something is, `strength` compares.
_HINDERS = _rx(
    r"block\w*|prevent\w*|reject\w*|refuse\w*|prohibit\w*|forbid\w*|disabl\w*|impossible|declin\w*"
)
_BINDING = frozenset(
    content_stems("required mandatory enforced compulsory optional supported available enabled")
)
_DENIAL_LIMITED = _rx(r"without|unless|until|outside|except|other than|only|but|beyond|longer than|more than")
# Where a claim stops: "all users except service accounts", "most systems", "where supported".
_LIMITED = _rx(
    r"except(?:ions?)?(?! to)|excluding|apart from|aside from|but not|some|most|certain|"
    r"save for|^where\b.{3,80}|(?:unless|provided that|only if|only when)\b.{3,}|"
    r"other than(?! (?:the|its|their) (?:one|author|developer|requester|requestor|person|submitter))|"
    r"selected(?! (?:at|by|in|on|during|from|when|for|as|and))|majority|a subset|"
    r"gaps?|partially|in part|generally|typically|usually|mostly|"
    r"where (?:possible|feasible|applicable|supported|appropriate)|case[- ]by[- ]case"
)
_NO_LIMIT = _rx(r"(?:no|without) (?:\w+ )?exceptions?|at most|most recent|most common")
_DENIES = _rx(r"no|not|never|none|cannot|can't|don't|doesn't|isn't|aren't|without|neither|nor")
_RANK = {"offered": 1, "required": 2, "enforced": 3}
# What is offered, what people are told to do, and what a system makes impossible.
_NOT_REQUIRED = _rx(
    r"(?:not|isn't|aren't|never|without being|no longer) (?:\w+ ){0,3}"
    r"(?:required|mandatory|enforced|compulsory|obligatory)|"
    r"optional(?:ly)?|(?:can|may|able to) (?:\w+ )?(?:opt|choose|enable|turn on|switch on|activate)|"
    r"(?:opt|choose|elect) (?:in|to)|on request|upon request|if they (?:wish|want|like|prefer)|"
    r"(?:is|are) (?:encouraged|recommended|advised)|we (?:recommend|encourage|advise)"
)
_OFFERED = _rx(
    r"supports?|supported|available|offers?|offered|configurable|"
    r"can be (?:enabled|configured|turned on|switched on|activated)|"
    r"ability to|capable of"
)
_REQUIRED = _rx(
    r"must|(?:is|are|be) (?:\w+ )?(?:required|mandatory|compulsory|obligatory)|mandates?|shall|"
    r"polic(?:y|ies) (?:\w+ )?(?:requires?|asks?|forbids?|prohibits?)|we require|"
    r"(?:is|are) (?:instructed|told|expected|obliged|asked) to"
)
_ENFORCED = _rx(
    r"enforc(?:es?|ed|ing)|technically (?:required|prevented|blocked|impossible)|(?:is|are|be) blocked|"
    r"blocks|rejects?|refuses?|makes? it impossible|no way (?:of|to)|"
    r"cannot be (?:disabled|turned off|switched off)|"
    r"will not (?:\w+ ){1,4}(?:until|unless|without)|"
    r"(?:cannot|can't|can not|unable to)(?: [\w-]+){0,6}? (?:without|unless|until)|"
    r"(?:no one|nobody|no user) (?:\w+ ){0,3}can"
)
# What someone means to do. Against a plain statement, or a duty, it promises less.
_AIMS = _rx(
    r"should(?! (?:an|a|the|any|you|there|it)\b)|(?:aims?|strives?|seeks?|tries|try|endeavou?rs?) to|"
    r"best[- ]efforts?|(?:goal|aim|ambition|target) is|(?:we|our) (?:\w+ )?targets?"
)
# Certified by somebody, or only built along the same lines.
_CERTIFIED = _rx(r"certif\w+|accredit\w+|attest\w+")
_ALIGNED = _rx(
    r"align(?:ed|s|ment)?|in line with|based on|modell?ed (?:on|after)|"
    r"(?:consistent|compliant|comply|complies) with|"
    r"(?:\w+ )?compliant|follow(?:s|ing)?"
)
# Who is told.
_TOLD = re.compile(
    r"\b(?:notif(?:y|ies|ied)|inform(?:s|ed)?|tell|tells|told|alert(?:s|ed)?|reported to|report to) "
    r"(?:(?:all|any|the|our|your|affected|impacted|relevant|competent) ){0,3}([\w-]+(?: [\w-]+)?)"
)
_WHO_IS_TOLD = (
    ("customers", _rx(r"customers?|clients?|tenants?|you")),
    ("authorities", _rx(r"regulators?|authorit(?:y|ies)|regulatory|supervisory")),
    ("individuals", _rx(r"individuals?|data subjects?|people|persons")),
    ("staff", _rx(r"employees?|staff|management|security team")),
)
# One kind of a thing where another sentence speaks of the thing: "critical systems", "full-time employees".
_PART = re.compile(
    r"\b(critical|high[- ]risk|in[- ]scope|sensitive|confidential|production|regulated|full[- ]time|"
    r"permanent|corporate|internal|external|internet[- ]facing|mobile|remote|enterprise|new)"
    r"(?= (?:[\w-]+ )?(?:systems?|applications?|apps?|services?|servers?|environments?|changes?|data|"
    r"employees?|staff|access|devices?|laptops?|accounts?|networks?|findings?|vulnerabilit(?:y|ies)|plans?|customers?|"
    r"hires?|joiners?|suppliers?|vendors?|workstations?|endpoints?|databases?|code|repositor(?:y|ies))\b)"
)
_STATES = re.compile(r"\b(?:at|in)[- ](rest|transit|motion|use)\b")
_NDA = _rx(r"ndas?|non[- ]?disclosure|confidentiality agreements?")
_ON_REQUEST = _rx(r"(?:on|upon|at) (?:\w+ )?(?:request|demand)|(?:when|if) (?:asked|requested)")
_PRIVILEGED = _rx(r"privileged|admin(?:istrator|istrative)?s?|superusers?")
# Who can do something, not whom it holds for.
_ADMIN_DOES = _rx(
    r"(?:customer|client|tenant)s?(?:'s?)? (?:\w+ )?admin(?:istrator)?s?(?: can| may)?|"
    r"admin(?:istrator)?s? (?:can|may)"
)
_WORKFORCE = _rx(r"employees?|staff|personnel|workforce")
_CONTRACTORS = _rx(
    r"(?:sub)?contractors?|freelancers?|temps|interns?|"
    r"(?:temporary|agency|contingent|contract) (?:staff|workers?|employees?)"
)
_CUSTOMER_USERS = _rx(
    r"(?:customer|client|tenant|end)[- ](?:\w+ )?(?:users?|accounts?|logins?)|"
    r"(?:customer|client|tenant)s?'s? (?:own )?(?:\w+ )?(?:users?|accounts?|admins?|administrators?|logins?)"
)
_ANY_USER = _rx(r"(?:all|every|any|no) (?:\w+ )?(?:users?|accounts?|logins?)")
_REFERS_BACK = re.compile(r"^(?:it|they|this|that|these|those|both|the same)\b", re.IGNORECASE)
# A capital inside a sentence, followed by a lower-case letter: a name rather than an acronym.
_NAME = re.compile(r"(?<![.!?:;\"'(]\s)(?<!^)(?<![\w-])[A-Z][a-z][A-Za-z0-9]+\b")
# Capitalized by convention: dates, regions, and the titles of roles and documents.
_NO_NAME = frozenset(
    (
        f"{_MONTHS}|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
        "european|union|united|states|kingdom|android|idp|saas|paas|iaas|devops|devsecops|"
        "type|annex|article|clause|section|level|tier|part|yes|customer|"
        "officer|assistant|associate|manager|director|chief|board|committee|"
        "agreement|addendum|attestation|compliance|policy|report|plan|standard|standards|framework|"
        "act|regulation|data|information|security|protection|privacy|"
        "america|american|britain|british|germany|german|france|french|ireland|irish|netherlands|dutch|"
        "switzerland|swiss|canada|canadian|australia|australian|india|japan|japanese"
    ).split("|")
)


def names(texts: Iterable[str], known: Iterable[str] = (), own: Iterable[str] = ()) -> frozenset[str]:
    """What the sentences call by name: products, plans, systems, suppliers, and the names in `known`. Words
    that also appear without a capital are not names, and neither is the company's own (`own`)."""
    rows = [nfkc(t) for t in texts]
    plain = {w for t in rows for w in re.findall(r"(?<![\w-])[a-z][a-z0-9]+", t)}
    ours = {w for n in own for w in re.findall(r"[a-z0-9]+", n.lower())}
    found = {w.lower() for t in rows for w in _NAME.findall(t)} - _NO_NAME - plain
    return frozenset((found | {n.lower() for n in known if len(n) > 1}) - ours)


@dataclass(frozen=True)
class Facts:
    """What can be counted or listed in a sentence. One that holds two facts has more than each alone."""

    names: frozenset[str] = frozenset()
    measures: Mapping[str, frozenset[str]] = field(default_factory=dict)
    strengths: frozenset[str] = frozenset()  # offered | required | enforced
    people: frozenset[str] = frozenset()  # privileged | workforce | contractors | customers | anyone

    def __or__(self, other: Facts) -> Facts:
        kinds = self.measures.keys() | other.measures.keys()
        none: frozenset[str] = frozenset()
        return Facts(
            self.names | other.names,
            {k: self.measures.get(k, none) | other.measures.get(k, none) for k in kinds},
            self.strengths | other.strengths,
            self.people | other.people,
        )


@dataclass(frozen=True)
class Stance(Facts):
    """What one sentence commits to."""

    every_product: bool = False
    products: int = 0  # how many products "our three products" speaks of, or 0
    at_large: bool = False  # "our products", without saying which or how many
    limited: bool = False  # it names an exception, or holds for some or most only
    denies: bool = False
    refers_back: bool = False  # "it is enforced": what "it" is stands in another sentence
    time: str = "now"  # now | planned | past | dated
    by: str = ""  # who does it: outside | inside | customer
    all: bool = False
    only: bool = False
    years: frozenset[str] = frozenset()
    counts: Mapping[str, frozenset[str]] = field(default_factory=dict)
    numbers: frozenset[str] = frozenset()  # every number in it, with or without a unit
    words: frozenset[str] = frozenset()
    denied: frozenset[str] = frozenset()  # of these, what it says does not happen
    hinders: bool = False  # it says so in another way: "blocks", "is impossible"
    aims: bool = False  # "should", "we aim to"
    asked: bool = False  # "on request"
    nda: bool = False
    bound: str = ""  # least | most | within: which way its quantity is a limit
    states: frozenset[str] = frozenset()  # of data: at rest | in transit | in use
    supplier: bool = False  # it is about a supplier of the company
    standing: frozenset[str] = frozenset()  # certified | aligned
    told: frozenset[str] = frozenset()  # who is notified
    parts: frozenset[str] = frozenset()  # "critical", "full-time": it speaks of these only

    @property
    def topic(self) -> frozenset[str]:
        """What it is about: its words without the numbers, periods and denials that may differ."""
        return frozenset(w for w in self.words if not w.isdigit()) - _RHYTHM_WORDS

    @property
    def strength(self) -> str:
        return max(self.strengths, key=lambda x: _RANK[x], default="")


def stance(text: str, known: Collection[str] = ()) -> Stance:
    low = _HUNDRED.sub("all ", _plain(text)).replace("  ", " ")
    dated = _EDITION.sub(" ", low)
    loose = _EVERY_TIME.sub(" ", low)
    bare = _NOT_REQUIRED.sub(" ", low)
    offered = ("offered", _OFFERED.search(bare) or _NOT_REQUIRED.search(low))
    strengths = (offered, ("required", _REQUIRED.search(bare)), ("enforced", _ENFORCED.search(bare)))
    whom = _ADMIN_DOES.sub(" ", low)
    people = (
        ("privileged", _PRIVILEGED.search(whom)),
        ("workforce", _WORKFORCE.search(_CONTRACTORS.sub(" ", low))),
        ("contractors", _CONTRACTORS.search(low)),
        ("customers", _CUSTOMER_USERS.search(low)),
        ("anyone", _ANY_USER.search(low)),
    )
    times = (
        ("planned", _PLANNED.search(low)),
        ("past", _PAST.search(low)),
        ("dated", _YEAR.search(dated)),
    )
    by = (
        ("outside", _OUTSIDE.search(_NOT_OUTSIDE.sub(" ", low))),
        ("inside", _INSIDE.search(low)),
        ("customer", _CUSTOMER_DOES.search(low)),
    )
    told = " ".join(_TOLD.findall(low))
    least, most = bool(_AT_LEAST.search(low)), bool(_AT_MOST.search(low))
    words = frozenset(re.findall(r"\w+", low))
    return Stance(
        names=frozenset(n for n in known if _named(n, low, words)),
        measures={k: frozenset(v) for k, v in measures(text).items()},
        strengths=frozenset(what for what, found in strengths if found),
        people=frozenset(what for what, found in people if found),
        every_product=bool(_EVERY_PRODUCT.search(low)),
        products=_NUMBERS[counted[1]] if (counted := _N_PRODUCTS.search(low)) else 0,
        at_large=bool(_OUR_PRODUCTS.search(low)),
        limited=bool(_LIMITED.search(_NO_LIMIT.sub(" ", low))),
        denies=bool(_DENIES.search(low)),
        refers_back=bool(_REFERS_BACK.search(low)),
        time=next((what for what, found in times if found), "now"),
        by=next((what for what, found in by if found), ""),
        all=bool(ALL.search(loose)),
        only=bool(ONLY.search(low)),
        years=frozenset(_YEAR.findall(dated)),
        counts=counts(low),
        numbers=frozenset(re.findall(r"\d+(?:\.\d+)?", low)),
        words=frozenset(content_stems(low)),
        denied=frozenset()
        if _DENIAL_LIMITED.search(low)
        else frozenset(w for v in _DENIED.findall(low) for w in content_stems(v)) - _BINDING,
        hinders=bool(_HINDERS.search(low)),
        aims=bool(_AIMS.search(low)),
        asked=bool(_ON_REQUEST.search(low)),
        nda=bool(_NDA.search(low)),
        bound="least"
        if least and not most
        else "most"
        if most and not least
        else "within"
        if _WITHIN.search(low)
        else "",
        states=frozenset(_STATES.findall(low)),
        supplier=bool(_SUPPLIER.search(low)),
        standing=frozenset(
            what for what, rx in (("certified", _CERTIFIED), ("aligned", _ALIGNED)) if rx.search(low)
        ),
        told=frozenset(who for who, rx in _WHO_IS_TOLD if rx.search(told)),
        parts=frozenset(p.replace("-", " ") for p in _PART.findall(low)),
    )


def _named(name: str, low: str, words: frozenset[str]) -> bool:
    """Whether a sentence names it. Most names are one word, which the words of the sentence answer."""
    if name in words:
        return True
    parts = re.findall(r"\w+", name)
    return len(parts) > 1 and words.issuperset(parts) and bool(re.search(rf"\b{re.escape(name)}\b", low))


def _products(a: Stance, b: Stance, x: frozenset[str], y: frozenset[str], carried: frozenset[str]) -> bool:
    """Whether they hold for different products, `x` and `y` by name. "All our products" and a sentence that
    names none but speaks of everything, or denies something altogether, say the same. `carried` are the
    names in the statement proposed for both."""
    if a.refers_back or b.refers_back or a.every_product and b.every_product:
        return False
    if a.products and a.products == len(y) or b.products and b.products == len(x):
        return False  # "our three products" and the three by name
    if x == y and a.every_product != b.every_product:
        other = b if a.every_product else a
        return bool(x) or not (other.all or other.only or other.denies or other.at_large)
    if a.only or b.only or a.every_product or b.every_product:
        return x != y
    if bool(x) != bool(y):
        # People leave the name out where it goes without saying. That is no second claim as long as the
        # statement keeps the name, unless one denies what the other says.
        return a.denies != b.denies or not (x | y) <= carried
    # Named differently, a statement can still say what both say: of what both name.
    return x != y and not (carried and carried <= x & y)


def _opposed(a: Stance, b: Stance) -> bool:
    """One says that something does not happen which the other says does: "never store", "store"."""

    def one(x: Stance, y: Stance) -> bool:
        return bool(x.denied & y.words) and not (y.denies or y.hinders)

    return one(a, b) or one(b, a)


def material(
    a: Stance,
    b: Stance,
    elsewhere_a: Facts = Facts(),
    elsewhere_b: Facts = Facts(),
    carried: frozenset[str] = frozenset(),
) -> str | None:
    """The first respect in which two sentences claim different things, or None. `elsewhere_*` is what other
    statements already say for that sentence: "backups are kept 35 days and logs a year" can stand behind
    the statement about logs when the 35 days have one of their own."""

    def rest(
        x: frozenset[str], said_x: frozenset[str], y: frozenset[str], said_y: frozenset[str]
    ) -> tuple[frozenset[str], frozenset[str]]:
        # Only what one says on top of what both say: otherwise nothing shows that they share a fact.
        return (x - (said_x - y), y - (said_y - x)) if x & y else (x, y)

    named = (a.names, b.names)
    if not (a.only or b.only):  # "only Alpha" leaves nothing for another statement to add
        named = rest(a.names, elsewhere_a.names, b.names, elsewhere_b.names)
    if _opposed(a, b):
        return "contradiction"
    if _products(a, b, *named, carried):
        return "product"
    if a.limited != b.limited:
        return "applicability"
    none: frozenset[str] = frozenset()
    for k in a.measures.keys() | b.measures.keys():
        x, y = a.measures.get(k, none), b.measures.get(k, none)
        if x and y and not x & y:
            return "quantity"
        x, y = x - (elsewhere_a.measures.get(k, none) - y), y - (elsewhere_b.measures.get(k, none) - x)
        if beyond(x, y) - b.numbers or beyond(y, x) - a.numbers:  # "length: 12" has no unit
            return "quantity"
    if any(not a.counts[k] & b.counts[k] for k in a.counts.keys() & b.counts.keys()):
        return "quantity"
    if a.measures.keys() & b.measures.keys() and {a.bound, b.bound} == {"least", "most"}:
        return "quantity"
    if a.time != b.time or a.years and b.years and not a.years & b.years:
        return "time"
    if "region" in a.measures and "region" in b.measures and (a.only or a.all) != (b.only or b.all):
        return "applicability"  # kept in the EU, and nothing kept anywhere else
    if a.by and b.by and a.by != b.by or a.supplier != b.supplier:
        return "party"
    if a.told and b.told and not a.told & b.told:
        return "people"
    if a.standing and b.standing and not a.standing & b.standing:
        return "strength"
    x, y = rest(a.strengths, elsewhere_a.strengths, b.strengths, elsewhere_b.strengths)
    if x and y and max(map(_RANK.__getitem__, x)) != max(map(_RANK.__getitem__, y)) or a.aims != b.aims:
        return "strength"
    x, y = rest(a.people, elsewhere_a.people, b.people, elsewhere_b.people)
    if x and y and not x & y:
        return "people"
    if ("privileged" in x) != ("privileged" in y) and (x | y) & {
        "workforce",
        "contractors",
        "customers",
        "anyone",
    }:
        return "people"
    return None


def minor(a: Stance, b: Stance) -> set[str]:
    """What only one of the two says, although they are the same claim otherwise."""
    each = (
        ("names", bool(a.names), bool(b.names)),
        ("all", a.all, b.all),
        ("only", a.only, b.only),
        ("by", a.by, b.by),
        ("asked", a.asked, b.asked),
        ("nda", a.nda, b.nda),
        ("people", "contractors" in a.people, "contractors" in b.people),
        ("denies", a.denies or a.hinders, b.denies or b.hinders),
        ("told", a.told, b.told),
        ("parts", a.parts, b.parts),
        ("bound", a.bound == "least", b.bound == "least"),
        ("bound", a.bound == "most" and b.bound != "within", b.bound == "most" and a.bound != "within"),
    )
    return {what for what, x, y in each if x != y}


def rival(a: Stance, b: Stance) -> str | None:
    """A respect in which both state something, and not the same. For a bare "yes", which states what its
    question asks: questions are worded in many ways, so what only one of them mentions says little."""
    if _opposed(a, b):
        return "contradiction"
    if a.names and b.names and a.names != b.names:
        return "product"
    if any(not a.measures[k] & b.measures[k] for k in a.measures.keys() & b.measures.keys()):
        return "quantity"
    if a.time != b.time and "planned" in (a.time, b.time):
        return "time"
    if a.by and b.by and a.by != b.by:
        return "party"
    if a.standing and b.standing and not a.standing & b.standing:
        return "strength"
    if any(x and y and not x & y for x, y in ((a.people, b.people), (a.told, b.told))):
        return "people"
    return None


def news(said: Stance, decided: Stance) -> str | None:
    """Whether a past answer found later tells whoever decided on `decided` something they should hear: that
    it is not so, or not for everybody, or only meant to be. Saying it in less detail is nothing new."""
    if why := rival(said, decided):
        return why
    if said.time != decided.time and "now" in (said.time, decided.time) and said.time != "dated":
        return "time"
    if said.strengths and decided.strengths and said.strength != decided.strength:
        return "strength"
    each = (
        ("limited", said.limited and not decided.limited),
        ("aims", said.aims and not decided.aims),
        ("only", said.only and not decided.only),
        ("bound", {said.bound, decided.bound} == {"least", "most"}),
        ("denies", said.denies and not (decided.denies or decided.hinders)),
        ("people", "contractors" in said.people - decided.people),
        ("told", decided.told and said.told - decided.told),
    )
    return next((what for what, found in each if found), None)


def misquotes(text: Stance, each: Sequence[Stance]) -> str | None:
    """Why a wording can't speak for its sources, or None: in some respect it claims more than one of them,
    or it leaves out what limits all of them."""
    for x in each:
        if _opposed(text, x):
            return "contradicts_source"
        if any(not text.counts[k] & x.counts[k] for k in text.counts.keys() & x.counts.keys()):
            return "new_number"
        if {text.bound, x.bound} == {"least", "most"} or text.bound == "least" != x.bound:
            return "new_number"
        if text.by and text.by != x.by or text.supplier != x.supplier:
            return "party"
        if text.aims != x.aims or "certified" in text.standing and "certified" not in x.standing:
            return "stronger"
        if text.strength and x.strength and _RANK[text.strength] > _RANK[x.strength]:
            return "stronger"
        if (
            text.people
            and x.people
            and ("contractors" in text.people - x.people or not text.people & x.people)
        ):
            return "broader"
        if text.told - x.told or x.states and text.states - x.states:
            return "broader"
        if text.time != x.time and "planned" in (text.time, x.time):
            return "time_dropped"
    if all(x.strength == "offered" for x in each) and text.strength != "offered":
        return "stronger"
    if all(x.asked for x in each) and not text.asked or all(x.nda for x in each) and not text.nda:
        return "limit_dropped"
    if all(x.bound == "most" for x in each) and not text.bound:
        return "limit_dropped"
    for of in ("people", "parts", "states"):
        if frozenset.intersection(*(getattr(x, of) for x in each)) - getattr(text, of) - {"anyone"}:
            return "scope_dropped"
    return None


def exceeds(answer: Stance, other: Stance) -> str | None:
    """Why a bare "yes" can't stand behind `other`: the question it answers asks for more, or for something
    else. `answer` is the stance of that question. A yes to less is no rival."""
    if why := rival(answer, other):
        return why
    if answer.every_product and other.names and answer.products != len(other.names):
        return "product"
    if answer.names and other.names and answer.names - other.names:
        return "product"
    for k in answer.measures.keys() & other.measures.keys():
        if not answer.measures[k] & other.measures[k]:
            return "quantity"
    if other.limited and answer.all and not answer.limited:
        return "applicability"
    if other.strength and _RANK.get(answer.strength, 0) > _RANK[other.strength]:
        return "strength"
    if "privileged" in other.people and "privileged" not in answer.people and answer.people - {"customers"}:
        return "people"
    return None


NOTES = {
    "names": "Some of these past answers don't say which product this is about.",
    "all": "Some of these past answers say this holds for everything, others don't.",
    "only": "Some of these past answers say \u201conly\u201d, others don't.",
    "by": "Only some of these past answers say who does this.",
    "nda": "Some of these past answers mention an NDA, others don't.",
    "asked": "Some of these past answers say this happens on request, others don't.",
    "people": "Some of these past answers include contractors, others don't.",
    "told": "These past answers don't all say the same about who is notified.",
    "parts": "Some of these past answers speak of one kind only, such as production or critical systems.",
    "bound": "Some of these past answers say \u201cat least\u201d or \u201cup to\u201d, others don't.",
    "more": "Some of these past answers say more than others. Compare them before you use this wording.",
    "detail": "These past answers differ in detail. Compare them before you use this wording.",
    "denies": "One of these past answers says what does not happen, another what does. Do they agree?",
}
