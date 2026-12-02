"""
Scan sessions: barcodes scanned at one location during an inventory.

The scanner page (``/scan``) writes them here over a small HTTP API; the MCP
tool ``get_scan_session`` reads them, and ``set_stock_amount`` deletes a
session once it is booked. Sessions live in one JSON file in the data
directory, so they survive a restart. There is at most one session per
location: starting a new one replaces the old one.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from .config import get_settings
from .utils.barcodes import clean_barcode, find_barcode

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .client import GrocyClient

log = logging.getLogger("grocy_mcp")

_lock = threading.Lock()


def _path() -> Path:
    return Path(get_settings().data_dir) / "scan_sessions.json"


def _load() -> dict[str, dict[str, Any]]:
    path = _path()
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save(sessions: dict[str, dict[str, Any]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(sessions, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_session(session_id: str) -> dict[str, Any] | None:
    with _lock:
        return _load().get(session_id)


def latest_closed_session() -> dict[str, Any] | None:
    with _lock:
        closed = [s for s in _load().values() if s.get("closed_at")]
    return max(closed, key=lambda s: s["closed_at"]) if closed else None


def open_sessions() -> list[dict[str, Any]]:
    with _lock:
        return [s for s in _load().values() if not s.get("closed_at")]


def start_session(location_id: int, location_name: str | None) -> dict[str, Any]:
    """A new open session for the location; an older one there is dropped."""
    session = {
        "id": uuid.uuid4().hex[:12],
        "location_id": location_id,
        "location_name": location_name,
        "created_at": _now(),
        "closed_at": None,
        "scans": {},
    }
    with _lock:
        sessions = {
            k: s for k, s in _load().items() if s["location_id"] != location_id
        }
        sessions[session["id"]] = session
        _save(sessions)
    return session


def count_scan(session_id: str, barcode: str, delta: int) -> dict[str, Any] | None:
    """Add delta to a barcode's count; at 0 the barcode is dropped. None if no open session."""
    code = clean_barcode(barcode)
    with _lock:
        sessions = _load()
        session = sessions.get(session_id)
        if session is None or session.get("closed_at") or not code:
            return None
        count = max(0, int(session["scans"].get(code, 0)) + delta)
        if count:
            session["scans"][code] = count
        else:
            session["scans"].pop(code, None)
        _save(sessions)
        return session


def close_session(session_id: str) -> dict[str, Any] | None:
    with _lock:
        sessions = _load()
        session = sessions.get(session_id)
        if session is None:
            return None
        session["closed_at"] = session.get("closed_at") or _now()
        _save(sessions)
        return session


def delete_session(session_id: str) -> bool:
    with _lock:
        sessions = _load()
        if sessions.pop(session_id, None) is None:
            return False
        _save(sessions)
        return True


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register the scanner page and its HTTP API."""

    def _product_name(barcode: str) -> str | None:
        row = find_barcode(client, barcode)
        if row is None:
            return None
        return client.get(f"/api/objects/products/{int(row['product_id'])}").get("name")

    def _with_names(session: dict[str, Any]) -> dict[str, Any]:
        return {
            **session,
            "lines": [
                {"barcode": code, "count": n, "product_name": _product_name(code)}
                for code, n in session["scans"].items()
            ],
        }

    @mcp.custom_route("/scan", methods=["GET"])
    async def scan_page(request: Request) -> HTMLResponse:
        html = files("grocy_mcp").joinpath("static/scan.html").read_text(encoding="utf-8")
        return HTMLResponse(html)

    @mcp.custom_route("/scan/api/locations", methods=["GET"])
    async def scan_locations(request: Request) -> JSONResponse:
        locations = client.get("/api/objects/locations")
        return JSONResponse(
            sorted(
                ({"id": int(loc["id"]), "name": loc.get("name")} for loc in locations),
                key=lambda loc: (loc["name"] or "").casefold(),
            )
        )

    @mcp.custom_route("/scan/api/sessions", methods=["POST"])
    async def scan_start(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            location = client.get(f"/api/objects/locations/{int(body['location_id'])}")
        except Exception:
            return JSONResponse({"error": "Unknown location"}, status_code=400)
        session = start_session(int(location["id"]), location.get("name"))
        return JSONResponse(_with_names(session))

    @mcp.custom_route("/scan/api/sessions/{session_id}", methods=["GET"])
    async def scan_get(request: Request) -> JSONResponse:
        session = get_session(request.path_params["session_id"])
        if session is None:
            return JSONResponse({"error": "Unknown session"}, status_code=404)
        return JSONResponse(_with_names(session))

    @mcp.custom_route("/scan/api/sessions/{session_id}/scans", methods=["POST"])
    async def scan_count(request: Request) -> JSONResponse:
        body = await request.json()
        delta = int(body.get("delta", 1))
        if delta not in (-1, 1):
            return JSONResponse({"error": "delta must be 1 or -1"}, status_code=400)
        session = count_scan(
            request.path_params["session_id"], str(body.get("barcode") or ""), delta
        )
        if session is None:
            return JSONResponse(
                {"error": "No open session with that ID, or empty barcode"}, status_code=409
            )
        return JSONResponse(_with_names(session))

    @mcp.custom_route("/scan/api/sessions/{session_id}/close", methods=["POST"])
    async def scan_close(request: Request) -> JSONResponse:
        session = close_session(request.path_params["session_id"])
        if session is None:
            return JSONResponse({"error": "Unknown session"}, status_code=404)
        return JSONResponse(_with_names(session))
