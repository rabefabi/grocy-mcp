"""
The scan list: products the user scanned or typed on the scanner page
(``/scan``), to consume or open them from the page, to talk about them with
the assistant (``get_scan_list``), or to book them as the inventory of one
location (``book_scan_list_as_inventory``). There is one, global; it stays
until the page empties it, the assistant clears it, or its lines are booked.
It lives in a JSON file in the data directory, so it survives a restart.

The list holds lines, keyed ``b:<barcode>`` for a scanned barcode,
``p:<product id>`` for a product picked by name or by its Grocycode, or ``n:<name>`` for a name
the user typed that matches no product (yet). Each line has ``count``, the
number of packages (a fraction for an opened one), and optionally ``label``,
a name the user typed to tell unknown barcodes apart (only a hint: the
barcode stays the key).
"""

from __future__ import annotations

import json
import logging
import math
import threading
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
from .utils.units import Factors, conversion_factors, convert, convertible_unit_ids

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from .client import GrocyClient

log = logging.getLogger("grocy_mcp")

_lock = threading.Lock()

LIST_ID = "list"


def _path() -> Path:
    return Path(get_settings().data_dir) / "scan_sessions.json"


def _load() -> dict[str, Any] | None:
    """The stored list, None before first use.

    The file maps IDs to lists; any key other than ``list`` is an inventory
    session of an older version, dropped here.
    """
    path = _path()
    if not path.exists():
        return None
    stored = json.loads(path.read_text(encoding="utf-8"))
    if set(stored) - {LIST_ID}:
        log.info("Dropping %d stored inventory sessions", len(set(stored) - {LIST_ID}))
        _save(stored.get(LIST_ID))
    return stored.get(LIST_ID)


