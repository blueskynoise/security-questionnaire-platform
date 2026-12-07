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


def pseudonym(identifier: str, key: bytes) -> str:
    digest = hmac.new(key, b"customer:" + identifier.casefold().strip().encode(), hashlib.sha256)
    return f"Customer-{digest.hexdigest()[:8]}"


class Pseudonymizer:
    def __init__(self, identifiers: Iterable[str | None], key: bytes) -> None:
        names = {i.strip() for i in identifiers if i and len(i.strip()) >= MIN_LENGTH}
        # Longest first, so "Acme Corp" is replaced before "Acme".
        self._ordered = sorted(names, key=lambda n: (-len(n), n.casefold()))
        self._key = key
        self._pattern = (
            re.compile(
                "|".join(rf"(?<!\w){re.escape(n)}(?!\w)" for n in self._ordered),
                re.IGNORECASE,
            )
            if self._ordered
            else None
        )

    def __call__(self, text: str) -> str:
        if self._pattern is None:
            return text
        return self._pattern.sub(lambda m: pseudonym(m.group(0), self._key), text)
