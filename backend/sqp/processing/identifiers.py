"""Customer-identifier minimization before external processing (D27, docs/12 §4).

Known identifiers only: the `customer_name` and `customer_ref` values recorded on questionnaires. Each is
replaced by a stable keyed pseudonym, so the same customer reads the same in every request and
customer-specific statements stay recognisably customer-specific. This is substitution of known
metadata, not anonymization: names that are not in metadata and other personal data are not detected.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Iterable

MIN_LENGTH = 3
# Zero-width and other format characters that can split a name without being visible.
_INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff\u00ad]")
_SPACE = re.compile(r"[\s\u00a0]+")


def _normalize(identifier: str) -> str:
    return _SPACE.sub(" ", _INVISIBLE.sub("", identifier)).strip().casefold()


def pseudonym(identifier: str, key: bytes) -> str:
    # A key derived for this purpose only, so pseudonyms reveal nothing about other uses of the key.
    derived = hmac.new(key, b"sqp:customer-pseudonym:v1", hashlib.sha256).digest()
    digest = hmac.new(derived, _normalize(identifier).encode(), hashlib.sha256)
    return f"Customer-{digest.hexdigest()[:8]}"


class Pseudonymizer:
    def __init__(self, identifiers: Iterable[str | None], key: bytes) -> None:
        names = {_SPACE.sub(" ", _INVISIBLE.sub("", i)).strip() for i in identifiers if i}
        names = {n for n in names if len(n) >= MIN_LENGTH}
        # Longest first, so "Acme Corp" is replaced before "Acme".
        self._ordered = sorted(names, key=lambda n: (-len(n), n.casefold()))
        self._key = key
        self._pattern = (
            re.compile(
                "|".join(
                    rf"(?<!\w){_SPACE.sub(r'[\\s\\u00a0]+', re.escape(n).replace(r'\ ', ' '))}(?!\w)"
                    for n in self._ordered
                ),
                re.IGNORECASE,
            )
            if self._ordered
            else None
        )

    def __call__(self, text: str) -> str:
        if self._pattern is None:
            return text
        text = _INVISIBLE.sub("", text)
        return self._pattern.sub(lambda m: pseudonym(m.group(0), self._key), text)

    def mask(self, text: str, replacement: str) -> str:
        """Every identifier replaced by one fixed phrase: for text that must carry no trace of who the
        customer is, not even a stable pseudonym (embeddings, A10)."""
        if self._pattern is None:
            return text
        return self._pattern.sub(replacement, _INVISIBLE.sub("", text))
