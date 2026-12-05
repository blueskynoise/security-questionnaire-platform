"""The full M2 workflow through a non-file adapter: the core makes no file assumptions (11 §2)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest

from sqp.core import format_port
from sqp.formats.csv.adapter import CsvAdapter
from tests.fake_portal import FakePortalAdapter
from tests.m2_helpers import approve_ok, confirm, export, questions, save_ok, upload

CAPTURE = {
    "portal_capture": {
        "origin": "https://portal.example.test",
        "page": "assessment/security",
        "fields": [
            {"locator": "#q-1", "label": "1.1", "question": "Do you encrypt data at rest?", "value": ""},
            {
                "locator": "#q-2",
                "label": "1.2",
                "question": "Do you run annual penetration tests?",
                "value": "Yes",
            },
            {
                "locator": "#q-3",
                "label": "1.3",
                "question": "Describe your incident response process.",
                "value": "",
            },
        ],
    }
}


@pytest.fixture
def portal_registry() -> Iterator[None]:
    saved = dict(format_port.REGISTRY)
    format_port.REGISTRY.clear()
    format_port.register(FakePortalAdapter())  # preferred on a confidence tie
    format_port.register(CsvAdapter())
    yield
    format_port.REGISTRY.clear()
    format_port.REGISTRY.update(saved)


def test_portal_capture_runs_the_whole_workflow(portal_registry: None, admin_client: Any) -> None:
    c = admin_client
    r = upload(c, json.dumps(CAPTURE).encode(), "security-assessment.capture")
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["detection"]["adapter"] == "portal" and up["state"] == "new_template"
    res = confirm(c, up["document"]["id"], mapping=up["proposal"]["mapping"], title="Portal assessment")
    qn = res["questionnaire_id"]
    qs = questions(c, qn)
    assert [q["slots"] for q in qs] == [["text"]] * 3
    assert qs[1]["current"]["origin"] == "prefilled"  # value already in the portal: never approved implicitly

    approve_ok(c, save_ok(c, qs[0], "Yes. AES-256 with keys in a managed KMS."))
    r = export(c, qn, "working")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["filename"] == "security-assessment.fill-plan.WORKING-INCOMPLETE.json"
    d = c.get(f"/api/exports/{body['export']['id']}/download")
    assert d.headers["content-type"].startswith("application/json")
    plan = json.loads(d.content)["fill_plan"]
    # Only the approved value; the prefilled and unanswered fields are not touched.
    assert plan == [
        {
            "source_ref": {
                "origin": "https://portal.example.test",
                "page": "assessment/security",
                "locator": "#q-1",
                "label_hash": plan[0]["source_ref"]["label_hash"],
            },
            "value": "Yes. AES-256 with keys in a managed KMS.",
        }
    ]
    # The same capture again is recognized with no confirmation.
    again = upload(c, json.dumps(CAPTURE).encode(), "security-assessment.capture").json()
    assert again["state"] == "recognized"