def _save(scans: dict[str, Any] | None) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    content = {} if scans is None else {LIST_ID: scans}
    tmp.write_text(json.dumps(content, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stored_list() -> dict[str, Any] | None:
    """The scan list as stored, None if it was never used."""
    with _lock:
        return _load()


def _new_list() -> dict[str, Any]:
    return {"id": LIST_ID, "created_at": _now(), "lines": {}}


def scan_list(restart: bool = False) -> dict[str, Any]:
    """The scan list, created on first use; restart empties it."""
    with _lock:
        current = _load()
        if current is None or restart:
            current = _new_list()
            _save(current)
        return current


def update_line(
    *,
    barcode: str = "",
    product_id: int | None = None,
    name: str = "",
    delta: float = 0,
    count: float | None = None,
    label: str | None = None,
    remove: bool = False,
) -> dict[str, Any] | None:
    """Change one line of the scan list. None without barcode, product_id or name.

    delta adds packages; count sets them; label sets the user's name hint
    (empty clears it); remove drops the line. A line at 0 stays (the page
    greys it out) but is left out of summaries.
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
        scans = _load() or _new_list()
        line = scans["lines"].get(key) or {**line, "count": 0.0}
        if label is not None:
            line["label"] = label.strip() or None
        elif count is not None:
            line["count"] = float(count)
        else:
            line["count"] += delta
        line["count"] = max(0.0, line["count"])
        if remove:
            scans["lines"].pop(key, None)
        else:
            scans["lines"][key] = line
        _save(scans)
        return scans


def remove_lines(keys: list[str]) -> dict[str, Any]:
    """Drop lines from the scan list (booked ones); unknown keys are ignored."""
    with _lock:
        scans = _load() or _new_list()
        for key in keys:
            scans["lines"].pop(key, None)
        _save(scans)
        return scans


def edit_lines(ops: list[tuple[str, str, dict[str, Any] | None, float]]) -> dict[str, Any]:
    """Apply checked edits to the scan list in one go (update_scan_list).

    Each op is (action, key, line, count): "set" sets the line's count,
    creating it from line if missing; "add" adds count to it, creating it
    likewise; "remove" drops it.
    """
    with _lock:
        scans = _load() or _new_list()
        for action, key, line, count in ops:
            if action == "remove":
                scans["lines"].pop(key, None)
                continue
            current = scans["lines"].get(key) or {**(line or {}), "count": 0.0}
            current["count"] = max(0.0, (current["count"] if action == "add" else 0.0) + count)
            scans["lines"][key] = current
        _save(scans)
        return scans


def _ident(raw: dict[str, Any]) -> dict[str, Any]:
    """update_line's arguments for a stored line (it has one of barcode, product_id, name)."""
    return {
        "barcode": str(raw.get("barcode") or ""),
        "product_id": None if raw.get("product_id") is None else int(raw["product_id"]),
        "name": str(raw.get("name") or ""),
    }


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


def package(
    product: dict[str, Any],
    barcode_row: dict[str, Any] | None,
    factors: Factors,
    measures: set[int],
) -> tuple[float, int] | None:
    """A package as (amount, unit ID) before conversion; None if unknown (see per_package)."""
    stock_qu = int(product["qu_id_stock"])
    if barcode_row and barcode_row.get("amount"):
        return float(barcode_row["amount"]), int(barcode_row.get("qu_id") or stock_qu)
    purchase_qu = int(product.get("qu_id_purchase") or stock_qu)
    if purchase_qu in measures:
        return None
    return 1.0, purchase_qu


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
    size = package(product, barcode_row, factors, measures)
    if size is None:
        return None
    return convert(factors, int(product["id"]), size[0], size[1], int(product["qu_id_stock"]))


def resolve_lines(client: GrocyClient, scans: dict[str, Any]) -> list[dict[str, Any]]:
    """The scan list's lines with product, stock unit and stock amount.

    Each line: key, barcode, name (typed by the user), product_id,
    product_name (None for an unknown barcode or name), count, label,
    unit_name, per_package and stock_amount (count x per_package in the stock
    unit; None when the package size is unknown), and package: the package
    size as set {amount, unit_name, count_unit} (None when unknown);
    count_unit is True for a unit that is no measure and has no conversion to
    one for the product (a piece, not a weight: such a size cannot be checked
    against a weight on the package).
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
    for key, line in scans["lines"].items():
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
            "label": line.get("label"),
            "unit_name": None,
            "per_package": None,
            "stock_amount": None,
            "package": None,
        }
        if product:
            raw = package(product, row, factors, measures)
            if raw is not None:
                out["package"] = {
                    "amount": raw[0],
                    "unit_name": unit_names.get(raw[1]),
                    "count_unit": not convertible_unit_ids(factors, int(product["id"]), raw[1]) & measures,
                }
            size = per_package(product, row, factors, measures)
            out["unit_name"] = unit_names.get(product.get("qu_id_stock"))
            out["per_package"] = size
            if size is not None:
                out["stock_amount"] = round(line["count"] * size, 6)
        resolved.append(out)
    return resolved


def _entries(client: GrocyClient) -> dict[int, list[dict[str, Any]]]:
    """Stock entries per product, in the order Grocy uses them: opened, then due first."""
    per: dict[int, list[dict[str, Any]]] = {}
    for e in client.get("/api/objects/stock"):
        per.setdefault(int(e["product_id"]), []).append({
            "amount": float(e.get("amount") or 0),
            "open": bool(int(e.get("open") or 0)),
            "location_id": int(e.get("location_id") or 0),
            "due": (str(e.get("best_before_date") or ""), str(e.get("purchased_date") or "")),
        })
    for entries in per.values():
        entries.sort(key=lambda e: (not e["open"], e["due"]))
    return per


def _rest(amount: float, package_size: float) -> float:
    """What is left of the started package in amount; a whole one if none is started."""
    rest = math.fmod(amount, package_size)
    close = package_size * 1e-3  # float noise, not a started package
    return package_size if rest < close or package_size - rest < close else rest


def plan_booking(
    action: str, line: dict[str, Any], entries: list[dict[str, Any]], typed: float | None = None
) -> dict[str, Any]:
    """What consume or open books for a resolved line: {amount, packages} or {reason}.

    Consuming takes the started package first: an opened entry, otherwise the
    fraction left over in stock. Never more than is there; opening only counts
    unopened stock. typed (an amount entered on the page) replaces the computed one.
    Both keys are missing when the page has to ask for the amount.
    """
    if line["product_id"] is None:
        return {"reason": "not in Grocy"}
    total: float = sum((e["amount"] for e in entries), 0.0)
    available: float = total if action == "consume" else sum((e["amount"] for e in entries if not e["open"]), 0.0)
    if total <= 0:
        return {"reason": "no stock"}
    if available <= 0:
        return {"reason": "already open"}
    size = line["per_package"]
    if typed is not None:
        amount = typed
    else:
        count = line["count"]
        if not count:
            return {"reason": "quantity is 0"}
        if size is None:
            return {}
        wanted = float(count * size)
        if action == "consume" and count >= 1:
            opened = next((e["amount"] for e in entries if e["open"]), total)
            wanted += _rest(opened, size) - size
        amount = min(wanted, available)
    amount = round(amount, 6)
    return {"amount": amount, "packages": round(amount / size, 6) if size else None}


def _simulate(action: str, amount: float, entries: list[dict[str, Any]]) -> None:
    """Apply a planned booking to entries, for the preview of several lines."""
    for e in list(entries):
        if amount <= 0:
            break
        if action == "open" and e["open"]:
            continue
        take = min(amount, e["amount"])
        amount -= take
        if action == "open":
            entries.append({**e, "amount": take, "open": True})
        e["amount"] -= take
    entries.sort(key=lambda e: (not e["open"], e["due"]))


def _location_stock(
    entries: list[dict[str, Any]], names: dict[Any, str | None]
) -> list[dict[str, Any]]:
    per: dict[int, dict[str, Any]] = {}
    for e in entries:
        loc = per.setdefault(
            e["location_id"], {"location_name": names.get(e["location_id"]), "amount": 0.0, "opened": 0.0}
        )
        loc["amount"] += e["amount"]
        loc["opened"] += e["amount"] if e["open"] else 0.0
    return sorted(
        ({**l, "amount": round(l["amount"], 6), "opened": round(l["opened"], 6)} for l in per.values() if l["amount"] > 0),
        key=lambda l: str(l["location_name"] or ""),
    )


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register the scanner page and its HTTP API."""

    def _for_page(scans: dict[str, Any]) -> dict[str, Any]:
        """The list with each line's stock per location and what consume and open would book."""
        entries = _entries(client)
        names = names_by_id(client.get("/api/objects/locations"))
        lines = resolve_lines(client, scans)
        for line in lines:
            own = entries.get(line["product_id"], [])
            line["stock"] = _location_stock(own, names)
            for action in ("consume", "open"):
                line[action] = plan_booking(action, line, own)
        return {**scans, "lines": lines}

    # /scan/ too: Starlette's slash redirect points to an absolute /scan, which
    # loses a proxy's path prefix (Home Assistant Ingress).
    @mcp.custom_route("/scan", methods=["GET"])
    @mcp.custom_route("/scan/", methods=["GET"])
    async def scan_page(request: Request) -> HTMLResponse:
        html = files("grocy_mcp").joinpath("static/scan.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("__VERSION__", __version__))

    @mcp.custom_route("/scan/api/products", methods=["GET"])
    async def scan_products(request: Request) -> JSONResponse:
        return JSONResponse(_names(client.get("/api/objects/products")))

    @mcp.custom_route("/scan/api/stock/{product_id:int}", methods=["GET"])
    async def scan_stock(request: Request) -> JSONResponse:
        """A product's stock in its stock unit: amount, and unopened (what can be opened)."""
        stock = client.get(f"/api/stock/products/{request.path_params['product_id']}")
        amount = float(stock.get("stock_amount") or 0)
        opened = float(stock.get("stock_amount_opened") or 0)
        return JSONResponse({"amount": round(amount, 6), "unopened": round(amount - opened, 6)})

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

    @mcp.custom_route("/scan/api/list", methods=["POST"])
    async def scan_list_open(request: Request) -> JSONResponse:
        """The scan list; body {"restart": true} empties it."""
        body = await request.json()
        return JSONResponse(_for_page(scan_list(restart=bool(body.get("restart")))))

    @mcp.custom_route("/scan/api/list/book", methods=["POST"])
    async def scan_list_book(request: Request) -> JSONResponse:
        """Consume or open scan list lines in Grocy; booked lines leave the list.

        Body: {"action": "consume" | "open", "keys": [...], "amounts": {key: amount},
        "preview": false}. A line is booked with its amount from amounts (in the
        stock unit), otherwise as plan_booking says; lines it cannot book are
        skipped with a reason. Each booked line comes back with amount, packages
        and its Grocy transaction_id and stored line, for /list/undo. preview
        books nothing and returns only booked and skipped.
        """
        body = await request.json()
        action = body.get("action")
        if action not in ("consume", "open"):
            return JSONResponse({"error": "action must be consume or open"}, status_code=400)
        preview = bool(body.get("preview"))
        keys = [str(k) for k in body.get("keys") or []]
        try:
            amounts = {str(k): float(v) for k, v in (body.get("amounts") or {}).items()}
        except (AttributeError, TypeError, ValueError):
            amounts = {"": math.nan}
        if not all(math.isfinite(a) and a > 0 for a in amounts.values()):
            return JSONResponse({"error": "amounts must be numbers above 0"}, status_code=400)
        stored = scan_list()["lines"]
        lines = {l["key"]: l for l in resolve_lines(client, scan_list())}
        entries = _entries(client)
        booked, skipped = [], []
        for key in keys:
            line = lines.get(key)
            if line is None:
                continue
            name = line["product_name"] or line["name"] or line["label"] or line["barcode"]
            own = entries.get(line["product_id"], [])
            plan = plan_booking(action, line, own, amounts.get(key))
            if "amount" not in plan:
                skipped.append({"key": key, "name": name, "reason": plan.get("reason", "package size unknown")})
                continue
            item = {"key": key, "name": name, **plan, "unit_name": line["unit_name"]}
            if preview:
                _simulate(action, plan["amount"], own)
                booked.append(item)
                continue
            try:
                rows = client.post(
                    f"/api/stock/products/{line['product_id']}/{action}",
                    {"amount": plan["amount"]},
                )
            except Exception as e:
                skipped.append({"key": key, "name": name, "reason": str(e)})
                continue
            rows = rows if isinstance(rows, list) else []
            booked.append({
                **item,
                "transaction_id": next(
                    (r.get("transaction_id") for r in rows if r.get("transaction_id")), None
                ),
                "line": stored[key],
            })
            remove_lines([key])
            entries = _entries(client)  # another line may be the same product
        if preview:
            return JSONResponse({"booked": booked, "skipped": skipped})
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
            update_line(**_ident(raw), delta=float(raw.get("count") or 0))
        return JSONResponse({"list": _for_page(scan_list()), "failed": failed})

    @mcp.custom_route("/scan/api/list/lines", methods=["POST"])
    async def scan_line(request: Request) -> JSONResponse:
        """Body: barcode, product_id or name, and one of delta (+1/-1), count, label, remove."""
        body = await request.json()
        try:
            delta = float(body.get("delta") or 0)
            count = None if body.get("count") is None else float(body["count"])
            product_id = None if body.get("product_id") is None else int(body["product_id"])
        except (TypeError, ValueError):
            return JSONResponse({"error": "delta and count must be numbers"}, status_code=400)
        if product_id is not None and delta > 0 and not any(
            int(p["id"]) == product_id for p in client.get("/api/objects/products")
        ):  # a Grocycode of a deleted product
            return JSONResponse({"error": f"No Grocy product with ID {product_id}"}, status_code=404)
        scans = update_line(
            barcode=str(body.get("barcode") or ""),
            product_id=product_id,
            name=str(body.get("name") or ""),
            delta=delta,
            count=count,
            label=None if body.get("label") is None else str(body["label"]),
            remove=bool(body.get("remove")),
        )
        if scans is None:
            return JSONResponse({"error": "No barcode, product_id or name"}, status_code=400)
        return JSONResponse(_for_page(scans))


def _names(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        ({"id": int(o["id"]), "name": o.get("name")} for o in objects),
        key=lambda o: (o["name"] or "").casefold(),
    )
