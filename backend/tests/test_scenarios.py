"""M5 evaluation scenarios: synthetic only, demo deployments only, reset guarded, seeds never authorize AI."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from sqp import scenarios
from sqp.app import create_app
from sqp.config import Environment
from sqp.models import Document, ImportBatch, KnowledgeItem, ProcessingPolicy
from tests.conftest import Client, do_setup, make_settings


def test_scenario_files_are_synthetic_and_complete() -> None:
    for name in scenarios.FILES:
        data = scenarios.read_file(name)
        assert data, name
    nw = scenarios.read_file("scenario-b-northwind-vendor-review.csv").decode("utf-8-sig")
    assert "Northwind-Synth" in nw and "(synthetic)" in nw
    with pytest.raises(KeyError):
        scenarios.read_file("../config.py")


def test_scenarios_refuse_outside_demo(settings, db) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(scenarios.ScenarioRefused):
        scenarios.reset(db, settings, allow=True, confirmed=True)
    with pytest.raises(scenarios.ScenarioRefused):
        scenarios.seed_c(db, settings)
    assert db.scalar(text("select count(*) from information_schema.tables where table_name = 'workspace'"))


def test_reset_needs_both_the_switch_and_the_confirmation(database_url, db) -> None:  # type: ignore[no-untyped-def]
    demo = make_settings(database_url, Environment.DEMO)
    with pytest.raises(scenarios.ScenarioRefused, match="SQP_ALLOW_SCENARIO_RESET"):
        scenarios.reset(db, demo, allow=False, confirmed=True)
    with pytest.raises(scenarios.ScenarioRefused, match="yes-erase-everything"):
        scenarios.reset(db, demo, allow=True, confirmed=False)


def test_download_route_is_demo_only(admin_client) -> None:  # type: ignore[no-untyped-def]
    assert admin_client.get("/api/scenarios").status_code == 404
    assert admin_client.get("/api/scenarios/files/scenario-b-categories.json").status_code == 404


def test_seed_c_builds_a_mature_workspace_without_authorizing_ai(database_url, db) -> None:  # type: ignore[no-untyped-def]
    demo = make_settings(database_url, Environment.DEMO)
    app = create_app(demo)
    try:
        c = Client(app)
        do_setup(c)
        r = c.get("/api/scenarios")
        assert r.status_code == 200 and {f["name"] for f in r.json()} == set(scenarios.FILES)
        f = c.get("/api/scenarios/files/scenario-b-tamarind-supplier-assessment.csv")
        assert f.status_code == 200 and "attachment" in f.headers["content-disposition"]
        assert c.get("/api/scenarios/files/knowledge-c.json").status_code == 404

        out = scenarios.seed_c(db, demo)
        k = out["knowledge"]
        assert k["approved"] > 100 and k["draft"] > 0 and k["suspended"] > 0 and k["overdue"] > 0
        assert db.scalar(select(func.count()).select_from(KnowledgeItem)) == k["approved"] + k["draft"]
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == 1
        assert db.scalar(select(func.count()).select_from(Document)) >= 1
        # Seeding never authorizes external AI processing, and never changes anyone's stored grants.
        assert db.scalar(select(func.count()).select_from(ProcessingPolicy)) == 0
        from sqp.models import Person

        admin = db.scalar(select(Person).order_by(Person.created_at).limit(1))
        assert admin is not None and admin.curation_access is False and admin.restricted_access is False
        with pytest.raises(scenarios.ScenarioRefused, match="already has knowledge"):
            scenarios.seed_c(db, demo)
    finally:
        app.state.engine.dispose()
