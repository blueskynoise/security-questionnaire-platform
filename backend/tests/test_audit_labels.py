"""Every event whose code uses an internal word has a name on the audit page (docs/15 §3)."""

from __future__ import annotations

import re
from pathlib import Path

from sqp.core.authz import Action

ROOT = Path(__file__).resolve().parents[2]
# Areas named differently on screen than in the code. Others ("answer.approved") read well as they are.
INTERNAL = re.compile(r'"((?:history|knowledge|library|generation|processing|ai)\.[a-z_.]+)"')


def test_no_event_shows_its_internal_name() -> None:
    labels = (ROOT / "frontend/src/lib/audit.ts").read_text()
    actions = {a.value for a in Action}
    codes = {
        code
        for path in (ROOT / "backend/sqp").rglob("*.py")
        for code in INTERNAL.findall(path.read_text())
        if code not in actions and not code.endswith(".yaml")
    }
    assert "knowledge.item_created" in codes, "the scan finds events at all"
    assert sorted(c for c in codes if f'"{c}":' not in labels) == []
