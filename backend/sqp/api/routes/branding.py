"""Workspace branding: the public theme, icon and logos, and the administrator's editor."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from sqp.api.deps import get_db, public, require
from sqp.api.errors import ApiError, not_found
from sqp.branding.assets import MAX_BYTES, AssetRejected, Kind, inspect
from sqp.branding.config import Branding, asset_url, default_icon, preview, stylesheet
from sqp.config import Settings
from sqp.core.authz import Action, Principal
from sqp.core.blobs import BlobIntegrityError, blob_store
from sqp.core.events import record_event
from sqp.ids import uuid7
from sqp.models import BrandAsset, Workspace

router = APIRouter(prefix="/api/branding", tags=["branding"])

# For anyone who opens an uploaded file directly instead of through <img>.
ASSET_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


def _live(db: Session) -> tuple[Workspace | None, Branding]:
    ws = db.get(Workspace, 1)
    return ws, Branding.model_validate(ws.branding if ws else {})


def _assets(db: Session, config: Branding) -> dict[str, dict[str, Any]]:
    """Uploaded files by configuration field, for the editor."""
    ids = config.asset_ids()
    rows = {a.sha256: a for a in db.scalars(select(BrandAsset).where(BrandAsset.sha256.in_(ids.values())))}
    return {field: _asset_out(rows[sha]) for field, sha in ids.items() if sha in rows}


def _asset_out(a: BrandAsset) -> dict[str, Any]:
    return {
        "id": a.sha256,
        "filename": a.filename,
        "media_type": a.media_type,
        "size_bytes": a.size_bytes,
        "url": asset_url(a.sha256),
    }


def _editor(db: Session, config: Branding) -> dict[str, Any]:
    return {
        "branding": config.model_dump(mode="json"),
        "assets": _assets(db, config),
        "preview": preview(config),
    }


@router.get("/theme.css", dependencies=[public("the sign-in page is branded")])
def theme_css(db: Session = Depends(get_db)) -> Response:
    return Response(stylesheet(_live(db)[1]), media_type="text/css")


@router.get("/icon", dependencies=[public("the browser-tab icon of the sign-in page")])
def icon(request: Request, db: Session = Depends(get_db)) -> Response:
    ws, config = _live(db)
    symbol = config.symbol_light or config.symbol_dark
    if symbol:
        return _serve(request, db, symbol, cache="no-cache")
    name = config.product_name or (ws.name if ws else "Q")
    return Response(default_icon(config, name), media_type="image/svg+xml")


@router.get("/assets/{sha256}", dependencies=[public("logos and fonts of the sign-in page")])
def asset(
    sha256: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")], request: Request, db: Session = Depends(get_db)
) -> Response:
    """Serves only what the saved branding uses: an upload that was never saved stays private."""
    if sha256 not in _live(db)[1].asset_ids().values():
        raise not_found("Asset")
    return _serve(request, db, sha256, cache="public, max-age=31536000, immutable")


def _serve(request: Request, db: Session, sha256: str, *, cache: str) -> Response:
    row = db.get(BrandAsset, sha256)
    if row is None:
        raise not_found("Asset")
    settings: Settings = request.app.state.settings
    try:
        data = blob_store(settings.blob_backend, settings.blob_path, db).get(sha256)
    except BlobIntegrityError as exc:
        raise not_found("Asset") from exc
    return Response(
        data,
        media_type=row.media_type,
        headers={"Cache-Control": cache, "Content-Security-Policy": ASSET_CSP},
    )


@router.get("")
def get_branding(
    principal: Principal = require(Action.SETTINGS_READ), db: Session = Depends(get_db)
) -> dict[str, Any]:
    return _editor(db, _live(db)[1])


@router.post("/preview")
def preview_branding(
    body: Branding, principal: Principal = require(Action.SETTINGS_MANAGE)
) -> dict[str, Any]:
    """The theme these choices would produce. Nothing is stored."""
    return preview(body)


@router.put("")
def put_branding(
    body: Branding, principal: Principal = require(Action.SETTINGS_MANAGE), db: Session = Depends(get_db)
) -> dict[str, Any]:
    ws = db.get(Workspace, 1, with_for_update=True)
    if ws is None:
        raise not_found("Workspace")
    for field, sha in body.asset_ids().items():
        row = db.get(BrandAsset, sha)
        if row is None or row.kind != ("font" if field == "font_file" else "image"):
            raise ApiError(422, "unknown_asset", "Upload the file again: it isn't a stored brand asset.")
    before = Branding.model_validate(ws.branding or {}).model_dump(mode="json")
    after = body.model_dump(mode="json")
    changed = sorted(k for k in after if before[k] != after[k])
    if changed:
        ws.branding = after
        record_event(
            db,
            type="branding.changed",
            category="audit",
            subject_type="workspace",
            subject_id=1,
            idempotency_key=f"branding.changed:{uuid7()}",
            actor_type="user",
            actor_id=principal.person_id,
            payload={"paths": changed},
        )
    db.commit()
    return _editor(db, body)


@router.post("/assets", status_code=201)
async def upload_asset(
    request: Request,
    kind: Annotated[Kind, Query()] = "image",
    filename: Annotated[str | None, Query(max_length=300)] = None,
    principal: Principal = require(Action.SETTINGS_MANAGE),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The raw file is the body. It becomes visible to others only once the branding that uses it is saved."""
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES[kind]:
            break  # over the limit already; inspect() says so
    try:
        media_type = inspect(data, kind)
    except AssetRejected as exc:
        raise ApiError(422, "asset_rejected", str(exc)) from exc
    settings: Settings = request.app.state.settings

    def work() -> dict[str, Any]:
        sha = blob_store(settings.blob_backend, settings.blob_path, db).put(data)
        db.execute(
            insert(BrandAsset)
            .values(
                sha256=sha,
                kind=kind,
                media_type=media_type,
                size_bytes=len(data),
                filename=filename,
                uploaded_by=principal.person_id,
            )
            .on_conflict_do_nothing(index_elements=["sha256"])
        )
        db.commit()
        row = db.get(BrandAsset, sha)
        assert row is not None
        return _asset_out(row)

    return await run_in_threadpool(work)
