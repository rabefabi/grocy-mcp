"""
Scan sessions: what was counted at one location during an inventory.

The scanner page (``/scan``) writes them here over a small HTTP API; the MCP
tool ``get_scan_session`` reads them, and ``set_stock_amount`` deletes a
session once it is booked. Sessions live in one JSON file in the data
directory, so they survive a restart. There is at most one session per
location: starting a new one replaces the old one.

The **scan list** is a session without location under the fixed ID
``list``: products the user scanned or typed to talk about with the
assistant (``get_scan_list``), counted only as a number of scans. Nothing is
booked from it. There is one; it stays until the page starts a new one or
the tool clears it, and it is never closed.

A session holds lines, keyed ``b:<barcode>`` for a scanned barcode,
``p:<product id>`` for a product picked by name, or ``n:<name>`` for a name
the user typed that matches no product (yet). Each line has ``count``,
the number of packages (fractions for opened ones), optionally ``amount``,
the total in the product's stock unit, which then wins over ``count``, and
optionally ``label``, a name the user typed to tell unknown barcodes apart
(only a hint: the barcode stays the key).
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

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from . import __version__
from .config import get_settings
from .tools.openfoodfacts import lookup_barcode
from .utils.barcodes import barcode_key, clean_barcode
from .utils.shape import names_by_id
from .utils.units import Factors, conversion_factors, convert

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .client import GrocyClient

log = logging.getLogger("grocy_mcp")

_lock = threading.Lock()

LIST_ID = "list"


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
        closed = [s for k, s in _load().items() if s.get("closed_at") and k != LIST_ID]
    return max(closed, key=lambda s: s["closed_at"]) if closed else None


def open_sessions() -> list[dict[str, Any]]:
    with _lock:
        return [s for k, s in _load().items() if not s.get("closed_at") and k != LIST_ID]


def scan_list(restart: bool = False) -> dict[str, Any]:
    """The scan list, created on first use; restart empties it."""
    with _lock:
        sessions = _load()
        current = sessions.get(LIST_ID)
        if current is None or restart:
            current = {
                "id": LIST_ID,
                "location_id": None,
                "location_name": None,
                "created_at": _now(),
                "closed_at": None,
                "lines": {},
            }
            sessions[LIST_ID] = current
            _save(sessions)
        return current


def _new_session(location_id: int, location_name: str | None) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:12],
        "location_id": location_id,
        "location_name": location_name,
        "created_at": _now(),
        "closed_at": None,
        "lines": {},
    }


def start_session(location_id: int, location_name: str | None) -> dict[str, Any]:
    """A new open session for the location; an older one there is dropped."""
    session = _new_session(location_id, location_name)
    with _lock:
        sessions = {
            k: s for k, s in _load().items() if s["location_id"] != location_id
        }
        sessions[session["id"]] = session
        _save(sessions)
    return session


def update_line(
    session_id: str,
    *,
    barcode: str = "",
    product_id: int | None = None,
    name: str = "",
    delta: float = 0,
    count: float | None = None,
    amount: float | None = None,
    label: str | None = None,
    remove: bool = False,
) -> dict[str, Any] | None:
    """Change one line of an open session. None if there is no such open session.

    delta adds packages; count sets the packages and clears the amount;
    amount sets the total in the stock unit; label sets the user's name
    hint (empty clears it); remove drops the line. A line
    at 0 stays (the page greys it out) but is left out of the summary.
    """
    code = clean_barcode(barcode)
    if code:
        key, line = f"b:{code}", {"barcode": code}
    elif product_id is not None:
        key, line = f"p:{int(product_id)}", {"product_id": int(product_id)}
    elif " ".join(name.split()):
        clean = " ".join(name.split())
        key, line = f"n:{clean.lower()}", {"name": clean}  # lower(), as the page keys it
    else:
        return None
    with _lock:
        sessions = _load()
        session = sessions.get(session_id)
        if session is None or session.get("closed_at"):
            return None
        line = session["lines"].get(key) or {**line, "count": 0.0, "amount": None}
        if label is not None:
            line["label"] = label.strip() or None
        elif amount is not None:
            line["amount"] = float(amount)
        elif count is not None:
            line["count"], line["amount"] = float(count), None
        else:
            line["count"] += delta
        line["count"] = max(0.0, line["count"])
        if line["amount"] is not None:
            line["amount"] = max(0.0, line["amount"])
        if remove:
            session["lines"].pop(key, None)
        else:
            session["lines"][key] = line
        _save(sessions)
        return session


def move_session(
    session_id: str, location_id: int, location_name: str | None
) -> dict[str, Any] | None:
    """Move an open session to another location, scans included (the user picked
    the wrong one). A session already open there is dropped. None if no open session."""
    with _lock:
        sessions = _load()
        session = sessions.get(session_id)
        if session is None or session.get("closed_at") or session_id == LIST_ID:
            return None
        sessions = {
            k: s for k, s in sessions.items()
            if k == session_id or s["location_id"] != location_id
        }
        session["location_id"], session["location_name"] = location_id, location_name
        _save(sessions)
        return session


def move_to_inventory(
    keys: list[str], location_id: int, location_name: str | None
) -> dict[str, Any]:
    """Move scan list lines into the location's open session (created if there is
    none; a closed one there is dropped, as by start_session). Counts add up; a
    line with an entered amount there keeps that amount."""
    with _lock:
        sessions = _load()
        scans = sessions.get(LIST_ID, {}).get("lines", {})
        target = next(
            (s for k, s in sessions.items()
             if k != LIST_ID and not s.get("closed_at") and s["location_id"] == location_id),
            None,
        )
        if target is None:
            sessions = {k: s for k, s in sessions.items() if s["location_id"] != location_id}
            target = _new_session(location_id, location_name)
            sessions[target["id"]] = target
        for key in keys:
            line = scans.pop(key, None)
            if line is None:
                continue
            have = target["lines"].get(key)
            if have:
                have["count"] += line["count"]
            else:
                target["lines"][key] = {**line, "amount": None}
        _save(sessions)
        return target


def _ident(raw: dict[str, Any]) -> dict[str, Any]:
    """update_line's arguments for a stored line (it has one of barcode, product_id, name)."""
    return {
        "barcode": str(raw.get("barcode") or ""),
        "product_id": None if raw.get("product_id") is None else int(raw["product_id"]),
        "name": str(raw.get("name") or ""),
    }


