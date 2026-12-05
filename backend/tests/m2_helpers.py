"""Helpers for the M2 workflow tests: drive the real API the way the UI does."""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from sqp.core.format_port import Limits, SourceInput
from sqp.formats.csv.adapter import CsvAdapter

TEMPLATES = Path(__file__).parent / "fixtures" / "csv" / "templates"
CORPUS = Path(__file__).parent / "fixtures" / "csv" / "corpus"
MALFORMED = Path(__file__).parent / "fixtures" / "csv" / "malformed"


def upload(client: Any, data: bytes, filename: str) -> Any:
    return client.post(
        f"/api/imports?filename={filename}",
        content=data,
        headers={"content-type": "application/octet-stream"},
    )


def upload_ok(client: Any, path: Path) -> dict[str, Any]:
    r = upload(client, path.read_bytes(), path.name)
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def confirm(client: Any, doc_id: str, **body: Any) -> dict[str, Any]:
    r = client.post(f"/api/imports/{doc_id}/confirm", json=body)
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def import_with(client: Any, path: Path, mapping_edit: Any = None, **body: Any) -> dict[str, Any]:
    """Upload, accept or adjust the proposal, confirm. Returns the confirm result plus the upload state."""
    up = upload_ok(client, path)
    if up["state"] == "recognized" and mapping_edit is None:
        res = confirm(client, up["document"]["id"], **body)
    else:
        mapping = (up.get("suggestion") or {}).get("mapping") or up["proposal"]["mapping"]
        mapping = {k: mapping[k] for k in ("header_row", "roles", "write_authorized", "constraints")}
        if mapping_edit:
            mapping_edit(mapping)
        res = confirm(client, up["document"]["id"], mapping=mapping, **body)
    res["upload"] = up
    return res


def questions(client: Any, qn_id: str) -> list[dict[str, Any]]:
    r = client.get(f"/api/questionnaires/{qn_id}/questions")
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def save(client: Any, q: dict[str, Any], text: str = "", choice: str | None = None) -> Any:
    base = q["current"]["id"] if q.get("current") else None
    return client.put(
        f"/api/questions/{q['id']}/answer", json={"base_version_id": base, "choice": choice, "text": text}
    )


def save_ok(client: Any, q: dict[str, Any], text: str = "", choice: str | None = None) -> dict[str, Any]:
    r = save(client, q, text, choice)
    assert r.status_code == 200, r.text
    return r.json()["question"]  # type: ignore[no-any-return]


def approve_ok(client: Any, q: dict[str, Any]) -> dict[str, Any]:
    r = client.post(f"/api/questions/{q['id']}/approve", json={"version_id": q["current"]["id"]})
    assert r.status_code == 200, r.text
    return r.json()["question"]  # type: ignore[no-any-return]


def bulk_approve(client: Any, qn_id: str, qs: list[dict[str, Any]]) -> dict[str, Any]:
    items = [{"question_id": q["id"], "version_id": q["current"]["id"]} for q in qs if q.get("current")]
    r = client.post(f"/api/questionnaires/{qn_id}/approvals", json={"items": items})
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def export(client: Any, qn_id: str, kind: str = "completed", **opts: Any) -> Any:
    return client.post(f"/api/questionnaires/{qn_id}/exports", json={"kind": kind, **opts})


def export_bytes(
    client: Any, qn_id: str, kind: str = "completed", **opts: Any
) -> tuple[bytes, dict[str, Any]]:
    r = export(client, qn_id, kind, **opts)
    assert r.status_code == 201, r.text
    body = r.json()
    d = client.get(f"/api/exports/{body['export']['id']}/download")
    assert d.status_code == 200
    return d.content, body


def rows(data: bytes) -> list[list[str]]:
    """Independent reading with the standard library (encoding and delimiter from detection)."""
    adapter = CsvAdapter()
    det = adapter.detect(SourceInput(data, "x"), Limits())
    enc = {"utf-8-sig": "utf-8-sig"}.get(det.profile["encoding"], det.profile["encoding"])
    text = data.decode(enc)
    if text.startswith("﻿"):
        text = text[1:]
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=det.profile["delimiter"]))
