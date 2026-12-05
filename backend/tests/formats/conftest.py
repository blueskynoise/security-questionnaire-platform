"""Format tests are pure: they need no database, so the database cleanup fixture is a no-op here."""

from __future__ import annotations

from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def clean_db() -> Iterator[None]:
    yield
