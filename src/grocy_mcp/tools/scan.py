"""
Scan session tool: read what was scanned at a location during an inventory.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .. import scan_sessions
from ..utils.annotations import READ_ONLY
from ..utils.shape import names_by_id

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient


def _opened(item: dict[str, Any]) -> float:
    """The opened part of a line, in the stock unit.

    Packages: the fraction of the last one (2.5 packages -> half a package).
    An entered amount: what is left over after whole packages, or all of it
    when the package size is unknown (the user weighed an opened bag).
    """
    size = item["per_package"]
    if item["amount"] is None:
        return (item["count"] % 1) * (size or 0)
    if not size:
        return item["amount"]
    rest = item["amount"] % size
    return 0.0 if rest < 1e-6 or size - rest < 1e-6 else rest


def summarize(client: GrocyClient, session: dict[str, Any]) -> dict[str, Any]:
    """A session with its lines resolved to products and compared to stock."""
    loc_id = int(session["location_id"])
    products = {int(p["id"]): p for p in client.get("/api/objects/products")}
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))

    location_names = names_by_id(client.get("/api/objects/locations"))
    current: dict[int, float] = {}
    elsewhere: dict[int, dict[str, float]] = {}
    for e in client.get("/api/objects/stock"):
        pid, amount = int(e["product_id"]), float(e.get("amount") or 0)
        if int(e["location_id"]) == loc_id:
            current[pid] = current.get(pid, 0.0) + amount
        else:
            name = location_names.get(e["location_id"]) or str(e["location_id"])
            elsewhere.setdefault(pid, {})
            elsewhere[pid][name] = elsewhere[pid].get(name, 0.0) + amount

    lines: dict[int, dict[str, Any]] = {}
    unknown: list[dict[str, Any]] = []
    unknown_names: list[dict[str, Any]] = []
    for item in scan_sessions.resolve_lines(client, session):
        if not (item["amount"] if item["amount"] is not None else item["count"]):
            continue  # set to 0 on the page: left out, like a product not scanned
        pid = item["product_id"]
        if pid is None and item["name"]:
            unknown_names.append({"name": item["name"], "count": item["count"]})
            continue
        if pid is None:
            unknown.append(
                {"barcode": item["barcode"], "count": item["count"], "label": item["label"]}
            )
            continue
        line = lines.setdefault(
            pid,
            {
                "product_id": pid,
                "product_name": item["product_name"],
                "barcodes": [],
                "packages": 0.0,
                "counted": 0.0,
                "opened": 0.0,
                "current": current.get(pid, 0.0),
                "unit_name": item["unit_name"],
            },
        )
        if pid in elsewhere:
            line["elsewhere"] = [
                {"location_name": name, "amount": round(amount, 6)}
                for name, amount in sorted(elsewhere[pid].items())
            ]
        if item["barcode"]:
            line["barcodes"].append(item["barcode"])
        if item["amount"] is None:
            line["packages"] += item["count"]
        else:
            line["entered_amount"] = True
        if item["stock_amount"] is None:
            line["issue"] = (
                f"Unknown package size for {item['barcode'] or 'the product'}: set it "
                "with add_product_barcode(amount=...) or ask the user how much is there"
            )
            line["counted"] = None
            line["opened"] = None
        elif line["counted"] is not None:
            line["counted"] += item["stock_amount"]
            line["opened"] += _opened(item)

    for line in lines.values():
        if line["counted"] is not None:
            line["counted"] = round(line["counted"], 6)
            line["opened"] = round(line["opened"], 6)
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
        "unknown_names": unknown_names,
        "not_scanned": not_scanned,
    }


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register scan session tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_scan_session(session_id: str = "") -> dict[str, Any]:
        """
        Get a scan session: what the user counted at one location on the
        scanner page (scanned barcodes, products picked by name, opened
        packages as fractions or as an entered amount), compared to Grocy's
        stock there.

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
            product_name, barcodes, packages (fractions for opened ones),
            entered_amount (true when the user typed the amount in the stock
            unit), counted, opened (the part of counted in an opened
            package: pass it to set_stock_amount), current, change,
            unit_name; amounts in the
            product's stock unit; counted is null with an issue when a
            package size is unknown; elsewhere lists the product's stock in
            other locations: if the user moved it here, set it to 0 there
            too, or the stock counts twice), unknown_barcodes ({barcode,
            count, label: the user's name hint, may be empty}),
            unknown_names ({name, count}: products without barcode the user
            typed that match no Grocy product: resolve like unknown
            barcodes, with lookup_product_openfoodfacts(query=...); once a
            product has exactly that name, the line resolves to it), not_scanned
            (products Grocy lists in the location that were not scanned:
            gone, or skipped? Ask the user). Lines the user set to 0 on the
            page are left out.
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
