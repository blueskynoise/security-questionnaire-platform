"""Text handling: canonical form, claim splitting, tokens.

Everything here is generic English processing. Nothing names an organization, product, customer or
vendor (R2: organization-specific terms are configuration, never built in).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from functools import lru_cache

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})
_WS = re.compile(r"\s+")

# Leading answer boilerplate: a bare choice word, or "see attached", carries no claim of its own. The
# choice itself is kept separately (it gives a choice-only answer its polarity).
# An answer word at the start ("Yes.", "No, we ...", "N/A -"). It must be followed by punctuation or the
# end of the text: "No user can sign in without MFA" keeps its "No" (dropping it would invert the claim).
_LEAD = re.compile(
    r"^(?:(?:yes|no|correct|confirmed|affirmative|n/?a|not applicable|partial(?:ly)?)"
    r"(?:\s*[.,:;!\u2013\u2014-]+\s*|\s*$))+",
    re.IGNORECASE,
)
_BOILERPLATE = re.compile(
    r"^(?:please\s+)?(?:see|refer to|reference)\s+(?:the\s+)?(?:attached|attachment|our\s+\w+(?:\s+\w+)?\s+(?:policy|document)|"
    r"response|answer|above|below)\b.*$|^(?:as above|same as above|n/?a|tbd|-+)$",
    re.IGNORECASE,
)

# Sentence ends: ". " followed by an upper-case letter or digit, a semicolon, a line break or a bullet.
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9])|;\s+|\s*\n+\s*(?:[-*•]\s+)?|^\s*[-*•]\s+")
# Inside a sentence, ", and we ..." / " and our ..." starts an independent clause.
_CLAUSE_SPLIT = re.compile(
    r",?\s+and\s+(?=(?:we|our|all|each|every|customers?|employees?|staff)\b)", re.IGNORECASE
)


def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(_QUOTES)


def canonical(text: str) -> str:
    """Lower case, normalized Unicode and whitespace, no trailing punctuation. Used for exact dedup."""
    t = _WS.sub(" ", nfkc(text).lower()).strip()
    return t.rstrip(" .!;:,")


def digest(text: str) -> str:
    return hashlib.sha256(canonical(text).encode()).hexdigest()


def strip_lead(text: str) -> str:
    return _LEAD.sub("", text.strip()).strip()


_OPENER = re.compile(r"^(?:because|since|as|and|but|so)\s+(?=\S)", re.IGNORECASE)


def as_sentence(text: str) -> str:
    """A clause on its own, as a sentence: the second half of a longer one starts in lower case or with the
    word that joined them. Names written in lower case on purpose (mTLS, s3) are left alone."""
    t = text.strip()
    if t[:1].islower():
        t = _OPENER.sub("", t)
    first = re.match(r"[a-z]+(?![\w./-]*[A-Z0-9._/])", t)
    return t[0].upper() + t[1:] if first else t


def is_boilerplate(text: str) -> bool:
    t = canonical(text)
    return not t or bool(_BOILERPLATE.match(t))


def split_sentences(text: str) -> list[str]:
    """The sentence step of split_claims alone (no clause splitting, no lead-word removal)."""
    return [p.strip() for p in _SENT_SPLIT.split(nfkc(text).strip()) if p and p.strip()]


# A clause that leans on the one before it: "..., and our in-house staff do it", "...; it is enforced". On its
# own it says nothing, and the first half without it says something else.
_LEANS = re.compile(r"\b(?:it|its|them|they|these|those|this|that one|do so|does so)\b", re.IGNORECASE)
_LEANS_FROM_START = re.compile(r"^(?:it|they|these|those|this)\b", re.IGNORECASE)
_LEAN_WORDS = 8  # a longer clause names what it is about


def _clauses(sentence: str) -> list[str]:
    """The independent clauses of a sentence, each with the clauses that lean on it."""
    out: list[str] = []
    start = 0
    for m in _CLAUSE_SPLIT.finditer(sentence):
        rest = _CLAUSE_SPLIT.split(sentence[m.end() :])[0]
        if len(_WORD.findall(rest.lower())) <= _LEAN_WORDS and _LEANS.search(rest):
            continue
        out.append(sentence[start : m.start()])
        start = m.end()
    return [*out, sentence[start:]]


def _sentences(text: str) -> list[str]:
    """Sentences, where what follows a semicolon stays with it if it only refers back."""
    out: list[str] = []
    end = 0
    for m in [*_SENT_SPLIT.finditer(text), None]:
        part = text[end : m.start() if m else None].strip()
        joined = end and text[:end].rstrip().endswith(";") and _LEANS_FROM_START.search(part)
        if part and joined and out:
            out[-1] = f"{out[-1]}; {part}"
        elif part:
            out.append(part)
        end = m.end() if m else end
    return out


def split_claims(text: str) -> list[str]:
    """Split an answer into candidate claims (sentences, then independent clauses), keeping wording."""
    out: list[str] = []
    body = nfkc(text).strip()
    for part in _sentences(body):
        for clause in _clauses(part):
            clause = strip_lead(clause.strip(" ,"))
            if clause and not is_boilerplate(clause) and len(_WORD.findall(clause)) >= 2:
                out.append(clause)
    return out


# --- Tokens ----------------------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*")

# Multi-word and abbreviation synonyms, applied to the lower-cased text before tokenizing. Generic
# security vocabulary only.
_PHRASES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(p), r)
    for p, r in [
        (r"\bmulti[\s-]?factor(?:\s+authentication)?\b", " mfa "),
        (r"\btwo[\s-]?factor(?:\s+authentication)?\b", " mfa "),
        (r"\b2fa\b|\b2-step verification\b|\btwo[\s-]step verification\b", " mfa "),
        (r"\bsingle[\s-]sign[\s-]on\b", " sso "),
        (r"\bcontinuous integration\b", " ci "),
        (r"\b(?:pull|merge) requests?\b|\bprs\b", " pr "),
        (r"\bpen(?:etration)?[\s-]?test(?:s|ing)?\b", " pentest "),
        (r"\bat[\s-]rest\b", " atrest "),
        (r"\bin[\s-]transit\b", " intransit "),
        (r"\bthird[\s-]part(?:y|ies)\b", " thirdparty "),
        (r"\bincident response\b", " incidentresponse "),
        (r"\bdisaster recovery\b", " dr "),
        (r"\bbusiness continuity\b", " bcp "),
        (r"\bleast[\s-]privilege\b", " leastprivilege "),
        (r"\bend[\s-]users?\b", " enduser "),
        (r"\bcode reviews?\b", " codereview "),
        (r"\bunit tests?\b", " unittest "),
        (r"\bsoc\s?2\b", " soc2 "),
        (r"\biso\s?27001\b", " iso27001 "),
        (r"\b24/7\b|\b24x7\b|\baround the clock\b", " 247 "),
        (r"\bper cent\b|\bpercent\b|%", " percent "),
    ]
]

STOPWORDS = _STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "for",
        "in",
        "on",
        "at",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "we",
        "our",
        "us",
        "you",
        "your",
        "they",
        "their",
        "them",
        "which",
        "who",
        "whom",
        "whose",
        "what",
        "when",
        "where",
        "how",
        "than",
        "then",
        "there",
        "here",
        "also",
        "into",
        "onto",
        "via",
        "per",
        "such",
        "any",
        "each",
        "can",
        "may",
        "might",
        "will",
        "would",
        "should",
        "shall",
        "must",
        "do",
        "does",
        "did",
        "done",
        "has",
        "have",
        "had",
        "having",
        "not",
        "no",
        "nor",
        "so",
        "if",
        "but",
        "about",
        "over",
        "under",
        "all",
        "every",
        "some",
        "most",
        "more",
        "less",
        "other",
        "others",
        "same",
        "both",
        "only",
        "own",
        "very",
        "just",
        "across",
        "within",
        "upon",
        "including",
        "include",
        "includes",
        "etc",
        "i",
        "e",
        "g",
        "synthco",
        "company",
        "organization",
        "organisation",
    ]
)

# Light suffix stripping: enough to equate encrypt/encrypted/encryption, review/reviews/reviewed.
_SUFFIXES = ("ations", "ation", "ions", "ion", "ings", "ing", "ers", "er", "ed", "es", "s", "ly")


@lru_cache(maxsize=65_536)
def stem(word: str) -> str:
    if len(word) <= 4 or any(c.isdigit() for c in word):
        return word
    for s in _SUFFIXES:
        if word.endswith(s) and len(word) - len(s) >= 4:
            return word[: -len(s)]
    return word


_UNITS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fourteen": 14,
    "fifteen": 15,
    "eighteen": 18,
}
_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}
_NUMBER_WORDS = re.compile(
    r"\b(?:("
    + "|".join(_TENS)
    + r")(?:[\s-]("
    + "|".join(k for k in _UNITS if _UNITS[k] < 10)
    + r"))?|("
    + "|".join(_UNITS)
    + r"))\b(?=\s+(?:hours?|days?|weeks?|months?|years?|minutes?|percent|%|times|business))",
    re.IGNORECASE,
)


def numberize(text: str) -> str:
    """'twenty-four hours' -> '24 hours'. Only before a unit, so 'one of our teams' is left alone."""

    def sub(m: re.Match[str]) -> str:
        if m.group(3):
            return str(_UNITS[m.group(3).lower()])
        return str(_TENS[m.group(1).lower()] + (_UNITS[m.group(2).lower()] if m.group(2) else 0))

    return _NUMBER_WORDS.sub(sub, text)


def tokens(text: str) -> list[str]:
    t = " " + numberize(nfkc(text).lower()) + " "
    for pat, rep in _PHRASES:
        t = pat.sub(rep, t)
    return _WORD.findall(t)


def content_stems(text: str, drop: frozenset[str] = frozenset()) -> list[str]:
    return [stem(w) for w in tokens(text) if w not in _STOP and w not in drop and len(w) > 1]
