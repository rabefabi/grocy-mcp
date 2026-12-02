"""
Scan session tool: read what was scanned at a location during an inventory.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .. import scan_sessions
from ..utils.annotations import READ_ONLY
from ..utils.barcodes import barcode_key
from ..utils.shape import names_by_id
from ..utils.units import conversion_factors, convert

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient


def _per_scan(
    product: dict[str, Any], row: dict[str, Any], factors: dict[Any, float]
) -> float | None:
    """Stock amount one scan of this barcode stands for; None if unknown.

    The barcode's amount (package size) in its unit, otherwise one purchase
    unit of the product; converted to the stock unit.
    """
    pid = int(product["id"])
    stock_qu = int(product["qu_id_stock"])
    if row.get("amount"):
        qu = int(row.get("qu_id") or stock_qu)
        return convert(factors, pid, float(row["amount"]), qu, stock_qu)
    return convert(factors, pid, 1.0, int(product.get("qu_id_purchase") or stock_qu), stock_qu)


def summarize(client: GrocyClient, session: dict[str, Any]) -> dict[str, Any]:
    """A session with its scans resolved to products and compared to stock."""
    loc_id = int(session["location_id"])
    barcodes = {
        barcode_key(str(r.get("barcode") or "")): r
        for r in sorted(
            client.get("/api/objects/product_barcodes"), key=lambda r: -int(r["id"])
        )
    }  # oldest row wins on equal keys, as in find_barcode
    products = {int(p["id"]): p for p in client.get("/api/objects/products")}
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))
    factors = conversion_factors(client)

    current: dict[int, float] = {}
    for e in client.get(f"/api/stock/locations/{loc_id}/entries"):
        pid = int(e["product_id"])
        current[pid] = current.get(pid, 0.0) + float(e.get("amount") or 0)

    lines: dict[int, dict[str, Any]] = {}
    unknown: list[dict[str, Any]] = []
    for code, scans in session["scans"].items():
        row = barcodes.get(barcode_key(code))
        product = products.get(int(row["product_id"])) if row else None
        if row is None or product is None:
            unknown.append({"barcode": code, "scans": scans})
            continue
        pid = int(product["id"])
        line = lines.setdefault(
            pid,
            {
                "product_id": pid,
                "product_name": product.get("name"),
                "barcodes": [],
                "scans": 0,
                "counted": 0.0,
                "current": current.get(pid, 0.0),
                "unit_name": unit_names.get(product.get("qu_id_stock")),
            },
        )
        line["barcodes"].append(code)
        line["scans"] += scans
        per_scan = _per_scan(product, row, factors)
        if per_scan is None:
            line["issue"] = (
                f"Unknown package size for barcode {code}: set it with "
                "add_product_barcode(amount=...) or ask the user how much is there"
            )
        if line["counted"] is not None:
            line["counted"] = None if per_scan is None else line["counted"] + scans * per_scan

    for line in lines.values():
        if line["counted"] is not None:
            line["counted"] = round(line["counted"], 6)
            line["change"] = round(line["counted"] - line["current"], 6)

    not_scanned = [
        {
            "product_id": pid,
            "product_name": products.get(pid, {}).get("name"),
            "current": amount,
            "unit_name": unit_names.get(products.get(pid, {}).get("qu_id_stock")),
        }
        for pid, amount in sorted(current.items())
        if amount > 0 and pid not in lines
    ]
    return {
        "session_id": session["id"],
        "location": {"id": loc_id, "name": session.get("location_name")},
        "created_at": session.get("created_at"),
        "closed_at": session.get("closed_at"),
        "products": sorted(lines.values(), key=lambda l: (l["product_name"] or "").casefold()),
        "unknown_barcodes": unknown,
        "not_scanned": not_scanned,
    }


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register scan session tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_scan_session(session_id: str = "") -> dict[str, Any]:
        """
        Get a scan session: the barcodes the user scanned at one location
        on the scanner page, compared to Grocy's stock there.

        Use it when the user says they finished scanning. Without session_id
        it returns the most recently finished session. Show the user a
        summary before booking anything, then book the confirmed counts with
        set_stock_amount(location_id=..., items=..., scan_session_id=...),
        which deletes the session. Resolve unknown barcodes first
        (lookup_product_openfoodfacts, add_product_barcode); calling this
        tool again then lists them under products.

        Args:
            session_id: A specific session, finished or still open

        Returns:
            session_id, location {id, name}, created_at, closed_at (null
            while the user is still scanning; an old closed_at means stale
            counts, so ask before booking), products (product_id,
            product_name, barcodes, scans, counted, current, change,
            unit_name; amounts in the product's stock unit; counted is null
            with an issue when a barcode's package size is unknown),
            unknown_barcodes ({barcode, scans}), not_scanned (products Grocy
            lists in the location that were not scanned: gone, or skipped?
            Ask the user).
        """
        if session_id:
            session = scan_sessions.get_session(session_id)
            if session is None:
                return {"error": f"No scan session {session_id}"}
        else:
            session = scan_sessions.latest_closed_session()
            if session is None:
                still_open = scan_sessions.open_sessions()
                return {
                    "error": "No finished scan session",
                    "open_sessions": [
                        {"session_id": s["id"], "location_name": s.get("location_name")}
                        for s in still_open
                    ],
                    "suggestion": "Ask the user to press 'Done' on the scanner page"
                    if still_open
                    else "Ask the user to scan a location on the scanner page (/scan)",
                }
        return summarize(client, session)
