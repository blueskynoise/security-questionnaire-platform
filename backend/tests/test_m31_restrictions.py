"""M3.1 restriction-enforcement regressions (docs/evidence/M3.1.md §7).

Each test reproduces a defect the M3.1 access-restriction audit confirmed, asserting the fixed
behaviour. The search word oracle is closed (restricted material is excluded before matching); see
test_m31_authorization.py for the response-equivalence check.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.conftest import create_curator, login_ready, new_client
from tests.m3_helpers import add_file, confirm_waiting, csv_bytes, drain, new_batch, report, run_normalization

GAP = "Penetration testing has never been performed on the billing system."
MISS = "Our legacy billing console has not been moved to SSO and still relies on local user accounts."


FILL = [
    ("Q{i}a", "", "Badge readers log entry {i} to the data center room {i}."),
    ("Q{i}b", "", "Backups for region {i} are retained for {i}0 days in vault {i}."),
    ("Q{i}c", "", "Vendor {i} reviews occur every {i} months for supplier tier {i}."),
    ("Q{i}d", "", "Logs from cluster {i} are shipped to collector {i} hourly."),
]


@pytest.fixture
def admin_client(curator_admin: Any) -> Any:
    """History needs the explicit curation grant (M3.1 completion); the setup admin gets it here."""
    return curator_admin


def rowsfor(i: int, rows: list[tuple[str, str, str]]) -> bytes:
    fill = [tuple(x.format(i=f"{i}{j}") for x in r) for j in range(3) for r in FILL]
    return csv_bytes(rows + fill)  # type: ignore[arg-type]


def _ingest(c: Any, files: dict[str, bytes]) -> str:
    batch = new_batch(c)
    for name, data in files.items():
        add_file(c, batch, data, name, customer_name=name.split(".")[0])
    drain(c)
    confirm_waiting(c, report(c, batch))
    drain(c)
    return batch


def _approver(c: Any, app: Any, role: str = "approver") -> Any:
    create_curator(c, f"{role}@example.test", [role])
    o = new_client(app)
    login_ready(o, f"{role}@example.test", "a fine long password 1")
    return o


def test_source_answers_of_an_unflagged_candidate_are_judged_one_by_one(admin_client: Any, app: Any) -> None:
    c = admin_client
    rows = lambda: [("Do you enforce MFA?", "Yes", "MFA is enforced for all employees. " + GAP)]  # noqa: E731
    _ingest(c, {f"cust{i}.csv": rowsfor(i, rows()) for i in range(3)})
    run_normalization(c)
    o = _approver(c, app)
    props = o.get("/api/history/candidates?lane=proposals&status=all").json()["items"]
    att = o.get("/api/history/candidates?lane=attention&status=all").json()["items"]
    _ = ("PROPS", [(p["display_id"], p["statement"], p["flags"]) for p in props])
    _ = ("ATT", [(p["display_id"], p["statement"], p["flags"], p["redacted"]) for p in att])
    mfa = next(p for p in props if p["statement"] and "MFA" in p["statement"])
    d = o.get(f"/api/history/candidates/{mfa['id']}").json()
    leaked = [s.get("answer") for s in d["sources"]]
    _ = ("SOURCES_ANSWER", leaked)
    # search hides the same answer
    s = o.get("/api/history/search?q=MFA").json()["items"]
    _ = ("SEARCH", [(i["redacted"], i["answer"]) for i in s])
    assert not any(a and "never been performed" in a for a in leaked)
    assert all(s["answer_redacted"] for s in d["sources"])


def test_search_reveals_nothing_about_restricted_words(admin_client: Any, app: Any) -> None:
    c = admin_client
    _ingest(c, {"acme.csv": csv_bytes([("Pen tests?", "No", GAP)])})
    o = _approver(c, app)
    hit = o.get("/api/history/search?q=billing never performed").json()
    miss = o.get("/api/history/search?q=payroll never performed").json()
    assert hit["total"] == miss["total"] == 0
    assert hit["items"] == miss["items"] == []


def test_decided_candidates_take_up_flags_found_by_a_later_run(
    admin_client: Any, app: Any, monkeypatch: Any
) -> None:
    import sqp.normalization.features as F

    c = admin_client
    _ingest(c, {f"cust{i}.csv": rowsfor(i, [("SSO?", "", MISS)]) for i in range(3)})
    run_normalization(c)
    props = c.get("/api/history/candidates?lane=proposals").json()["items"]
    k = next(p for p in props if p["statement"] == MISS)
    assert k["flags"] == []
    r = c.post(
        f"/api/history/candidates/{k['id']}/decision",
        json={"action": "history_only", "revision": k["revision"]},
    )
    assert r.status_code == 200, r.text
    # Simulate the lexicon being fixed to catch this wording.
    monkeypatch.setattr(F, "_GAP", re.compile(F._GAP.pattern + r"|not been moved to", re.I))
    run_normalization(c)
    o = _approver(c, app)
    att = o.get("/api/history/candidates?lane=attention").json()["items"]
    _ = ("ATT after fix", [(a["display_id"], a["flags"], a["redacted"]) for a in att])
    s = o.get("/api/history/search?q=legacy billing console").json()["items"]
    _ = ("SEARCH after fix", [(i["redacted"], i["answer"]) for i in s])
    d = o.get(f"/api/history/candidates/{k['id']}").json()
    _ = (
        "OLD",
        d["status"],
        d["flags"],
        d["redacted"],
        d["statement"],
        [x.get("answer") for x in d["sources"]],
    )
    allq = o.get("/api/history/candidates?lane=proposals&status=all").json()["items"]
    _ = ("QUEUE all", [(p["display_id"], p["status"], p["statement"]) for p in allq])
    assert d["redacted"] and d["statement"] is None and "possible_gap" in d["flags"]


def test_split_of_restricted_candidate_needs_restricted_access(admin_client: Any, app: Any) -> None:
    c = admin_client
    _ingest(c, {f"cust{i}.csv": rowsfor(i, [("Pen tests?", "", GAP)]) for i in range(3)})
    run_normalization(c)
    o = _approver(c, app)
    att = o.get("/api/history/candidates?lane=attention").json()["items"]
    a = next(x for x in att if "possible_gap" in x["flags"])
    d = o.get(f"/api/history/candidates/{a['id']}").json()
    hid = d["sources"][0]["hist_id"]
    _ = ("REDACTED SOURCE", d["sources"][0])
    r = o.post(f"/api/history/candidates/{a['id']}/split", json={"sources": [hid], "revision": d["revision"]})
    _ = ("SPLIT", r.status_code, r.json())
    assert r.status_code == 403 and r.json()["error"]["code"] == "restricted_content"


def test_waiting_file_preview_masks_restricted_cells_for_importers(admin_client: Any, app: Any) -> None:
    c = admin_client
    batch = new_batch(c)
    # Unrecognizable headers keep the file waiting for a structure confirmation.
    header = ["Seq", "Item", "Pick", "Narrative"]
    add_file(c, batch, csv_bytes([("Pen tests?", "", GAP)], header=header), "acme.csv")
    drain(c)
    f = next(x for x in report(c, batch)["files"] if x["state"] == "awaiting_mapping")
    o = _approver(c, app, role="compliance")
    w = o.get(f"/api/history/files/{f['id']}")
    _ = ("WAITING", w.status_code, w.json().get("records"))
    assert GAP not in str(w.json().get("records"))
    assert "[restricted]" in str(w.json().get("records"))
    assert GAP not in str(w.json())  # nowhere in the response, not only the records
    p = o.post(f"/api/history/files/{f['id']}/preview", json={})
    assert p.status_code == 200 and GAP not in str(p.json())
    # The caller chooses the header row: reading the restricted row as header must not reveal it.
    h = o.post(f"/api/history/files/{f['id']}/preview", json={"header_row": 2})
    assert h.status_code == 200, h.text
    assert GAP not in str(h.json())
    # An administrator still sees the layout content in full.
    assert GAP in str(c.get(f"/api/history/files/{f['id']}").json().get("records"))


def test_reviewer_written_statement_is_classified(admin_client: Any, app: Any) -> None:
    c = admin_client
    _ingest(
        c,
        {
            f"cust{i}.csv": rowsfor(i, [("MFA?", "Yes", "MFA is enforced for all employees.")])
            for i in range(3)
        },
    )
    run_normalization(c)
    k = next(p for p in c.get("/api/history/candidates").json()["items"])
    r = c.post(
        f"/api/history/candidates/{k['id']}/decision",
        json={"action": "edit_accept", "revision": k["revision"], "statement": GAP},
    )
    assert r.status_code == 200, r.text
    o = _approver(c, app)
    d = o.get(f"/api/history/candidates/{k['id']}").json()
    _ = ("EDITED", d["redacted"], d["statement"])
    assert d["redacted"] and d["statement"] is None


def test_open_promoted_candidates_take_up_flags_found_by_a_later_run(
    admin_client: Any, app: Any, monkeypatch: Any
) -> None:
    """Open candidates that a run does not replace (promoted, split, merged) are re-flagged too."""
    import sqp.normalization.features as F

    c = admin_client
    _ingest(c, {"acme.csv": csv_bytes([("SSO?", "", MISS)])})
    hit = c.get("/api/history/search?q=legacy billing console").json()["items"][0]
    r = c.post(
        "/api/history/candidates/promote",
        json={"answer_version_id": hit["answer_version_id"], "category": "high_risk", "reason": "gap"},
    )
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    monkeypatch.setattr(F, "_GAP", re.compile(F._GAP.pattern + r"|not been moved to", re.I))
    run_normalization(c)
    o = _approver(c, app)
    d = o.get(f"/api/history/candidates/{pid}").json()
    assert d["redacted"] and d["statement"] is None and "possible_gap" in d["flags"]