def close_session(session_id: str) -> dict[str, Any] | None:
    with _lock:
        sessions = _load()
        session = sessions.get(session_id)
        if session is None or session_id == LIST_ID:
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


def measure_units(client: GrocyClient) -> set[int]:
    """Units with a conversion for all products, such as g and kg or ml and l.

    One of them is a measure, never a package: a product bought in g has no
    package size until its barcode carries one. Container units (can, pack)
    have only product-specific conversions.
    """
    return {
        int(qu)
        for c in client.get("/api/objects/quantity_unit_conversions")
        if c.get("product_id") is None
        for qu in (c["from_qu_id"], c["to_qu_id"])
    }


def per_package(
    product: dict[str, Any],
    barcode_row: dict[str, Any] | None,
    factors: Factors,
    measures: set[int],
) -> float | None:
    """Stock amount one package stands for; None if unknown.

    The barcode's amount (package size) in its unit, otherwise one purchase
    unit of the product unless that is a measure unit (1 g is no package);
    converted to the stock unit.
    """
    pid = int(product["id"])
    stock_qu = int(product["qu_id_stock"])
    if barcode_row and barcode_row.get("amount"):
        qu = int(barcode_row.get("qu_id") or stock_qu)
        return convert(factors, pid, float(barcode_row["amount"]), qu, stock_qu)
    purchase_qu = int(product.get("qu_id_purchase") or stock_qu)
    if purchase_qu in measures:
        return None
    return convert(factors, pid, 1.0, purchase_qu, stock_qu)


