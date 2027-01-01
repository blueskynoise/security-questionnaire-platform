"""Run the C1 question set through a real, freshly migrated demo deployment and dump what happened.

Every action goes through the application's HTTP API and background worker, exactly as a person's
clicks would: setup, the scenario C knowledge seed, provider + policy + source authorization, spending
limit, questionnaire import, "Draft with AI" on every questionnaire. Nothing is drafted by a side path.
Afterwards the raw records are read from the database (the API deliberately does not expose which
statements retrieval considered) and written to <out>/raw.json for score.py.

Run it through eval/c1/run.sh, which creates the database and starts the server and workers.

  --provider deterministic   the rule-based stand-in: free, checks the plumbing only
  --provider anthropic       a real model; needs the credential named by --credential-ref in the
                             server's environment, and stops at --limit-usd (the workspace limit)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PASSWORD = "a throwaway passphrase for synthetic data 7"  # noqa: S105 (a throwaway local workspace)


class App:
    def __init__(self, base: str) -> None:
        self.c = httpx.Client(base_url=base, timeout=120)

    def call(self, method: str, url: str, **kw: Any) -> Any:
        headers = {"x-sqp-client": "web", **kw.pop("headers", {})}
        if self.c.cookies.get("sqp_csrf"):
            headers["x-csrf-token"] = self.c.cookies["sqp_csrf"]
        r = self.c.request(method, url, headers=headers, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {url} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None


def cli(*args: str) -> None:
    subprocess.run(["uv", "run", "python", "-m", "sqp", *args], cwd=ROOT / "backend", check=True)  # noqa: S603, S607


def import_questionnaire(app: App, name: str, data: bytes, customer: str) -> str:
    r = app.call("POST", "/api/imports?filename=" + name, content=data, headers={"content-type": "text/csv"})
    body: dict[str, Any] = {"title": name, "customer_name": customer, "template_label": name}
    if r.get("proposal"):  # a template seen before is recognized by its fingerprint and needs no mapping
        keep = ("header_row", "roles", "write_authorized", "constraints")
        body["mapping"] = {k: v for k, v in r["proposal"]["mapping"].items() if k in keep}
    q = app.call(
        "POST",
        f"/api/imports/{r['document']['id']}/confirm",
        json=body,
        headers={"idempotency-key": name},
    )
    return str(q["questionnaire_id"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--provider", choices=("deterministic", "anthropic"), default="deterministic")
    ap.add_argument("--model", default="deterministic-v1")
    ap.add_argument("--credential-ref", default="env:SQP_AI_KEY_EVAL")
    ap.add_argument("--limit-usd", type=float, default=0.0)
    ap.add_argument("--effort", default="low")
    ap.add_argument("--max-output-tokens", type=int, default=2000)
    ap.add_argument("--only", default="", help="comma-separated questionnaire file stems, e.g. c1-u1,b-northwind")
    ap.add_argument("--phase", choices=("all", "capture", "replay"), default="all",
                    help="out-of-band evaluation (worker.py): 'capture' sets up and records every request; "
                    "'replay' drafts again on the same workspace once answers exist, then dumps")  # fmt: skip
    ap.add_argument("--label", default="", help="what actually answered, for an out-of-band pass")
    ap.add_argument("--state", default="", help="state.json written by the capture phase (for --phase replay)")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    app = App(args.base)
    state_file = out / "state.json"
    if args.phase == "replay":
        state = json.loads(Path(args.state or state_file).read_text())
        app.call("POST", "/api/auth/login", json={"email": "eval@example.test", "password": PASSWORD})
        me, dest, bulk = state["me"], state["dest"], state["bulk"]
        started = time.monotonic()
        runs = {
            stem: {"questionnaire_id": r["questionnaire_id"], "run_id": app.call(
                "POST", "/api/generation/runs",
                json={"questionnaire_id": r["questionnaire_id"], "scope": "unresolved", "destination_id": dest["id"]},
            )["id"]}
            for stem, r in state["runs"].items()
        }  # fmt: skip
        finish(app, args, out, me, bulk, runs, started)
        return

    # 1. A new workspace, the synthetic scopes and people, and the scenario C knowledge.
    s = app.call(
        "POST",
        "/api/setup",
        json={"workspace_name": "C1 evaluation (synthetic)", "admin_display_name": "Eval Admin",
              "admin_email": "eval@example.test", "admin_password": PASSWORD},
        headers={"x-sqp-setup-token": os.environ["SQP_SETUP_TOKEN"]},
    )  # fmt: skip
    me = s["person"]["id"]
    cli("demo-seed")
    cli("scenario", "seed-c")
    # Processing administration is an explicit grant. Restricted access stays off, as for most staff.
    app.call("PATCH", f"/api/people/{me}", json={"curation_access": True, "restricted_access": False, "processing_access": True})

    # 2. Provider, policy, knowledge authorization and limits: the same steps as Settings → AI processing.
    real = args.provider == "anthropic"
    dest = app.call(
        "POST",
        "/api/processing/destinations",
        json={"name": f"C1 evaluation ({args.model})", "provider": args.provider, "model": args.model,
              "credential_ref": args.credential_ref if real else None,
              "retention_terms": "Synthetic evaluation data only."},
    )  # fmt: skip
    app.call(
        "POST",
        "/api/processing/policy",
        json={"mode": "authorized_sources", "destinations": {dest["id"]: ["generation"]},
              "confirm_expansion": True, "note": "C1 evaluation on synthetic data"},
    )  # fmt: skip
    bulk = app.call("POST", "/api/processing/records/bulk-knowledge", json={"confirm": True})
    app.call(
        "PATCH",
        "/api/settings",
        json={"settings": {"ai": {"monthly_limit_usd": args.limit_usd, "max_requests_per_day": 2000,
                                  "effort": args.effort, "max_output_tokens": args.max_output_tokens}}},
    )  # fmt: skip

    # 3. The questionnaires, each authorized as a source, then one drafting run per questionnaire.
    from sqp import scenarios  # the two scenario B files ship inside the application package

    files = {p.stem: (p.name, p.read_bytes(), "Fictional Assessor") for p in sorted((HERE / "questionnaires").glob("*.csv"))}
    files["b-northwind"] = ("scenario-b-northwind-vendor-review.csv", scenarios.read_file("scenario-b-northwind-vendor-review.csv"), "Northwind-Synth")
    files["b-tamarind"] = ("scenario-b-tamarind-supplier-assessment.csv", scenarios.read_file("scenario-b-tamarind-supplier-assessment.csv"), "Tamarind-Synth")
    if args.only:
        files = {k: v for k, v in files.items() if k in args.only.split(",")}
    started = time.monotonic()
    runs: dict[str, dict[str, Any]] = {}
    for stem, (name, data, customer) in files.items():
        qn = import_questionnaire(app, name, data, customer)
        app.call("POST", "/api/processing/sources", json={"subject_kind": "questionnaire", "subject_id": qn, "workloads": ["generation"], "confirm": True})
        run = app.call("POST", "/api/generation/runs", json={"questionnaire_id": qn, "scope": "unresolved", "destination_id": dest["id"]})
        runs[stem] = {"questionnaire_id": qn, "run_id": run["id"]}
    state_file.write_text(json.dumps({"me": me, "dest": dest, "bulk": bulk, "runs": runs}, indent=1))
    finish(app, args, out, me, bulk, runs, started)


def finish(app: App, args: argparse.Namespace, out: Path, me: str, bulk: Any, runs: dict[str, dict[str, Any]], started: float) -> None:
    from sqp import scenarios

    while True:
        states = {stem: app.call("GET", f"/api/generation/runs/{r['run_id']}") for stem, r in runs.items()}
        done = sum(int(s["done"]) for s in states.values())
        total = sum(int(s["total"]) for s in states.values())
        print(f"  {done}/{total} questions, {time.monotonic() - started:.0f}s", flush=True)
        if all(s["status"] not in ("queued", "running", "cancelling") for s in states.values()):
            break
        time.sleep(10)
    usage = app.call("GET", "/api/processing/usage")
    if args.phase == "capture":
        print("captured; answer the requests, then run the replay phase")
        return

    # 4. Raw records, straight from the database.
    from sqp.core.authz import Principal, Role
    from sqp.knowledge import retrieval
    from sqp.models import AnswerVersion, GenerationResult, KnowledgeItem, KnowledgeRevision, Question

    engine = create_engine(os.environ["SQP_DATABASE_URL"])
    refs = {e["statement"]: e["ref"] for e in json.loads(scenarios.read_file("knowledge-c.json"))}
    refs |= {e["statement"].replace("{customer}", "Acme-Synth"): e["ref"] for e in json.loads(scenarios.read_file("knowledge-c.json"))}
    rows: list[dict[str, Any]] = []
    with Session(engine) as db:
        knowledge: dict[str, dict[str, Any]] = {}
        rev_ref: dict[uuid.UUID, str] = {}
        for item, rev in db.execute(
            select(KnowledgeItem, KnowledgeRevision).join(KnowledgeRevision, KnowledgeRevision.id == KnowledgeItem.latest_revision_id)
        ):
            ref = refs.get(rev.statement, f"?{item.display_id}")
            rev_ref[rev.id] = ref
            knowledge[ref] = {"display_id": item.display_id, "status": item.status, "disclosure": rev.disclosure,
                              "applicability": rev.applicability, "statement": rev.statement, "revision_id": str(rev.id)}  # fmt: skip
        principal = Principal(person_id=uuid.UUID(me), display_name="Eval Admin", roles=frozenset({Role.ADMIN}),
                              curation_access=True, processing_access=True, restricted_access=False)  # fmt: skip
        for stem, r in runs.items():
            qn = uuid.UUID(r["questionnaire_id"])
            # Which statements this questionnaire may use at all, asked of the product's own gate.
            checked = retrieval.recheck(db, principal, qn, list(rev_ref))
            eligible = sorted(rev_ref[rid] for rid, v in checked.items() if isinstance(v, retrieval.EligibleStatement))
            r["eligible_refs"] = eligible
            for q in db.scalars(select(Question).where(Question.questionnaire_id == qn).order_by(Question.ordinal)):
                res = db.scalar(select(GenerationResult).where(GenerationResult.run_id == uuid.UUID(r["run_id"]), GenerationResult.question_id == q.id))
                ans = db.get(AnswerVersion, q.current_answer_version_id) if q.current_answer_version_id else None
                rows.append(
                    {
                        "file": stem,
                        "case": q.vendor_question_id,
                        "question": q.text,
                        "outcome": res.outcome if res else None,
                        "reason": res.reason if res else None,
                        "model_status": res.model_status if res else None,
                        "flags": list(res.flags or []) if res else [],
                        "explanation": res.explanation if res else None,
                        "retrieval": res.retrieval if res else None,
                        "considered": [rev_ref.get(x, "?") for x in (res.considered_revision_ids or [])] if res else [],
                        "cited": [rev_ref.get(x, "?") for x in (res.cited_revision_ids or [])] if res else [],
                        "input_tokens": res.input_tokens if res else None,
                        "output_tokens": res.output_tokens if res else None,
                        "duration_ms": res.duration_ms if res else None,
                        "choice": ans.choice if ans else None,
                        "answer": ans.text if ans else None,
                        "origin": ans.origin if ans else None,
                    }
                )
    raw = {
        "provider": args.provider, "model": args.label or args.model, "effort": args.effort, "phase": args.phase,
        "max_output_tokens": args.max_output_tokens, "limit_usd": args.limit_usd,
        "wall_seconds": round(time.monotonic() - started), "bulk_knowledge": bulk, "usage": usage,
        "runs": {k: {**v, "final": states[k]} for k, v in runs.items()}, "knowledge": knowledge, "rows": rows,
    }  # fmt: skip
    (out / "raw.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False, default=str) + "\n")
    print(f"wrote {out / 'raw.json'}: {len(rows)} questions; usage {json.dumps(usage)[:300]}")


if __name__ == "__main__":
    sys.exit(main())
