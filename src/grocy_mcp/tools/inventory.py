"""
Inventory management tools for Grocy MCP server.

Tools for viewing stock, purchasing products, consuming products, and
transferring items between storage locations.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from .. import scan_sessions
from ..utils.annotations import READ_ONLY, WRITE
from ..utils.resolve import (
    int_or_none,
    resolution_error,
    resolve_by_name,
    resolve_object,
)
from ..utils.shape import names_by_id
from ..utils.stores import resolve_or_create_store
from ..utils.units import to_stock_unit

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")


def _status_filter(
    client: GrocyClient, entries: list[dict[str, Any]], status: str
) -> list[dict[str, Any]]:
    """Keep the stock entries with that expiry status, as Grocy counts them.

    expired: best-before date before today. expiring: from today to today
    plus the user's due-soon days (Grocy's stock_due_soon_days setting).
    """
    today = date.today()
    if status == "expired":
        start, end = date.min, today - timedelta(days=1)
    else:
        days = int(client.get("/api/user/settings").get("stock_due_soon_days") or 0)
        start, end = today, today + timedelta(days=days)
    return [
        e
        for e in entries
        if e.get("best_before_date")
        and start.isoformat() <= e["best_before_date"][:10] <= end.isoformat()
    ]


def _stock_rows(
    client: GrocyClient,
    entries: list[dict[str, Any]],
    *,
    product_id: int | None = None,
    product_group_id: int | None = None,
) -> list[dict[str, Any]]:
    """Sum stock entries into one flat row per product and location.

    amount_opened sums the opened entries; best_before_date is the earliest
    one. qu_id is the product's stock unit. product_id and product_group_id
    keep only the entries of that product or product group.
    """
    if product_id is not None:
        entries = [e for e in entries if int(e["product_id"]) == product_id]
    if not entries:
        return []
    products = {p["id"]: p for p in client.get("/api/objects/products")}
    if product_group_id is not None:
        entries = [
            e
            for e in entries
            if products.get(e["product_id"], {}).get("product_group_id")
            == product_group_id
        ]
        if not entries:
            return []
    location_names = names_by_id(client.get("/api/objects/locations"))
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))

    rows: dict[tuple[Any, Any], dict[str, Any]] = {}
    for entry in entries:
        key = (entry.get("product_id"), entry.get("location_id"))
        row = rows.get(key)
        if row is None:
            product = products.get(entry.get("product_id"), {})
            qu_id = product.get("qu_id_stock")
            row = rows[key] = {
                "product_id": entry.get("product_id"),
                "product_name": product.get("name"),
                "location_id": entry.get("location_id"),
                "location_name": location_names.get(entry.get("location_id")),
                "amount": 0.0,
                "amount_opened": 0.0,
                "best_before_date": None,
                "qu_id": qu_id,
                "unit_name": unit_names.get(qu_id),
            }
        amount = float(entry.get("amount") or 0)
        row["amount"] += amount
        if int(entry.get("open") or 0):  # some Grocy versions send "0"/"1"
            row["amount_opened"] += amount
        best_before = entry.get("best_before_date")
        if best_before and (
            row["best_before_date"] is None or best_before < row["best_before_date"]
        ):
            row["best_before_date"] = best_before
    return list(rows.values())


class StockCount(BaseModel):
    """One product as counted in a location."""

    product_name: str = Field(
        "", description="Product name; it must match exactly or nearly."
    )
    product_id: int | None = Field(
        None, description="Product ID instead of (or together with) product_name."
    )
    amount: float = Field(
        description="Counted amount in this location; 0 when none is left. "
        "In the product's stock unit unless unit is given."
    )
    unit: str = Field(
        "",
        description="Quantity unit of amount, e.g. 'can' for 3 cans of a product "
        "stocked in g. Empty means the product's stock unit.",
    )
    opened: float | None = Field(
        None,
        description="How much of amount is opened (same unit), e.g. the half "
        "of an opened bag. Grocy's opened marks in this location are set to "
        "match. Empty leaves them as they are.",
    )


_EPS = 1e-6


def _set_opened(
    client: GrocyClient, product: dict[str, Any], loc_id: int, opened: float
) -> str | None:
    """Mark exactly ``opened`` (stock unit) of the product's stock in the location as opened.

    Opens only the missing amount (opening can shorten the best-before date)
    and un-marks whole opened entries when there are too many. Returns a note
    when it leaves the marks alone.
    """
    pid = int(product["id"])
    consume_loc = product.get("default_consume_location_id")
    def entries() -> list[dict[str, Any]]:
        return [
            e for e in client.get(f"/api/stock/products/{pid}/entries")
            if int(e["location_id"]) == loc_id
        ]
    is_open = lambda e: bool(int(e.get("open") or 0))  # noqa: E731
    now = sum(float(e["amount"]) for e in entries() if is_open(e))
    if abs(now - opened) < _EPS:
        return None
    if now > opened:
        for e in sorted((e for e in entries() if is_open(e)), key=lambda e: float(e["amount"])):
            if now - opened < _EPS:
                break
            body = {
                "amount": float(e["amount"]),
                "best_before_date": e.get("best_before_date"),
                "location_id": loc_id,
                "open": False,
                "price": e.get("price"),
                "purchased_date": e.get("purchased_date"),
                "note": e.get("note"),
            }
            client.put(f"/api/stock/entry/{int(e['id'])}", body)
            now -= float(e["amount"])
    missing = round(opened - now, 6)
    if missing < _EPS:
        return None
    if int(product.get("disable_open") or 0):
        return "opened not marked: opening is disabled for this product in Grocy"
    if int(product.get("move_on_open") or 0) and consume_loc and int(consume_loc) != loc_id:
        return (
            "opened not marked: the product moves to its consume location when "
            "opened, so Grocy would take it out of this location"
        )
    for e in (e for e in entries() if not is_open(e)):
        if missing < _EPS:
            break
        take = min(missing, float(e["amount"]))
        client.post(
            f"/api/stock/products/{pid}/open",
            {"amount": take, "stock_entry_id": e["stock_id"]},
        )
        missing = round(missing - take, 6)
    return None


def _plan_count(
    client: GrocyClient, entries: list[dict[str, Any]], item: StockCount
) -> dict[str, Any]:
    """Resolve one counted item to {product, target, current} or {error, ...}."""
    if item.amount < 0:
        return {"error": "amount must not be negative"}
    if item.opened is not None and not 0 <= item.opened <= item.amount:
        return {"error": "opened must be between 0 and amount"}
    resolved = resolve_object(
        client,
        "products",
        item.product_name,
        item.product_id,
        entity_label="product",
        required=True,
        strict=True,
    )
    if not resolved["ok"]:
        return resolution_error(resolved)
    product = client.get(f"/api/objects/products/{int(resolved['id'])}")
    target = item.amount
    if item.unit.strip():
        unit = resolve_object(
            client,
            "quantity_units",
            item.unit,
            None,
            entity_label="quantity unit",
            reject_low_confidence=True,
        )
        if not unit["ok"]:
            return resolution_error(unit)
        converted = to_stock_unit(client, product, item.amount, int(unit["id"]))
        if not converted["ok"]:
            return {k: v for k, v in converted.items() if k != "ok"}
        target = converted["stock_amount"]
    current = sum(
        float(e.get("amount") or 0)
        for e in entries
        if int(e["product_id"]) == int(product["id"])
    )
    opened = None
    if item.opened is not None:
        opened = item.opened if item.amount == 0 else item.opened * target / item.amount
    return {"product": product, "target": target, "current": current, "opened": opened}


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register inventory management tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_stock(
        location_name: str = "",
        location_id: int | None = None,
        product_name: str = "",
        product_id: int | None = None,
        product_group_name: str = "",
        product_group_id: int | None = None,
        status: Literal["expiring", "expired"] | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """
        Get current stock in the pantry.

        Optionally filter by location, product and product group, each by name
        or ID, and by expiry status. The filters combine. Rows are sorted by
        product name; limit and offset page through them.

        Args:
            location_name: Storage location name (e.g., "Fridge", "Freezer")
            location_id: Storage location ID; if given with location_name, both
                         must name the same location
            product_name: Product name
            product_id: Product ID; if given with product_name, both must name
                        the same product
            product_group_name: Product group name (e.g., "Dairy")
            product_group_id: Product group ID; if given with
                              product_group_name, both must name the same group
            status: "expiring" for stock due within Grocy's due-soon days
                    (today included), "expired" for stock past its
                    best-before or expiration date. Counts only the stock
                    entries with that status. Use this for "what should we
                    use up?"
            limit: Maximum number of rows to return; all rows if omitted
            offset: Number of rows to skip before the first returned row

        Returns:
            {total, items}: total counts the rows after filtering and before
            paging. items holds one row per product and location with
            product_id, product_name, location_id, location_name, amount,
            amount_opened, best_before_date (the earliest of the stock
            entries), qu_id and unit_name (the product's stock unit). With a
            location filter that is one row per product.
        """
        if offset < 0 or (limit is not None and limit < 0):
            return {"error": "limit and offset must not be negative"}
        resolved_location = resolve_object(
            client, "locations", location_name, location_id, entity_label="location"
        )
        if not resolved_location["ok"]:
            return resolution_error(resolved_location)
        resolved_product = resolve_object(
            client, "products", product_name, product_id, entity_label="product"
        )
        if not resolved_product["ok"]:
            return resolution_error(resolved_product)
        resolved_group = resolve_object(
            client,
            "product_groups",
            product_group_name,
            product_group_id,
            entity_label="product group",
        )
        if not resolved_group["ok"]:
            return resolution_error(resolved_group)

        if resolved_location["id"] is not None:
            raw = client.get(
                f"/api/stock/locations/{int(resolved_location['id'])}/entries"
            )
        else:
            raw = client.get("/api/objects/stock")
        if status is not None:
            raw = _status_filter(client, raw, status)
        rows = _stock_rows(
            client,
            raw,
            product_id=int_or_none(resolved_product["id"]),
            product_group_id=int_or_none(resolved_group["id"]),
        )
        rows.sort(
            key=lambda r: (
                (r["product_name"] or "").casefold(),
                (r["location_name"] or "").casefold(),
            )
        )
        end = None if limit is None else offset + limit
        return {"total": len(rows), "items": rows[offset:end]}

    @mcp.tool(annotations=WRITE)
    def purchase_product(
        product_name: str = "",
        product_id: int | None = None,
        amount: float = 1.0,
        best_before_date: str = "",
        price: float | None = None,
        location_id: int | None = None,
        location_name: str = "",
        note: str = "",
        store_name: str = "",
    ) -> dict[str, Any]:
        """
        Log a product purchase (add stock).

        You can identify the product by name or ID. If neither location_id
        nor location_name is provided, the product's default location is used.
        Amount and price refer to the product's stock unit.

        Args:
            product_name: Product name; it must match exactly or nearly,
                          otherwise the result lists the candidate matches
            product_id: Product ID; if given with product_name, both must name
                        the same product
            amount: Quantity purchased
            best_before_date: Expected expiry date (YYYY-MM-DD)
                            If not provided, product's default is used
            price: Optional purchase price per stock unit
            location_id: Storage location ID; if given with location_name, both
                         must name the same location
            location_name: Storage location name (e.g., "Fridge")
            note: Note on the new stock entry, e.g. the brand or variety
            store_name: Store the product was bought in (a Grocy shopping
                        location). Matched exactly, ignoring case; a store
                        that does not exist yet is created.

        Returns:
            status and result (Grocy's booking log). With store_name also
            store ({id, name}) and store_created (true if this call created
            the store).
        """
        resolved_product = resolve_object(
            client,
            "products",
            product_name,
            product_id,
            entity_label="product",
            required=True,
            strict=True,
        )
        if not resolved_product["ok"]:
            return resolution_error(resolved_product)
        product_id = int(resolved_product["id"])

        resolved_location = resolve_object(
            client,
            "locations",
            location_name,
            location_id,
            entity_label="location",
            reject_low_confidence=True,
        )
        if not resolved_location["ok"]:
            return resolution_error(resolved_location)
        location_id = resolved_location["id"]

        # Build request body
        body: dict[str, Any] = {"amount": amount}
        if best_before_date:
            body["best_before_date"] = best_before_date
        if price is not None:
            body["price"] = price
        if location_id is not None:
            body["location_id"] = location_id
        if note:
            body["note"] = note

        try:
            store = resolve_or_create_store(client, store_name) if store_name.strip() else None
            if store is not None:
                body["shopping_location_id"] = store["id"]
            result = client.post(f"/api/stock/products/{product_id}/add", body)
            response: dict[str, Any] = {"status": "success", "result": result}
            if store is not None:
                response["store"] = {"id": store["id"], "name": store["name"]}
                response["store_created"] = store["created"]
            return response
        except Exception as e:
            log.error("Failed to purchase product %s: %s", product_id, e)
            return {"status": "error", "error": str(e)}

    @mcp.tool(annotations=WRITE)
    def consume_product(
        product_name: str = "",
        product_id: int | None = None,
        amount: float = 1.0,
        spoiled: bool = False,
    ) -> dict[str, Any]:
        """
        Log product consumption or waste.

        Removes stock from the pantry. If spoiled=True, records as waste rather
        than regular consumption.

        Args:
            product_name: Product name; it must match exactly or nearly,
                          otherwise the result lists the candidate matches
            product_id: Product ID; if given with product_name, both must name
                        the same product
            amount: Quantity consumed
            spoiled: If True, records as waste/spoilage

        Returns:
            status "success" with product_id, product_name, amount (consumed,
            in the stock unit), unit_name, spoiled, remaining (the product's
            stock afterwards, all locations) and transaction_id (to undo the
            booking in Grocy).
        """
        resolved_product = resolve_object(
            client,
            "products",
            product_name,
            product_id,
            entity_label="product",
            required=True,
            strict=True,
        )
        if not resolved_product["ok"]:
            return resolution_error(resolved_product)
        product_id = int(resolved_product["id"])

        body = {"amount": amount, "spoiled": spoiled}

        try:
            log_rows = client.post(f"/api/stock/products/{product_id}/consume", body)
        except Exception as e:
            log.error("Failed to consume product %s: %s", product_id, e)
            return {"status": "error", "error": str(e)}
        details = client.get(f"/api/stock/products/{product_id}")
        rows = log_rows if isinstance(log_rows, list) else []
        return {
            "status": "success",
            "product_id": product_id,
            "product_name": details["product"]["name"],
            "amount": round(-sum(float(r.get("amount") or 0) for r in rows), 6) or amount,
            "unit_name": (details.get("quantity_unit_stock") or {}).get("name"),
            "spoiled": spoiled,
            "remaining": float(details.get("stock_amount") or 0),
            "transaction_id": next(
                (r.get("transaction_id") for r in rows if r.get("transaction_id")), None
            ),
        }

    @mcp.tool(annotations=WRITE)
    def open_product(
        product_name: str = "",
        product_id: int | None = None,
        amount: float = 1.0,
    ) -> dict[str, Any]:
        """
        Mark a product as opened.

        Opening a product triggers the "best_before_days_after_open" countdown
        if configured on the product.

        Args:
            product_name: Product name; it must match exactly or nearly,
                          otherwise the result lists the candidate matches
            product_id: Product ID; if given with product_name, both must name
                        the same product
            amount: Quantity opened (default 1)

        Returns:
            Confirmation with product name and new opened/unopened amounts
        """
        resolved_product = resolve_object(
            client,
            "products",
            product_name,
            product_id,
            entity_label="product",
            required=True,
            strict=True,
        )
        if not resolved_product["ok"]:
            return resolution_error(resolved_product)
        product_id = int(resolved_product["id"])

        body = {"amount": amount}

        try:
            result = client.post(f"/api/stock/products/{product_id}/open", body)
            return {"status": "success", "result": result}
        except Exception as e:
            log.error("Failed to open product %s: %s", product_id, e)
            return {"status": "error", "error": str(e)}

    @mcp.tool(annotations=WRITE)
    def transfer_product(
        product_name: str = "",
        product_id: int | None = None,
        amount: float = 1.0,
        from_location: str | int = "",
        to_location: str | int = "",
    ) -> dict[str, Any]:
        """
        Transfer stock between storage locations.

        Useful for moving items from freezer to fridge for thawing, or organizing stock.

        Args:
            product_name: Product name; it must match exactly or nearly,
                          otherwise the result lists the candidate matches
            product_id: Product ID; if given with product_name, both must name
                        the same product
            amount: Quantity to transfer
            from_location: Source location name or ID
            to_location: Target location name or ID

        Returns:
            Confirmation with product, amount, and locations
        """
        resolved_product = resolve_object(
            client,
            "products",
            product_name,
            product_id,
            entity_label="product",
            required=True,
            strict=True,
        )
        if not resolved_product["ok"]:
            return resolution_error(resolved_product)
        product_id = int(resolved_product["id"])

        # Resolve location IDs
        locations = client.get("/api/objects/locations")
        from_loc_id = None
        to_loc_id = None

        for loc in locations:
            loc_name = loc.get("name", "").lower()
            if isinstance(from_location, str):
                if loc_name == from_location.lower():
                    from_loc_id = loc["id"]
            elif isinstance(from_location, int):
                from_loc_id = from_location

            if isinstance(to_location, str):
                if loc_name == to_location.lower():
                    to_loc_id = loc["id"]
            elif isinstance(to_location, int):
                to_loc_id = to_location

        if not from_loc_id and isinstance(from_location, str) and from_location:
            resolved_from = resolve_by_name(
                locations,
                from_location,
                entity_label="location",
                reject_low_confidence=True,
            )
            if resolved_from["ok"]:
                from_loc_id = int(resolved_from["id"])
        if not to_loc_id and isinstance(to_location, str) and to_location:
            resolved_to = resolve_by_name(
                locations,
                to_location,
                entity_label="location",
                reject_low_confidence=True,
            )
            if resolved_to["ok"]:
                to_loc_id = int(resolved_to["id"])

        if not from_loc_id:
            return {"error": f"From location '{from_location}' not found"}
        if not to_loc_id:
            return {"error": f"To location '{to_location}' not found"}

        body = {
            "amount": amount,
            "location_id_from": from_loc_id,
            "location_id_to": to_loc_id,
        }

        try:
            result = client.post(f"/api/stock/products/{product_id}/transfer", body)
            return {"status": "success", "result": result}
        except Exception as e:
            log.error("Failed to transfer product %s: %s", product_id, e)
            return {"status": "error", "error": str(e)}

    @mcp.tool(annotations=WRITE)
    def set_stock_amount(
        items: list[StockCount],
        location_name: str = "",
        location_id: int | None = None,
        scan_session_id: str = "",
    ) -> dict[str, Any]:
        """
        Set the stock of products in one location to the counted amounts.

        Use this for an inventory: the user counts what is in a location and
        Grocy's stock there is corrected to match. Only that location
        changes; stock of the same product elsewhere stays. Books nothing
        unless every item resolves to a product (and its unit converts);
        then returns status "rejected" with the issue per item.

        A higher count is booked as an inventory correction into the
        location, with the product's default best-before date. A lower count
        is booked as consumption from that location (Grocy books no
        inventory correction for a single location). Both show up in
        Grocy's stock journal and can be undone there.

        Args:
            items: The counted products. amount 0 removes the product's
                   stock from the location; opened sets how much of it is
                   marked as opened in Grocy.
            location_name: Storage location name (e.g., "Fridge")
            location_id: Storage location ID; if given with location_name,
                         both must name the same location
            scan_session_id: The scan session these counts come from
                             (get_scan_session). It is deleted once every
                             item is booked, so its counts cannot be booked
                             again over later consumption.

        Returns:
            status: "booked", "rejected" (nothing booked; items with an
            error) or "partial" (Grocy failed mid-way: error names the
            failure, not_booked the item numbers left).
            location {id, name}; items (item, product_id, product_name,
            before, after, change, unit_name, opened; amounts in the
            product's stock unit; note when the opened mark was left alone).
            scan_session_deleted when scan_session_id was given.
        """
        resolved_location = resolve_object(
            client,
            "locations",
            location_name,
            location_id,
            entity_label="location",
            required=True,
            reject_low_confidence=True,
        )
        if not resolved_location["ok"]:
            return resolution_error(resolved_location)
        loc_id = int(resolved_location["id"])
        location = client.get(f"/api/objects/locations/{loc_id}")
        if not items:
            return {"error": "items must not be empty"}
        if scan_session_id:
            session = scan_sessions.get_session(scan_session_id)
            if session is None:
                return {"error": f"No scan session {scan_session_id}; it may be booked already"}
            if int(session["location_id"]) != loc_id:
                return {
                    "error": f"Scan session {scan_session_id} belongs to location "
                    f"'{session.get('location_name')}', not '{location.get('name')}'"
                }

        entries = client.get(f"/api/stock/locations/{loc_id}/entries")
        plans = [_plan_count(client, entries, item) for item in items]
        issues = [
            {"item": i, **p} for i, p in enumerate(plans, 1) if "product" not in p
        ]
        seen: dict[int, int] = {}
        for i, p in enumerate(plans, 1):
            if "product" in p:
                pid = int(p["product"]["id"])
                if pid in seen:
                    issues.append(
                        {"item": i, "error": f"Same product as item {seen[pid]}; "
                         "count each product once (sum the amounts)"}
                    )
                seen[pid] = i
        if issues:
            return {
                "status": "rejected",
                "error": "Nothing booked: fix the items with an error first",
                "items": issues,
            }

        unit_names = names_by_id(client.get("/api/objects/quantity_units"))
        booked: list[dict[str, Any]] = []
        for i, p in enumerate(plans, 1):
            product = p["product"]
            pid = int(product["id"])
            change = round(p["target"] - p["current"], 6)
            try:
                if change > 0:
                    client.post(
                        f"/api/stock/products/{pid}/add",
                        {
                            "amount": change,
                            "location_id": loc_id,
                            "transaction_type": "inventory-correction",
                        },
                    )
                elif change < 0:
                    client.post(
                        f"/api/stock/products/{pid}/consume",
                        {"amount": -change, "location_id": loc_id},
                    )
            except Exception as e:
                log.error("Failed to set stock of product %s: %s", pid, e)
                return {
                    "status": "partial",
                    "error": f"Item {i} ({product.get('name')}): {e}",
                    "location": {"id": loc_id, "name": location.get("name")},
                    "items": booked,
                    "not_booked": list(range(i, len(plans) + 1)),
                }
            # The amount is booked; a failing opened mark only gets a note.
            note = None
            if p["opened"] is not None:
                try:
                    note = _set_opened(client, product, loc_id, p["opened"])
                except Exception as e:
                    log.error("Failed to mark product %s as opened: %s", pid, e)
                    note = f"opened not marked: {e}"
            booked.append(
                {
                    "item": i,
                    "product_id": pid,
                    "product_name": product.get("name"),
                    "before": p["current"],
                    "after": p["target"],
                    "change": change,
                    "unit_name": unit_names.get(product.get("qu_id_stock")),
                    **({"opened": p["opened"]} if p["opened"] is not None and not note else {}),
                    **({"note": note} if note else {}),
                }
            )
        response: dict[str, Any] = {
            "status": "booked",
            "location": {"id": loc_id, "name": location.get("name")},
            "items": booked,
        }
        if scan_session_id:
            response["scan_session_deleted"] = scan_sessions.delete_session(scan_session_id)
        return response
