"""M3.1 completion: authorization separated from sensitivity classification.

- Historical material needs the explicit curation grant; no role opens it, setup grants nothing.
- Restricted material needs the restricted-access grant, administrators included.
- Stored restriction state: unclassified counts as restricted, flags are sticky, manual marks propagate
  to candidates, clearing is deliberate and survives later runs.
- Search excludes what a viewer may not see before matching, counting and paging (no oracle).
- Classification is versioned: unchanged sources are not re-read.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from sqlalchemy import delete, select

from sqp.models import AnswerRestriction
from tests.conftest import create_curator, create_login_person, do_setup, grant, login_ready, new_client
from tests.m3_helpers import add_file, confirm_waiting, csv_bytes, drain, new_batch, report, run_normalization

GAP = "Penetration testing has never been performed on the billing system."
MISS = "Our legacy billing console has not been moved to SSO and still relies on local user accounts."
PLAIN = "Backups are encrypted with AES-256 and kept for 35 days."
PW = "a fine long password 1"


def _ingest(c: Any, files: dict[str, bytes]) -> None:
    batch = new_batch(c)
    for name, data in files.items():
        add_file(c, batch, data, name, customer_name=name.split(".")[0])
    drain(c)
    confirm_waiting(c, report(c, batch))
    drain(c)


def _person(
    c: Any, app: Any, email: str, roles: list[str], *, curation: bool, restricted: bool = False
) -> Any:
    pid = create_login_person(c, email, roles, PW)
    if curation or restricted:
        grant(c, pid, curation=curation, restricted=restricted)
    o = new_client(app)
    login_ready(o, email, PW)
    return o


def _three(rows: list[tuple[str, str, str]]) -> dict[str, bytes]:
    def fill(i: int) -> list[tuple[str, str, str]]:
        return [
            (f"Filler {i}{j}?", "", f"Filler statement number {i}{j} about topic {i}{j}.") for j in range(6)
        ]

    return {f"cust{i}.csv": csv_bytes(rows + fill(i)) for i in range(3)}


# --- grants -------------------------------------------------------------------------------------------


def test_history_is_closed_until_curation_is_granted_explicitly(client: Any, app: Any) -> None:
    do_setup(client)
    # The setup administrator holds no curation grant: the historical corpus is closed by default.
    assert client.get("/api/history/search?q=x").status_code == 403
    assert client.get("/api/history/candidates").status_code == 403
    assert client.post("/api/history/batches", json={}).status_code == 403
    me = client.get("/api/auth/session").json()["person"]
    assert me["curation_access"] is False and me["restricted_access"] is False
    grant(client, curation=True)
    assert client.get("/api/history/search?q=x").status_code == 200
    # Ordinary questionnaire operators and SMEs get nothing from their role alone.
    for role in ("compliance", "approver", "viewer", "sme"):
        o = _person(client, app, f"{role}@example.test", [role], curation=False, restricted=True)
        assert o.get("/api/history/search?q=x").status_code == 403, role
    # A viewer with the grant can inspect history but cannot curate.
    v = _person(client, app, "curious@example.test", ["viewer"], curation=True)
    assert v.get("/api/history/search?q=x").status_code == 200
    assert (
        v.post(
            "/api/history/candidates/bulk-decision", json={"ids": [me["id"]], "action": "defer"}
        ).status_code
        == 403
    )


def test_admin_without_restricted_access_does_not_see_restricted_content(
    curator_admin: Any, app: Any
) -> None:
    c = curator_admin
    _ingest(c, _three([("Pen tests?", "", GAP)]))
    assert c.get("/api/history/search?q=penetration").json()["total"] == 3
    grant(c, curation=True, restricted=False)  # the same administrator, restricted grant withdrawn
    r = c.get("/api/history/search?q=penetration").json()
    assert r["total"] == 0 and r["items"] == []


# --- stored state, unknown, manual marks ---------------------------------------------------------------


def test_unclassified_answers_count_as_restricted(curator_admin: Any, app: Any, db: Any) -> None:
    c = curator_admin
    _ingest(c, _three([("Backups?", "", PLAIN)]))
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    assert o.get("/api/history/search?q=backups encrypted").json()["total"] == 3
    db.execute(delete(AnswerRestriction))  # as if never classified (e.g. rows from before 0006)
    db.commit()
    r = o.get("/api/history/search?q=backups encrypted").json()
    assert r["total"] == 0
    hit = c.get("/api/history/search?q=backups encrypted").json()["items"][0]
    assert hit["restricted"] is True
    r = o.post(
        "/api/history/candidates/promote",
        json={"answer_version_id": hit["answer_version_id"], "category": "high_risk", "reason": "probe"},
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "restricted_content"
    # The next run classifies them again.
    run_normalization(c)
    assert o.get("/api/history/search?q=backups encrypted").json()["total"] == 3


def test_manual_mark_restricts_the_answer_and_its_candidates(curator_admin: Any, app: Any) -> None:
    c = curator_admin
    _ingest(c, _three([("Backups?", "", PLAIN)]))
    run_normalization(c)
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    hits = o.get("/api/history/search?q=backups encrypted").json()["items"]
    assert len(hits) == 3
    k = next(p for p in o.get("/api/history/candidates").json()["items"] if p["statement"] == PLAIN)
    # Any curator may narrow access.
    r = o.post(
        f"/api/history/answers/{hits[0]['answer_version_id']}/restriction", json={"reason": "customer named"}
    )
    assert r.status_code == 200 and r.json()["restricted"] and r.json()["candidates_restricted"] == 1
    r = o.get("/api/history/search?q=backups encrypted").json()
    assert r["total"] == 2 and hits[0]["answer_version_id"] not in {
        i["answer_version_id"] for i in r["items"]
    }
    d = o.get(f"/api/history/candidates/{k['id']}").json()
    assert d["redacted"] and d["statement"] is None and "manual" in d["flags"]
    # A later run keeps it: the successor candidate carries the mark.
    run_normalization(c)
    again = [
        p
        for p in c.get("/api/history/candidates?status=all").json()["items"]
        if p["proposed_statement"] == PLAIN
    ]
    assert again and all("manual" in p["flags"] for p in again if p["status"] == "open")


def test_clearing_is_deliberate_and_survives_later_runs(
    curator_admin: Any, app: Any, monkeypatch: Any
) -> None:
    c = curator_admin
    _ingest(c, _three([("Pen tests?", "", GAP)]))
    run_normalization(c)
    hit = c.get("/api/history/search?q=penetration").json()["items"][0]
    av = hit["answer_version_id"]
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    # Clearing widens access: a curator without restricted access cannot, and a reason is required.
    assert (
        o.request("DELETE", f"/api/history/answers/{av}/restriction", json={"reason": "fine"}).status_code
        == 403
    )
    r = c.request("DELETE", f"/api/history/answers/{av}/restriction", json={"reason": ""})
    assert r.status_code == 422
    r = c.request(
        "DELETE", f"/api/history/answers/{av}/restriction", json={"reason": "public in our trust center"}
    )
    assert (
        r.status_code == 200
        and r.json()["restricted"] is False
        and "possible_gap" in r.json()["cleared_flags"]
    )
    assert o.get("/api/history/search?q=penetration").json()["total"] == 1
    # The lexicon still flags the wording, and a new classifier version re-reads it: the clear holds.
    import sqp.history.restriction as R

    monkeypatch.setattr(R, "classifier_version", lambda: "lex-test-next")
    run_normalization(c)
    assert o.get("/api/history/search?q=penetration").json()["total"] == 1
    # Candidate-level clear also holds across a run that supersedes and recreates the candidate.
    att = c.get("/api/history/candidates?lane=attention").json()["items"]
    a = next(x for x in att if "possible_gap" in x["flags"])
    r = c.request("DELETE", f"/api/history/candidates/{a['id']}/restriction", json={"reason": "public"})
    assert r.status_code == 200 and "possible_gap" not in r.json()["flags"]
    run_normalization(c)
    att = c.get("/api/history/candidates?lane=attention").json()["items"]
    succ = [x for x in att if x["proposed_statement"] == GAP]
    assert succ and all("possible_gap" not in x["flags"] for x in succ)


def test_flags_are_sticky_when_a_newer_classifier_stops_recognizing_the_wording(
    curator_admin: Any, app: Any, monkeypatch: Any
) -> None:
    c = curator_admin
    _ingest(c, _three([("Pen tests?", "", GAP)]))
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    assert o.get("/api/history/search?q=penetration").json()["total"] == 0
    import sqp.history.restriction as R

    monkeypatch.setattr(R, "classifier_version", lambda: "lex-test-blind")
    monkeypatch.setattr(R, "text_flags", lambda text, customer: set())
    run_normalization(c)
    assert o.get("/api/history/search?q=penetration").json()["total"] == 0


def test_classification_is_versioned_and_unchanged_sources_are_not_reread(
    curator_admin: Any, monkeypatch: Any
) -> None:
    c = curator_admin
    _ingest(c, _three([("Backups?", "", PLAIN), ("Pen tests?", "", GAP)]))
    first = run_normalization(c)
    import sqp.history.restriction as R

    calls = {"n": 0}
    real = R.text_flags

    def counting(text: str | None, customer: str | None) -> set[str]:
        calls["n"] += 1
        return real(text, customer)

    monkeypatch.setattr(R, "text_flags", counting)
    second = run_normalization(c)
    assert second["stats"]["answers_classified"] == 0, (first["stats"], second["stats"])
    assert calls["n"] == 0  # neither answers nor carried-over candidates were re-read
    # Viewing a candidate reads the stored state; no classifier runs.
    k = c.get("/api/history/candidates").json()["items"][0]
    c.get(f"/api/history/candidates/{k['id']}")
    assert calls["n"] == 0


# --- search oracle ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("probe", ["billing never performed", "billing", "penetration testing never"])
def test_search_responses_do_not_depend_on_restricted_wording(
    curator_admin: Any, app: Any, probe: str
) -> None:
    """For a viewer without restricted access, a term found only in restricted answers produces exactly
    the response of a term found nowhere: totals, items, ids, pages, filters."""
    c = curator_admin
    files = _three([("Pen tests?", "", GAP), ("Backups?", "", PLAIN)])
    _ingest(c, files)
    run_normalization(c)
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    absent = "zebra quantum marmalade"

    def view(q: str, **params: Any) -> Any:
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        r = o.get(f"/api/history/search?q={q}&{qs}").json()
        r.pop("duration_ms")
        return r

    for params in (
        {},
        {"offset": 0, "limit": 1},
        {"offset": 2},
        {"customer": "cust1"},
        {"coverage": "candidate"},
    ):
        assert view(probe, **params) == view(absent, **params), params
    # The restricted rows exist (a restricted viewer finds them); nothing above depended on them.
    assert c.get(f"/api/history/search?q={probe}").json()["total"] >= 1
    # An empty query lists only the visible population.
    allv = o.get("/api/history/search?q=&limit=200").json()
    assert all(GAP not in (i["answer"] or "") for i in allv["items"])


def test_restriction_state_is_reported_only_to_restricted_viewers(
    curator_admin: Any, app: Any, db: Any
) -> None:
    c = curator_admin
    _ingest(c, _three([("Pen tests?", "", GAP)]))
    rows = db.scalars(select(AnswerRestriction)).all()
    assert rows and all(r.classifier_version and r.content_digest for r in rows)
    assert any(r.restricted and "possible_gap" in r.flags for r in rows)
    items = c.get("/api/history/search?q=penetration").json()["items"]
    assert items and all(i["restricted"] for i in items)


def test_manual_mark_needs_curation(client: Any, app: Any) -> None:
    do_setup(client)
    grant(client, curation=True, restricted=True)
    _ingest(client, _three([("Backups?", "", PLAIN)]))
    av = client.get("/api/history/search?q=backups").json()["items"][0]["answer_version_id"]
    o = _person(client, app, "plain@example.test", ["compliance"], curation=False)
    assert o.post(f"/api/history/answers/{av}/restriction", json={"reason": "x"}).status_code == 403
    # Creating a curator is an explicit, separate step.
    create_curator(client, "cur@example.test", ["approver"])
    assert re.match(r"^[0-9a-f-]{36}$", av)


# --- independent review findings (M3.1 completion) -------------------------------------------------


def test_related_items_do_not_reveal_a_manually_restricted_other_side(curator_admin: Any, app: Any) -> None:
    c = curator_admin
    short, long_ = (
        "Backups are retained for 35 days.",
        "Backups are retained for 90 days in encrypted storage.",
    )
    _ingest(c, _three([("Retention?", "", short), ("Backup retention period?", "", long_)]))
    run_normalization(c)
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    for h in o.get("/api/history/search?q=retained 90 days").json()["items"]:
        r = o.post(f"/api/history/answers/{h['answer_version_id']}/restriction", json={"reason": "x"})
        assert r.status_code == 200
    assert o.get("/api/history/search?q=retained 90 days").json()["total"] == 0
    k = next(
        p for p in o.get("/api/history/candidates?status=all").json()["items"] if p["statement"] == short
    )
    for _ in range(2):  # before and after another run
        rel = o.get(f"/api/history/candidates/{k['id']}").json()["related"]
        assert rel, "the duration conflict should be listed"
        for r in rel:
            assert r["other"]["statement"] is None and r["other"]["examples"] == []
            assert "90" not in r["detail"]
        run_normalization(c)
        k = next(
            p for p in o.get("/api/history/candidates?status=all").json()["items"] if p["statement"] == short
        )


def test_candidate_mark_restricts_its_sources_and_survives_reclustering(curator_admin: Any, app: Any) -> None:
    c = curator_admin
    _ingest(c, _three([("Backups?", "", PLAIN)]))
    run_normalization(c, mode="scope_aware")
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    k = next(p for p in o.get("/api/history/candidates").json()["items"] if p["statement"] == PLAIN)
    r = o.post(f"/api/history/candidates/{k['id']}/restriction", json={"reason": "names a customer"})
    assert r.status_code == 200 and r.json()["answers_restricted"] == 3
    # The mark is stored on the source answers: they leave search for non-restricted viewers.
    assert o.get("/api/history/search?q=backups encrypted").json()["total"] == 0
    # New wording joins the cluster; its key changes. The successor still carries the mark.
    other = "Backups are encrypted with AES-256 and are kept for 35 days."
    batch = new_batch(c)
    for i in range(3):
        add_file(
            c,
            batch,
            csv_bytes([("Backup policy?", "", other), (f"Q{i}?", "", f"Unrelated {i} words.")]),
            f"new{i}.csv",
            customer_name=f"new{i}",
        )
    drain(c)
    confirm_waiting(c, report(c, batch))
    drain(c)
    run_normalization(c, mode="scope_aware")
    open_ = [p for p in o.get("/api/history/candidates?status=all").json()["items"] if p["status"] == "open"]
    checked = 0
    for p in open_:
        d = c.get(f"/api/history/candidates/{p['id']}").json()
        if any(s.get("answer") == PLAIN for s in d["sources"]):
            checked += 1
            assert len(d["sources"]) > 3, "the new wording should have joined the marked wording"
            assert "manual" in d["flags"]
            assert o.get(f"/api/history/candidates/{p['id']}").json()["statement"] is None
    assert checked


def test_mark_and_clear_reasons_are_kept_and_shown_only_to_restricted_viewers(
    curator_admin: Any, app: Any
) -> None:
    c = curator_admin
    _ingest(c, _three([("Pen tests?", "", GAP)]))
    run_normalization(c)
    av = c.get("/api/history/search?q=penetration").json()["items"][0]["answer_version_id"]
    r = c.request("DELETE", f"/api/history/answers/{av}/restriction", json={"reason": "published report"})
    assert r.status_code == 200
    o = _person(c, app, "approver@example.test", ["approver"], curation=True)
    r = o.post(f"/api/history/answers/{av}/restriction", json={"reason": ""})
    body = r.json()
    # A non-restricted curator learns nothing about the classification from the response.
    assert r.status_code == 200 and body["flags"] == [] and body["cleared_flags"] == [] and body["log"] == []
    log = c.post(f"/api/history/answers/{av}/restriction", json={"reason": "re-marked"}).json()["log"]
    assert [(e["action"], e["reason"]) for e in log] == [
        ("cleared", "published report"),
        ("marked", None),
        ("marked", "re-marked"),
    ]
