"""Helpers for M3 tests: drive the history API, and run queued jobs the way the worker would."""

from __future__ import annotations

import csv
import io
import zipfile
from typing import Any

from sqlalchemy import text

from sqp.history.jobs import run_document_job, run_normalization_job
from sqp.library.build import run_build_job

HEADER = ["ID", "Question", "Response", "Explanation"]


def csv_bytes(
    rows: list[tuple[str, str, str]], header: list[str] | None = None, delimiter: str = ","
) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\r\n")
    w.writerow(header or HEADER)
    for i, (q, choice, expl) in enumerate(rows, 1):
        w.writerow([f"Q{i}", q, choice, expl])
    return buf.getvalue().encode()


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def new_batch(c: Any, label: str = "Past questionnaires", **defaults: Any) -> str:
    r = c.post("/api/history/batches", json={"label": label, "defaults": defaults})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def add_file(c: Any, batch: str, data: bytes, name: str, **params: str) -> dict[str, Any]:
    query = "&".join(f"{k}={v}" for k, v in {"filename": name, **params}.items())
    r = c.post(
        f"/api/history/batches/{batch}/files?{query}",
        content=data,
        headers={"content-type": "application/octet-stream"},
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def drain(c: Any, limit: int = 10_000, gateway: Any = None) -> int:
    """Run every queued M3 job in order (newly queued jobs too), as the worker would. Returns the count."""
    app = c.app
    make, settings = app.state.sessionmaker, app.state.settings
    done = 0
    while done < limit:
        with make() as db:
            row = db.execute(
                text(
                    "select id, task_name, args from procrastinate_jobs where status = 'todo' "
                    "and queue_name = 'history' order by id limit 1"
                )
            ).first()
            if row is None:
                return done
            db.execute(text("update procrastinate_jobs set status = 'doing' where id = :id"), {"id": row.id})
            db.commit()
        if row.task_name.endswith("process_historical_document"):
            run_document_job(row.args["document_id"], make, settings)
        elif row.task_name.endswith("build_library"):
            run_build_job(row.args["run_id"], make, settings, gateway)
        else:
            run_normalization_job(row.args["run_id"], make, settings)
        with make() as db:
            db.execute(
                text("update procrastinate_jobs set status = 'succeeded' where id = :id"), {"id": row.id}
            )
            db.commit()
        done += 1
    return done


def report(c: Any, batch: str) -> dict[str, Any]:
    r = c.get(f"/api/history/batches/{batch}")
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def confirm_waiting(c: Any, rep: dict[str, Any]) -> list[dict[str, Any]]:
    """Confirm the proposed structure of one waiting file per layout (as an operator would)."""
    out = []
    seen = set()
    for f in rep["files"]:
        if f["state"] != "awaiting_mapping" or f["template_fingerprint"] in seen:
            continue
        seen.add(f["template_fingerprint"])
        w = c.get(f"/api/history/files/{f['id']}").json()
        r = c.post(f"/api/history/files/{f['id']}/confirm", json={"mapping": w["proposal"]["mapping"]})
        assert r.status_code == 200, r.text
        out.append(r.json())
    return out


def run_normalization(c: Any, **config: Any) -> dict[str, Any]:
    r = c.post("/api/history/runs", json=config)
    assert r.status_code == 201, r.text
    drain(c)
    runs = c.get("/api/history/runs").json()
    return runs[0]  # type: ignore[no-any-return]