def resolve_lines(client: GrocyClient, session: dict[str, Any]) -> list[dict[str, Any]]:
    """The session's lines with product, stock unit and stock amount.

    Each line: key, barcode, name (typed by the user), product_id,
    product_name (None for an unknown barcode or name), count, amount, label, unit_name, per_package and stock_amount (the
    line in the stock unit; None when the package size is unknown).
    """
    barcodes = {
        barcode_key(str(r.get("barcode") or "")): r
        for r in sorted(
            client.get("/api/objects/product_barcodes"), key=lambda r: -int(r["id"])
        )
    }  # oldest row wins on equal keys, as in find_barcode
    products = {int(p["id"]): p for p in client.get("/api/objects/products")}
    by_name = {" ".join(str(p.get("name") or "").split()).casefold(): pid for pid, p in products.items()}
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))
    factors = conversion_factors(client)
    measures = measure_units(client)

    resolved = []
    for key, line in session["lines"].items():
        row = barcodes.get(barcode_key(line["barcode"])) if line.get("barcode") else None
        pid = int(row["product_id"]) if row else line.get("product_id")
        if line.get("name"):  # a typed name resolves once a product carries it
            pid = by_name.get(line["name"].casefold())
        product = products.get(pid) if pid is not None else None
        out: dict[str, Any] = {
            "key": key,
            "barcode": line.get("barcode"),
            "name": line.get("name"),
            "product_id": pid if product else None,
            "product_name": product.get("name") if product else None,
            "count": line["count"],
            "amount": line["amount"],
            "label": line.get("label"),
            "unit_name": None,
            "per_package": None,
            "stock_amount": None,
        }
        if product:
            size = per_package(product, row, factors, measures)
            out["unit_name"] = unit_names.get(product.get("qu_id_stock"))
            out["per_package"] = size
            if line["amount"] is not None:
                out["stock_amount"] = line["amount"]
            elif size is not None:
                out["stock_amount"] = round(line["count"] * size, 6)
        resolved.append(out)
    return resolved


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register the scanner page and its HTTP API."""

    def _for_page(session: dict[str, Any]) -> dict[str, Any]:
        return {**session, "lines": resolve_lines(client, session)}

    # /scan/ too: Starlette's slash redirect points to an absolute /scan, which
    # loses a proxy's path prefix (Home Assistant Ingress).
    @mcp.custom_route("/scan", methods=["GET"])
    @mcp.custom_route("/scan/", methods=["GET"])
    async def scan_page(request: Request) -> HTMLResponse:
        html = files("grocy_mcp").joinpath("static/scan.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("__VERSION__", __version__))

    @mcp.custom_route("/scan/api/locations", methods=["GET"])
    async def scan_locations(request: Request) -> JSONResponse:
        return JSONResponse(_names(client.get("/api/objects/locations")))

    @mcp.custom_route("/scan/api/products", methods=["GET"])
    async def scan_products(request: Request) -> JSONResponse:
        return JSONResponse(_names(client.get("/api/objects/products")))

    @mcp.custom_route("/scan/api/off/{barcode}", methods=["GET"])
    async def scan_off(request: Request) -> JSONResponse:
        """Name, brand and package size from Open Food Facts, for unknown barcodes."""
        barcode = clean_barcode(request.path_params["barcode"])
        found = await run_in_threadpool(lookup_barcode, barcode)  # cached there
        if found.get("status") not in ("found", "not_found", "invalid_barcode"):
            return JSONResponse({"status": "unavailable"})
        return JSONResponse(
            {k: found.get(k) for k in ("status", "product_name", "brands", "quantity")}
        )

    @mcp.custom_route("/scan/api/sessions", methods=["POST"])
    async def scan_start(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            location = client.get(f"/api/objects/locations/{int(body['location_id'])}")
        except Exception:
            return JSONResponse({"error": "Unknown location"}, status_code=400)
        session = start_session(int(location["id"]), location.get("name"))
        return JSONResponse(_for_page(session))

    @mcp.custom_route("/scan/api/list", methods=["POST"])
    async def scan_list_open(request: Request) -> JSONResponse:
        """The scan list (a session with ID ``list``); body {"restart": true} empties it."""
        body = await request.json()
        return JSONResponse(_for_page(scan_list(restart=bool(body.get("restart")))))

    @mcp.custom_route("/scan/api/list/book", methods=["POST"])
    async def scan_list_book(request: Request) -> JSONResponse:
        """Consume or open scan list lines in Grocy; booked lines leave the list.

        Body: {"action": "consume" | "open", "keys": [...]}. A line is booked with
        its scans times the package size; lines without a Grocy product or
        package size are skipped with a reason. Each booked line comes back with
        its Grocy transaction_id and the stored line, for /list/undo.
        """
        body = await request.json()
        action = body.get("action")
        if action not in ("consume", "open"):
            return JSONResponse({"error": "action must be consume or open"}, status_code=400)
        keys = [str(k) for k in body.get("keys") or []]
        stored = scan_list()["lines"]
        lines = {l["key"]: l for l in resolve_lines(client, scan_list())}
        booked, skipped = [], []
        for key in keys:
            line = lines.get(key)
            if line is None:
                continue
            name = line["product_name"] or line["name"] or line["barcode"]
            if line["product_id"] is None:
                skipped.append({"key": key, "name": name, "reason": "not in Grocy"})
                continue
            if not line["stock_amount"]:
                skipped.append({"key": key, "name": name, "reason": "package size unknown"})
                continue
            try:
                rows = client.post(
                    f"/api/stock/products/{line['product_id']}/{action}",
                    {"amount": line["stock_amount"]},
                )
            except Exception as e:
                skipped.append({"key": key, "name": name, "reason": str(e)})
                continue
            rows = rows if isinstance(rows, list) else []
            booked.append({
                "key": key,
                "name": name,
                "amount": line["stock_amount"],
                "unit_name": line["unit_name"],
                "transaction_id": next(
                    (r.get("transaction_id") for r in rows if r.get("transaction_id")), None
                ),
                "line": stored[key],
            })
            update_line(LIST_ID, **_ident(stored[key]), remove=True)
        return JSONResponse(
            {"list": _for_page(scan_list()), "booked": booked, "skipped": skipped}
        )

    @mcp.custom_route("/scan/api/list/undo", methods=["POST"])
    async def scan_list_undo(request: Request) -> JSONResponse:
        """Undo bookings from /list/book and put their lines back on the list.

        Body: {"items": [{"transaction_id": ..., "line": {...}}]}, as /list/book
        returned them. A line whose undo fails stays off the list.
        """
        body = await request.json()
        failed = []
        for item in body.get("items") or []:
            raw = item.get("line") or {}
            try:
                client.post(f"/api/stock/transactions/{item['transaction_id']}/undo", {})
            except Exception as e:
                failed.append({"line": raw, "reason": str(e)})
                continue
            update_line(LIST_ID, **_ident(raw), delta=float(raw.get("count") or 0))
        return JSONResponse({"list": _for_page(scan_list()), "failed": failed})

    @mcp.custom_route("/scan/api/list/inventory", methods=["POST"])
    async def scan_list_inventory(request: Request) -> JSONResponse:
        """Move scan list lines into the open inventory session of a location.

        Body: {"location_id": ..., "keys": [...]}. Returns the list and the
        session (id, location_name).
        """
        body = await request.json()
        try:
            location = client.get(f"/api/objects/locations/{int(body['location_id'])}")
        except Exception:
            return JSONResponse({"error": "Unknown location"}, status_code=400)
        session = move_to_inventory(
            [str(k) for k in body.get("keys") or []], int(location["id"]), location.get("name")
        )
        return JSONResponse({
            "list": _for_page(scan_list()),
            "session": {"id": session["id"], "location_name": session["location_name"]},
        })

    @mcp.custom_route("/scan/api/sessions/{session_id}", methods=["GET"])
    async def scan_get(request: Request) -> JSONResponse:
        session = get_session(request.path_params["session_id"])
        if session is None:
            return JSONResponse({"error": "Unknown session"}, status_code=404)
        return JSONResponse(_for_page(session))

    @mcp.custom_route("/scan/api/sessions/{session_id}/lines", methods=["POST"])
    async def scan_line(request: Request) -> JSONResponse:
        """Body: barcode, product_id or name, and one of delta (+1/-1), count, amount, label, remove."""
        body = await request.json()
        try:
            delta = float(body.get("delta") or 0)
            count = None if body.get("count") is None else float(body["count"])
            amount = None if body.get("amount") is None else float(body["amount"])
            product_id = None if body.get("product_id") is None else int(body["product_id"])
        except (TypeError, ValueError):
            return JSONResponse({"error": "delta, count, amount must be numbers"}, status_code=400)
        session = update_line(
            request.path_params["session_id"],
            barcode=str(body.get("barcode") or ""),
            product_id=product_id,
            name=str(body.get("name") or ""),
            delta=delta,
            count=count,
            amount=amount,
            label=None if body.get("label") is None else str(body["label"]),
            remove=bool(body.get("remove")),
        )
        if session is None:
            return JSONResponse(
                {"error": "No open session with that ID, or no barcode, product_id or name"},
                status_code=409,
            )
        return JSONResponse(_for_page(session))

    @mcp.custom_route("/scan/api/sessions/{session_id}/location", methods=["POST"])
    async def scan_move(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            location = client.get(f"/api/objects/locations/{int(body['location_id'])}")
        except Exception:
            return JSONResponse({"error": "Unknown location"}, status_code=400)
        session = move_session(
            request.path_params["session_id"], int(location["id"]), location.get("name")
        )
        if session is None:
            return JSONResponse({"error": "No open session with that ID"}, status_code=409)
        return JSONResponse(_for_page(session))

    @mcp.custom_route("/scan/api/sessions/{session_id}/close", methods=["POST"])
    async def scan_close(request: Request) -> JSONResponse:
        session = close_session(request.path_params["session_id"])
        if session is None:
            return JSONResponse({"error": "Unknown session"}, status_code=404)
        return JSONResponse(_for_page(session))


def _names(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        ({"id": int(o["id"]), "name": o.get("name")} for o in objects),
        key=lambda o: (o["name"] or "").casefold(),
    )
