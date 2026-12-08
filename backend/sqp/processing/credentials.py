"""Provider credential references (D27, M5).

A destination stores a *reference* to a credential, never the credential. The only supported form is
`env:NAME`, naming an environment variable of the API and worker processes (set by the hosting
platform's secret store). Only a narrow set of names is accepted so that a destination administrator
cannot point a provider at another secret of the process (the session key, the database URL, ...).

`configured` answers whether the referenced variable is set and non-empty. It never returns, logs or
measures the value. A configured credential authorizes nothing: processing still needs the policy,
destination, workload, source and record authorizations (docs/12).
"""

from __future__ import annotations

import os
import re

_REF = re.compile(r"^env:(ANTHROPIC_API_KEY|SQP_AI_KEY_[A-Z0-9_]{1,40})$")


def valid_ref(ref: str | None) -> bool:
    return ref is not None and _REF.fullmatch(ref) is not None


def configured(ref: str | None) -> bool:
    if not valid_ref(ref):
        return False
    assert ref is not None
    return bool(os.environ.get(ref.split(":", 1)[1], "").strip())


def resolve(ref: str | None) -> str | None:
    """The secret value, for a provider adapter only. Never log, return or echo it."""
    if not valid_ref(ref):
        return None
    assert ref is not None
    value = os.environ.get(ref.split(":", 1)[1], "").strip()
    return value or None
