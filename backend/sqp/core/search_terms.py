"""Reading what someone typed into a search box.

People search for "backup retention" when the answer says "we keep backups for 35 days", and for "MFA" when
it says "multi-factor authentication". Every word becomes a group of ways to say it, and a text matches when
each group is present. The result is text for PostgreSQL's `to_tsquery`, built only from letters and digits.

Quotes and a leading minus keep their usual meaning; such a search is taken literally."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Ways to say the same thing in security questionnaires. Only real equivalents: a near-synonym here would show
# someone an answer about something else.
_SAME = (
    "retention|retained|keep|kept",
    "delete|deletion|erase|erasure|destroy|destruction",
    "mfa|2fa|multi factor|multifactor|two factor|multi factor authentication|two factor authentication",
    "sso|single sign",
    "pentest|penetration test|penetration testing|pen test",
    "vulnerability|vuln",
    "disaster recovery|dr",
    "business continuity|bcp",
    "incident response|ir",
    "data processing agreement|data processing addendum|dpa",
    "soc 2|soc2",
    "iso 27001|iso27001",
    "recovery time objective|rto",
    "recovery point objective|rpo",
    "personal data|personal information|personally identifiable|pii",
    "subprocessor|sub processor",
    "sdlc|software development life cycle|software development lifecycle",
    "dlp|data loss prevention",
    "edr|endpoint detection",
    "waf|web application firewall",
    "rbac|role based",
    "sla|service level",
    "nda|non disclosure",
    "byok|cmk|customer managed key|bring your own key",
    "employee|staff|personnel|workforce",
    "vendor|supplier|third party",
    "certified|certificate|certification",
    "ai|artificial intelligence",
    "backup|backed up",
)
_STOP_WORDS = """
a an and any are as at be by can could do does for from has have how if in include includes including
into is it its long many much of often on or our please that the their them there these they this to us
was we what when where which who will with you your describe provide
"""
_STOP = frozenset(_STOP_WORDS.split())
_WORD = re.compile(r"[a-z0-9]+(?:\.[a-z0-9]+)*")
_LITERAL = re.compile(r'"|(?:^|\s)-\w')
MAX_TERMS = 24


def _stem(word: str) -> str:
    """Enough to find a word in the table whatever its ending; PostgreSQL does the real stemming."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


_GROUPS: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {}
for _line in _SAME:
    _ways = tuple(tuple(w.split()) for w in _line.split("|"))
    for _way in _ways:
        _GROUPS[tuple(_stem(w) for w in _way)] = _ways
_LONGEST = max(len(k) for k in _GROUPS)


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", text).lower())


def _lexeme(word: str, prefix: bool) -> str:
    if word.isdigit():
        # PostgreSQL reads the 256 of "AES-256" as a negative number.
        return f"({word}|'-{word}')"
    return f"{word}:*" if prefix else word


@dataclass(frozen=True)
class Terms:
    """What to look for: one `to_tsquery` text per thing asked about, all of them wanted."""

    groups: tuple[str, ...]
    literal: str | None = None  # quotes or exclusions: for `websearch_to_tsquery`, as typed

    def __bool__(self) -> bool:
        return bool(self.groups or self.literal)

    @property
    def every(self) -> str:
        return " & ".join(self.groups)

    @property
    def some(self) -> str:
        return " | ".join(self.groups)


def parse(text: str, *, typing: bool = True) -> Terms:
    """`typing`: the last word may be unfinished, so its beginning is enough."""
    unfinished = typing and text[-1:].isalnum()
    text = text.strip()
    if _LITERAL.search(text):
        return Terms((), text)
    words = _words(text)
    useful = [w for w in words if w not in _STOP]
    if not useful:  # "who", "the": nothing else was asked, so look for it as it is
        useful = words
    groups: list[str] = []
    i = 0
    while i < len(useful) and len(groups) < MAX_TERMS:
        for n in range(min(_LONGEST, len(useful) - i), 0, -1):
            ways = _GROUPS.get(tuple(_stem(w) for w in useful[i : i + n]))
            if ways:
                break
        else:
            n, ways = 1, ((useful[i],),)
        end = i + n == len(useful)
        said = tuple(useful[i : i + n])
        alts = [" & ".join(_lexeme(w, False) for w in way) for way in ways]
        if unfinished and end and len(said[-1]) > 2 and not said[-1].isdigit():
            alts.insert(0, " & ".join([*(_lexeme(w, False) for w in said[:-1]), _lexeme(said[-1], True)]))
        group = "(" + " | ".join(f"({a})" for a in dict.fromkeys(alts)) + ")"
        if group not in groups:
            groups.append(group)
        i += n
    return Terms(tuple(groups))
