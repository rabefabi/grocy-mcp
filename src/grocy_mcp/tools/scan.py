"""
Scan list tools: read the scan list (products the user scanned or typed on
the scanner page), and book it as the inventory of one location.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from .. import scan_sessions
from ..utils.annotations import WRITE
from ..utils.resolve import resolution_error, resolve_object
from ..utils.shape import names_by_id
from .inventory import StockCount, _plan_count, set_stock_amounts
from .openfoodfacts import cached_barcode
from .receipts import _candidates

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient


def _stock(client: GrocyClient) -> dict[int, dict[int, float]]:
    """Stock amount per product and location, in the stock unit."""
    stock: dict[int, dict[int, float]] = {}
    for e in client.get("/api/objects/stock"):
        per = stock.setdefault(int(e["product_id"]), {})
        loc = int(e["location_id"])
        per[loc] = per.get(loc, 0.0) + float(e.get("amount") or 0)
    return stock


def _unknown_name(item: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": item["name"],
        "count": item["count"],
        "candidates": [
            {"product_id": c["id"], "product_name": c["name"]}
            for c in _candidates(products, item["name"])
        ],
    }


def _unknown_barcode(item: dict[str, Any]) -> dict[str, Any]:
    off = cached_barcode(item["barcode"])
    return {
        "barcode": item["barcode"],
        "count": item["count"],
        "label": item["label"],
        "openfoodfacts": None if off is None else {
            k: off.get(k) for k in ("status", "product_name", "brands", "quantity")
            if off.get(k) is not None
        },
    }


def summarize_list(client: GrocyClient, scans: dict[str, Any]) -> dict[str, Any]:
    """The scan list resolved to products, with their stock per location."""
    products = list(client.get("/api/objects/products"))
    location_names = names_by_id(client.get("/api/objects/locations"))
    stock = _stock(client)

    lines: dict[int, dict[str, Any]] = {}
    unknown: list[dict[str, Any]] = []
    unknown_names: list[dict[str, Any]] = []
    for item in scan_sessions.resolve_lines(client, scans):
        if not item["count"]:
            continue  # set to 0 on the page
        pid = item["product_id"]
        if pid is None and item["name"]:
            unknown_names.append(_unknown_name(item, products))
            continue
        if pid is None:
            unknown.append(_unknown_barcode(item))
            continue
        per = stock.get(pid, {})
        line = lines.setdefault(pid, {
            "product_id": pid,
            "product_name": item["product_name"],
            "barcodes": [],
            "count": 0.0,
            "stock": {
                "amount": round(sum(per.values()), 6),
                "unit_name": item["unit_name"],
                "locations": [
                    {"location_id": loc, "location_name": location_names.get(loc), "amount": round(a, 6)}
                    for loc, a in sorted(per.items(), key=lambda la: str(location_names.get(la[0]) or ""))
                    if a
                ],
            },
        })
        line["count"] += item["count"]
        if item["barcode"]:
            line["barcodes"].append(item["barcode"])
    return {
        "created_at": scans.get("created_at"),
        "products": sorted(lines.values(), key=lambda l: (l["product_name"] or "").casefold()),
        "unknown_barcodes": unknown,
        "unknown_names": unknown_names,
    }


def _fold(text: str) -> str:
    return " ".join(str(text).split()).casefold()


def plan_inventory(
    client: GrocyClient,
    loc_id: int,
    scans: dict[str, Any],
    not_scanned: str,
    amounts: list[StockCount],
    skip: list[str],
) -> tuple[dict[str, Any], dict[int, list[str]]]:
    """The scan list as the inventory of one location, and the list keys per product.

    Counted per product: scans x package size (converted to the stock unit),
    the opened part from fractions; amounts replace a product's count.
    """
    products = {int(p["id"]): p for p in client.get("/api/objects/products")}
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))
    location_names = names_by_id(client.get("/api/objects/locations"))
    stock = _stock(client)

    def here(pid: int) -> float:
        return round(stock.get(pid, {}).get(loc_id, 0.0), 6)

    skips = {_fold(s): s for s in skip if s.strip()}
    matched: set[str] = set()
    issues: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    lines: dict[int, dict[str, Any]] = {}
    keys: dict[int, list[str]] = {}
    for item in scan_sessions.resolve_lines(client, scans):
        hit = {_fold(v) for v in (item["barcode"], item["name"], item["product_name"]) if v} & skips.keys()
        if hit:
            matched |= hit
            if item["count"]:
                skipped.append({
                    "barcode": item["barcode"],
                    "name": item["product_name"] or item["name"] or item["label"],
                    "count": item["count"],
                })
            continue
        pid = item["product_id"]
        if pid is not None:
            keys.setdefault(pid, []).append(item["key"])
        if not item["count"]:
            continue  # set to 0 on the page: left out, like a product not scanned
        if pid is None and item["name"]:
            issues.append({"issue": "unknown_name", **_unknown_name(item, list(products.values()))})
            continue
        if pid is None:
            issues.append({"issue": "unknown_barcode", **_unknown_barcode(item)})
            continue
        line = lines.setdefault(pid, {
            "product_id": pid,
            "product_name": item["product_name"],
            "scans": [],
            "counted": 0.0,
            "opened": 0.0,
            "current": here(pid),
            "unit_name": item["unit_name"],
        })
        line["scans"].append(
            {"barcode": item["barcode"], "count": item["count"], "package_size": item["per_package"]}
        )
        if item["stock_amount"] is None:
            line["counted"] = line["opened"] = None
        elif line["counted"] is not None:
            line["counted"] += item["stock_amount"]
            line["opened"] += (item["count"] % 1) * item["per_package"]
    for folded, text in skips.items():
        if folded not in matched:
            issues.append({"issue": "skip", "error": f"'{text}' matches no line on the scan list"})

    entries = client.get(f"/api/stock/locations/{loc_id}/entries")
    corrected: set[int] = set()
    for i, count in enumerate(amounts, 1):
        plan = _plan_count(client, entries, count)
        if "product" not in plan:
            issues.append({"issue": "amounts", "item": i, **plan})
            continue
        product = plan["product"]
        pid = int(product["id"])
        if pid in corrected:
            issues.append({"issue": "amounts", "item": i, "error": "Same product twice in amounts"})
            continue
        corrected.add(pid)
        line = lines.setdefault(pid, {
            "product_id": pid,
            "product_name": product.get("name"),
            "scans": [],
            "current": here(pid),
            "unit_name": unit_names.get(product.get("qu_id_stock")),
        })
        line["counted"], line["opened"], line["corrected"] = plan["target"], plan["opened"], True

    for pid, line in lines.items():
        if line["counted"] is None:
            line["change"] = None
            issues.append({
                "issue": "package_size",
                "product_id": pid,
                "product_name": line["product_name"],
                "barcodes": [s["barcode"] for s in line["scans"] if s["package_size"] is None],
                "error": "Package size unknown: ask the user, then set it with "
                "add_product_barcode(barcode=..., amount=..., unit_name=...) or pass the "
                "product's total in amounts",
            })
        else:
            line["counted"] = round(line["counted"], 6)
            if line["opened"] is not None:
                line["opened"] = round(line["opened"], 6)
            line["change"] = round(line["counted"] - line["current"], 6)
        other = {
            location_names.get(loc) or str(loc): round(a, 6)
            for loc, a in stock.get(pid, {}).items()
            if loc != loc_id and a
        }
        if other:
            line["elsewhere"] = [
                {"location_name": name, "amount": a} for name, a in sorted(other.items())
            ]

    missing = [
        {
            "product_id": pid,
            "product_name": products.get(pid, {}).get("name"),
            "current": here(pid),
            "after": 0.0 if not_scanned == "zero" else here(pid) if not_scanned == "keep" else None,
            "unit_name": unit_names.get(products.get(pid, {}).get("qu_id_stock")),
        }
        for pid in sorted(stock)
        if here(pid) > 0 and pid not in lines
    ]
    if missing and not not_scanned:
        issues.append({
            "issue": "not_scanned",
            "error": "Ask the user whether the not_scanned products are gone "
            "(not_scanned='zero') or were skipped (not_scanned='keep'); "
            "single products go in amounts",
        })
    return {
        "products": sorted(lines.values(), key=lambda l: (l["product_name"] or "").casefold()),
        "not_scanned": sorted(missing, key=lambda m: (m["product_name"] or "").casefold()),
        "issues": issues,
        "skipped": skipped,
    }, keys


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register scan list tools."""

    @mcp.tool(annotations=WRITE)
    def get_scan_list(clear: bool = False, force: bool = False) -> dict[str, Any]:
        """
        Get the scan list: products the user scanned or typed on the scanner
        page (/scan), to talk about them with you ("look at my scans", "put
        these together", "what is this"). Nothing is booked unless the user
        asks for it. When the user says the list is the inventory of a
        location, use book_scan_list_as_inventory instead.

        Reading does not use the list up. Booking removes booked lines on its
        own; never clear the list to finish a booking.

        Args:
            clear: Empty the list after reading it. Refused while it still
                   has products, unless force is set.
            force: With clear: drop the products on it unbooked. Only after
                   the user agreed to that.

        Returns:
            created_at, products (product_id, product_name, barcodes, count:
            packages, i.e. times scanned or a fraction the user entered for
            an opened one, stock {amount: total in the stock unit, unit_name,
            locations [{location_id, location_name, amount}]}),
            unknown_barcodes ({barcode, count, label: the user's name hint,
            openfoodfacts: {status, product_name, brands, quantity} when the
            page looked it up already, else null: then use
            lookup_product_openfoodfacts}), unknown_names ({name, count,
            candidates [{product_id, product_name}]}: typed names that match
            no product; once a product has exactly that name, the line
            resolves to it). With clear: cleared, and not_cleared (why) when
            it was refused. Lines the user set to 0 on the page are left out.
        """
        scans = scan_sessions.stored_list()
        if scans is None:
            result: dict[str, Any] = {
                "created_at": None, "products": [], "unknown_barcodes": [], "unknown_names": [],
            }
        else:
            result = summarize_list(client, scans)
        lines = len(result["products"]) + len(result["unknown_barcodes"]) + len(result["unknown_names"])
        if not lines:
            result["suggestion"] = "The scan list is empty: ask the user to scan on the scanner page (/scan)"
        if clear:
            if lines and not force:
                result["cleared"] = False
                result["not_cleared"] = (
                    f"{lines} products on the list are not booked. Ask the user whether "
                    "to drop them unbooked, then call get_scan_list(clear=True, force=True). "
                    "To book them as an inventory, use book_scan_list_as_inventory: it "
                    "removes the booked lines itself."
                )
            else:
                if scans is not None:
                    scan_sessions.scan_list(restart=True)
                result["cleared"] = True
        return result

    @mcp.tool(annotations=WRITE)
    def book_scan_list_as_inventory(
        location_name: str = "",
        location_id: int | None = None,
        not_scanned: Literal["", "zero", "keep"] = "",
        amounts: list[StockCount] | None = None,
        skip: list[str] | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """
        Book the scan list as the inventory of one location: Grocy's stock
        there is set to what the user scanned. Use it when the user scanned a
        location (fridge, shelf) onto the scan list and says it is the
        inventory of that location. The server computes the amounts; do not
        compute them yourself.

        First call it with confirm=False (preview; books nothing). Show the
        user per product counted vs. current (with package sizes), the
        not_scanned products and every issue, and ask. Then call it again with
        the same arguments plus the user's corrections and confirm=True. It
        books nothing while any issue is left; it books through
        set_stock_amount and removes the booked lines from the scan list.

        Args:
            location_name: The counted location (e.g., "Fridge")
            location_id: Location ID instead of the name
            not_scanned: Products Grocy has in the location that are not on
                the list: "zero" (gone, set to 0) or "keep" (skipped, left as
                they are). Ask the user; required when there are any.
            amounts: Corrections per product, in the product's stock unit
                unless unit is given: replace the scanned count (opened:
                the opened part; empty leaves Grocy's opened marks alone),
                set a not_scanned product, or add one that was not scanned.
            skip: Barcodes, typed names or product names of list lines to
                leave out (they stay on the list), e.g. a misread barcode.
            confirm: False previews, True books.

        Returns:
            status: "preview", "rejected" (nothing booked: see issues),
            "booked" or "partial" (as set_stock_amount). location {id,
            name}; products (product_id, product_name, scans [{barcode,
            count: packages, package_size: per package in the stock unit}],
            counted, opened, current, change, unit_name; corrected when from
            amounts; elsewhere: stock in other locations, so ask whether it
            was moved here and set it to 0 there with set_stock_amount);
            not_scanned (product_id, product_name, current, after, unit_name);
            issues (issue: unknown_barcode, unknown_name, package_size,
            not_scanned, amounts or skip, with details); skipped.
            When booked: items as set_stock_amount, removed_from_list,
            left_on_list.
        """
        resolved = resolve_object(
            client,
            "locations",
            location_name,
            location_id,
            entity_label="location",
            required=True,
            reject_low_confidence=True,
        )
        if not resolved["ok"]:
            return resolution_error(resolved)
        loc_id = int(resolved["id"])
        location = client.get(f"/api/objects/locations/{loc_id}")
        scans = scan_sessions.stored_list()
        if scans is None or not any(l.get("count") for l in scans["lines"].values()):
            return {
                "error": "The scan list is empty: ask the user to scan the location "
                "on the scanner page (/scan), or count by dictation with set_stock_amount"
            }
        plan, keys = plan_inventory(client, loc_id, scans, not_scanned, amounts or [], skip or [])
        where = {"id": loc_id, "name": location.get("name")}
        if not confirm:
            return {"status": "preview", "location": where, **plan}
        if plan["issues"]:
            return {
                "status": "rejected",
                "error": "Nothing booked: resolve the issues first",
                "location": where,
                **plan,
            }
        counts = [(l["product_id"], l["counted"], l["opened"]) for l in plan["products"]]
        if not_scanned == "zero":
            counts += [(m["product_id"], 0.0, None) for m in plan["not_scanned"]]
        items = [
            StockCount(product_name="", product_id=pid, amount=amount, unit="", opened=opened)
            for pid, amount, opened in counts
        ]
        if not items:
            return {"status": "rejected", "error": "Nothing to book", "location": where, **plan}
        result = set_stock_amounts(client, items, location_id=loc_id)
        if result.get("status") in ("booked", "partial"):
            booked = {int(i["product_id"]) for i in result.get("items", [])}
            removed = [k for pid in booked for k in keys.get(pid, [])]
            left = scan_sessions.remove_lines(removed)["lines"]
            result["removed_from_list"] = len(removed)
            result["left_on_list"] = sum(1 for l in left.values() if l.get("count"))
        return result
