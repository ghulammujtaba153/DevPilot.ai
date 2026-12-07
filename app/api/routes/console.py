"""Serves the self-service web console (static files, strict CSP, no inline script)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, RedirectResponse

router = APIRouter()
WEB = Path(__file__).resolve().parents[2] / "web"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; "
       "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
HEADERS = {"content-security-policy": CSP, "x-content-type-options": "nosniff", "x-frame-options": "DENY",
           "referrer-policy": "no-referrer", "cache-control": "no-store"}
FILES = {"console.js": "text/javascript", "console.css": "text/css"}


@router.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/console")


@router.get("/console", include_in_schema=False)
def console():
    return FileResponse(WEB / "console.html", media_type="text/html", headers=HEADERS)


@router.get("/console/{name}", include_in_schema=False)
def console_asset(name: str):
    if name not in FILES:  # fixed allowlist: no path parameters reach the filesystem
        return FileResponse(WEB / "console.html", media_type="text/html", headers=HEADERS, status_code=404)
    return FileResponse(WEB / name, media_type=FILES[name], headers=HEADERS)
