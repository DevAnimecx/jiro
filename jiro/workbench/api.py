"""Routes serving the Workbench shell and its same-origin static assets."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, Response
from jiro.errors import NotFoundError

router = APIRouter(tags=["workbench"])

_STATIC_DIR = Path(__file__).resolve().parent / "static"

_ASSETS: Dict[str, str] = {
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
}

_NO_CACHE = {"Cache-Control": "no-cache"}


def _read_text(name: str) -> str:
    path = _STATIC_DIR / name
    if not path.is_file():
        raise NotFoundError(f"workbench asset missing: {name}")
    return path.read_text(encoding="utf-8")


@router.get("/workbench", include_in_schema=False)
@router.get("/workbench/", include_in_schema=False)
async def workbench_index() -> HTMLResponse:
    return HTMLResponse(_read_text("workbench.html"), headers=_NO_CACHE)


@router.get("/workbench/static/{asset}", include_in_schema=False)
async def workbench_asset(asset: str) -> Response:
    # Whitelist names; never join user input onto the filesystem path.
    media_type = _ASSETS.get(asset)
    if media_type is None:
        raise NotFoundError(f"workbench asset not found: {asset}")
    return Response(content=_read_text(asset), media_type=media_type,
                    headers=_NO_CACHE)
