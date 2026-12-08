"""
Scan list tools: read the scan list (products the user scanned or typed on
the scanner page), and book it as the inventory of one location.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from .. import scan_sessions
from ..utils.annotations import WRITE
from ..utils.barcodes import barcode_key, clean_barcode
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


_OFF_MEASURE = re.compile(
    r"(?:(\d+)\s*[x×]\s*)?(\d+(?:[.,]\d+)?)\s*(?:kg|g|gr|mg|l|ml|cl|dl)\b", re.IGNORECASE
)
_OFF_COUNT = re.compile(r"^\s*(\d+)(?:\s*(?:x|stück|stk|st|pcs|pieces?)\b)?\s*\D*$", re.IGNORECASE)


def _num(value: float) -> str:
    return f"{value:g}"


def package_warning(item: dict[str, Any]) -> dict[str, Any] | None:
    """A doubt about a scanned barcode's package size in a count unit, or None.

    Only a count unit (a piece, no measure and no conversion to one) is
    checked, against the Open Food Facts quantity the scanner page or a lookup
    cached in this process (never a new lookup, so the preview stays fast and
    works without Open Food Facts): a weight or volume there whose number the
    size does not repeat ("300g" for 1 piece), or another piece count ("10"
    for 3 pieces; a size of 1 is one package and not compared).
    """
    size = item.get("package")
    if not item["barcode"] or not item["count"] or not size or not size["count_unit"]:
        return None
    amount, unit = size["amount"], size["unit_name"]
    off = cached_barcode(item["barcode"]) or {}
    quantity = str(off.get("quantity") or "").strip() if off.get("status") == "found" else ""
    problem = None
    measure = _OFF_MEASURE.search(quantity) if quantity else None
    if measure:
        # The size was taken from the package (300 for "300 g", 4 for "4 x 75 g"):
        # a unit without a global conversion can still be a measure.
        weight = float(measure.group(2).replace(",", "."))
        if amount in (weight, weight * 1000, weight / 1000) or (
            measure.group(1) and amount == float(measure.group(1))
        ):
            return None
        problem = (
            f"Open Food Facts gives the package as '{quantity}', a weight or volume, "
            f"but one scan counts as {_num(amount)} {unit}"
        )
    elif quantity and amount != 1 and (m := _OFF_COUNT.match(quantity)) and float(m.group(1)) != amount:
        problem = f"Open Food Facts gives the package as '{quantity}', but one scan counts as {_num(amount)} {unit}"
    if problem is None:
        return None
    return {
        "warning": "package_size",
        "product_id": item["product_id"],
        "product_name": item["product_name"],
        "barcode": item["barcode"],
        "package_size": f"{_num(amount)} {unit}",
        "openfoodfacts_quantity": quantity or None,
        "message": f"Check the package size: {problem}. Ask the user how much one "
        "package holds; if it is wrong, fix it with add_product_barcode(barcode=..., "
        "amount=..., unit_name=...) and preview again.",
    }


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
    warnings: list[dict[str, Any]] = []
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
        warning = package_warning(item)
        if warning:
            warnings.append(warning)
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

    warnings = [w for w in warnings if w["product_id"] not in corrected]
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
        "warnings": warnings,
        "skipped": skipped,
    }, keys


class ScanListChange(BaseModel):
    """One change to one scan list line."""

    barcode: str = Field("", description="Identifies a scanned line by its barcode.")
    name: str = Field(
        "", description="Identifies a line by the name the user typed (an unknown_names entry)."
    )
    product_id: int | None = Field(
        None,
        description="With name: the existing product to assign the typed name to. "
        "Alone: identifies the line of this product (with count or remove).",
    )
    product_name: str = Field(
        "",
        description="With name: the existing product to assign the typed name to; "
        "it must match exactly or nearly.",
    )
    count: float | None = Field(
        None, description="Set the line to this many packages (fractions allowed); 0 removes it."
    )
    remove: bool = Field(False, description="Drop the line from the scan list.")


def _line_label(line: dict[str, Any]) -> str:
    return line["product_name"] or line["name"] or line["label"] or line["barcode"] or line["key"]


def plan_changes(
    client: GrocyClient, scans: dict[str, Any], changes: list[ScanListChange]
) -> tuple[list[tuple[str, str, dict[str, Any] | None, float]], list[dict[str, Any]]]:
    """update_scan_list's edits for scan_sessions.edit_lines, and a result per change.

    A result with error means the change is invalid; then nothing is applied.
    """
    lines = scan_sessions.resolve_lines(client, scans)
    ops: list[tuple[str, str, dict[str, Any] | None, float]] = []
    results: list[dict[str, Any]] = []
    touched: set[str] = set()
    for i, change in enumerate(changes, 1):
        res: dict[str, Any] = {"change": i}
        results.append(res)
        code, typed = clean_barcode(change.barcode), " ".join(change.name.split())
        target = change.product_id is not None or bool(change.product_name.strip())
        assign = bool(code or typed) and target
        actions = int(assign) + int(change.count is not None) + int(change.remove)
        if bool(code) + bool(typed) > 1 or not (code or typed or change.product_id is not None):
            res["error"] = "Identify the line by exactly one of barcode, name or product_id"
            continue
        if not (code or typed) and change.product_name.strip():
            res["error"] = "product_name only assigns a typed name (with name); identify a product's line by product_id"
            continue
        if actions != 1:
            res["error"] = "Give exactly one of: a product (product_id or product_name, with name), count, remove"
            continue
        if change.count is not None and change.count < 0:
            res["error"] = "count must not be negative"
            continue

        if code:
            found = [l for l in lines if l["barcode"] and barcode_key(l["barcode"]) == barcode_key(code)]
            what = f"barcode {code}"
        elif typed:
            found = [l for l in lines if l["name"] and _fold(l["name"]) == _fold(typed)]
            what = f"typed name '{typed}'"
        else:
            found = [l for l in lines if l["product_id"] == change.product_id]
            what = f"product {change.product_id}"
        if not found:
            res["error"] = f"No line with {what} on the scan list"
            continue
        if len(found) > 1:
            res["error"] = f"{len(found)} lines with {what}: identify one by barcode or name"
            res["lines"] = [{"barcode": l["barcode"], "name": l["name"], "count": l["count"]} for l in found]
            continue
        [line] = found
        if line["key"] in touched:
            res["error"] = "This line is already changed by another change in this call"
            continue
        touched.add(line["key"])
        res["line"] = _line_label(line)

        if change.remove or change.count == 0:
            ops.append(("remove", line["key"], None, 0.0))
            res["result"] = "removed"
        elif change.count is not None:
            ops.append(("set", line["key"], None, float(change.count)))
            res.update(result="count_set", count=float(change.count))
        elif code:
            res["error"] = (
                "A scanned barcode is assigned by attaching it to the product: "
                f"add_product_barcode(barcode='{code}', product_name=..., amount=<package size>, "
                "unit_name=...). The line then resolves on its own."
            )
        else:
            resolved = resolve_object(
                client, "products", change.product_name, change.product_id,
                entity_label="product", required=True, strict=True,
            )
            if not resolved["ok"]:
                res.update(resolution_error(resolved))
                continue
            pid = int(resolved["id"])
            product = next((p for p in client.get("/api/objects/products") if int(p["id"]) == pid), None)
            if product is None:
                res["error"] = f"No product with ID {pid}"
                continue
            key = f"p:{pid}"
            merged = key in scans["lines"] or key in {k for _, k, _, _ in ops}
            ops.append(("remove", line["key"], None, 0.0))
            ops.append(("add", key, {"product_id": pid}, float(line["count"])))
            res.update(result="assigned", product_id=pid, product_name=product.get("name"), merged=merged)
    return ops, results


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
            resolves to it; update_scan_list assigns it to another product). With clear: cleared, and not_cleared (why) when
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
    def update_scan_list(changes: list[ScanListChange]) -> dict[str, Any]:
        """
        Change lines of the scan list (the scanner page shows the change).
        Use it when the user tells you what a line is or wants it changed:
        - assign a typed name to an existing product ("Breze" is the
          Brezel, "Nusskruste" counts as Brot): {name: "Breze",
          product_name: "Brezel"}. The line becomes a line of that product;
          if the product already has a line picked by name, the counts add up
          and the two lines merge. Scanned barcode lines of the product stay
          separate (their package size comes from the barcode); the
          inventory adds them up per product anyway.
        - fix a count: {barcode: ..., count: 2}, {name: ..., count: 0.5} or
          {product_id: ..., count: 3}; count 0 removes the line.
        - drop a line the user wants gone: {barcode | name | product_id, remove: true}.
        Prefer this to skip and amounts workarounds in
        book_scan_list_as_inventory, and preview the inventory again
        afterwards. An unknown barcode is not assigned here: attach it with
        add_product_barcode (with its package size) and its line resolves
        on its own. A typed name that should become a new product: create
        the product with exactly that name instead.

        Each change identifies one line by exactly one of barcode, name
        (as typed) or product_id, and does exactly one thing: assign (name
        plus product_id or product_name), count, or remove. All changes are
        checked first; if any is invalid, nothing is changed.

        Args:
            changes: The changes, applied in order.

        Returns:
            status "updated" or "rejected" (nothing changed); changes: per
            change {change: its number, line, result: assigned (product_id,
            product_name, merged) | count_set (count) | removed} or {change,
            error, matches/lines}; and the scan list as get_scan_list returns
            it (products, unknown_barcodes, unknown_names).
        """
        scans = scan_sessions.stored_list()
        if scans is None or not scans["lines"]:
            return {"status": "rejected", "error": "The scan list is empty"}
        if not changes:
            return {"status": "rejected", "error": "No changes given"}
        ops, results = plan_changes(client, scans, changes)
        if any("error" in r for r in results):
            return {"status": "rejected", "changes": results, **summarize_list(client, scans)}
        scans = scan_sessions.edit_lines(ops)
        return {"status": "updated", "changes": results, **summarize_list(client, scans)}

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
        not_scanned products, every issue and every warning, and ask. A
        warning does not block the booking, but ask about each one before
        confirming: a wrong package size books wrong amounts (a pack of 4
        fillets, 300 g, counted as 1 piece). Then call it again with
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
                To assign a typed name to a product or drop a line, use
                update_scan_list instead.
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
