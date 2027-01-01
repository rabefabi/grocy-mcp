"""
Lookup tools for Grocy MCP server.

Provides foundational tools for searching and listing Grocy entities:
products, and the master data (locations, quantity units, product groups).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..utils.annotations import READ_ONLY, WRITE
from ..utils.barcodes import find_barcode, shape_barcode
from ..utils.shape import names_by_id, shape_response

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

_PRODUCT_KEEP = {
    "id",
    "name",
    "description",
    "product_group_id",
    "active",
    "location_id",
    "qu_id_stock",
    "qu_id_purchase",
    "qu_id_consume",
    "min_stock_amount",
    "treat_opened_as_out_of_stock",
    "default_best_before_days",
    "calories",
    "parent_product_id",
}

# Fields only details show, to keep the listing small.
_PRODUCT_DETAILS_KEEP = _PRODUCT_KEEP | {
    "move_on_open",
    "default_consume_location_id",
    "default_best_before_days_after_open",
    "quick_consume_amount",
    "quick_open_amount",
    "shopping_location_id",
}

_CONVERSION_KEEP = {"id", "product_id", "from_qu_id", "to_qu_id", "factor"}

_MASTER_DATA_KEEP = {
    "locations": {"id", "name", "description", "is_freezer"},
    "quantity_units": {"id", "name", "name_plural", "description"},
    "product_groups": {"id", "name", "description"},
}


def _add_names(
    client: GrocyClient, shaped: list[dict[str, Any]], all_products: list[dict[str, Any]]
) -> dict[Any, str | None]:
    """Add location, product group, parent and unit names next to their IDs.

    Works for products shaped with or without the detail fields.

    Returns the unit names by ID for further shaping.
    """
    product_names = names_by_id(all_products)
    location_names = names_by_id(client.get("/api/objects/locations"))
    group_names = names_by_id(client.get("/api/objects/product_groups"))
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))
    store_names: dict[Any, Any] = {}
    if any("shopping_location_id" in product for product in shaped):
        store_names = names_by_id(client.get("/api/objects/shopping_locations"))
    for product in shaped:
        product["treat_opened_as_out_of_stock"] = bool(
            int(product["treat_opened_as_out_of_stock"])
        )
        product["location_name"] = location_names.get(product.get("location_id"))
        if "move_on_open" in product:
            product["move_on_open"] = bool(int(product["move_on_open"]))
            product["default_consume_location_name"] = location_names.get(
                product["default_consume_location_id"]
            )
        if "shopping_location_id" in product:
            product["store_id"] = product.pop("shopping_location_id")
            product["store_name"] = store_names.get(product["store_id"])
        product["product_group_name"] = group_names.get(
            product.get("product_group_id")
        )
        product["parent_product_name"] = product_names.get(
            product.get("parent_product_id")
        )
        for role in ("stock", "purchase", "consume"):
            product[f"qu_{role}_name"] = unit_names.get(
                product.get(f"qu_id_{role}")
            )
    return unit_names


def shape_product(client: GrocyClient, product_id: int) -> dict[str, Any]:
    """One product shaped like get_products(details=True), without the lists."""
    all_products = client.get("/api/objects/products")
    shaped = shape_response(
        [p for p in all_products if int(p["id"]) == product_id], _PRODUCT_DETAILS_KEEP
    )
    _add_names(client, shaped, all_products)
    return shaped[0]


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register lookup tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_products(
        query: str = "",
        details: bool = False,
        barcode: str = "",
        limit: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        """
        Search for products by name, or find the product owning a barcode.

        Products are sorted by name; limit and offset page through them.
        To browse the whole catalog, page with a limit (e.g. 50).

        Args:
            query: Search term to filter products by name (case-insensitive).
                   Leave empty to list all products.
            details: Also return each product's unit conversions, barcodes
                     and its settings for opening and quick amounts. Narrow
                     the query first; details for every product make a large
                     response.
            barcode: Exact barcode (an EAN or any other barcode text, matched
                     trimmed, with whitespace collapsed and ignoring case).
                     Returns the one product that carries it, with its
                     barcodes, or no product.
            limit: Maximum number of products to return; all if omitted
            offset: Number of products to skip before the first returned one

        Returns:
            {total, items}: total counts the matching products before
            paging. items holds products with id, name, description, active,
            location_id, location_name, product_group_id, product_group_name,
            qu_id_stock, qu_stock_name, qu_id_purchase, qu_purchase_name,
            qu_id_consume, qu_consume_name, parent_product_id,
            parent_product_name, min_stock_amount,
            treat_opened_as_out_of_stock (true: opened stock does not count
            towards min_stock_amount), default_best_before_days, and
            calories. A null ID gives a null name. With details, each
            product also carries unit_conversions (its own ones): id,
            product_id, from_qu_id, from_qu_name, to_qu_id, to_qu_name and
            factor (1 from unit = factor to units), barcodes: id, barcode,
            amount (package size in qu_id), qu_id, qu_name and note, and
            move_on_open, default_consume_location_id,
            default_consume_location_name,
            default_best_before_days_after_open, quick_consume_amount and
            quick_open_amount (the buttons in Grocy's stock overview, in the
            stock unit), and store_id and store_name (the default store); global_unit_conversions next to items lists the
            conversions that apply to all products (product_id null). A
            barcode lookup always includes barcodes.
        """
        # Grocy API does not support query param on /api/objects/products
        # Fetch all and filter client-side
        if offset < 0 or (limit is not None and limit < 0):
            return {"error": "limit and offset must not be negative"}
        all_products = client.get("/api/objects/products")
        products = all_products
        if barcode:
            hit = find_barcode(client, barcode)
            if hit is None:
                return {"total": 0, "items": []}
            products = [p for p in products if p["id"] == hit["product_id"]]
        if query:
            query_lower = query.lower()
            products = [
                p for p in products if query_lower in (p.get("name") or "").lower()
            ]
        products = sorted(products, key=lambda p: (p.get("name") or "").casefold())
        total = len(products)
        end = None if limit is None else offset + limit
        shaped = shape_response(
            products[offset:end], _PRODUCT_DETAILS_KEEP if details else _PRODUCT_KEEP
        )
        if not shaped:
            return {"total": total, "items": shaped}

        result: dict[str, Any] = {"total": total, "items": shaped}
        unit_names = _add_names(client, shaped, all_products)
        if details:
            conversions = shape_response(
                client.get("/api/objects/quantity_unit_conversions"),
                _CONVERSION_KEEP,
            )
            for conversion in conversions:
                for end in ("from", "to"):
                    conversion[f"{end}_qu_name"] = unit_names.get(
                        conversion.get(f"{end}_qu_id")
                    )
            for product in shaped:
                product["unit_conversions"] = [
                    c for c in conversions if c.get("product_id") == product["id"]
                ]
            result["global_unit_conversions"] = [
                c for c in conversions if c.get("product_id") is None
            ]
        if details or barcode:
            barcodes = client.get("/api/objects/product_barcodes")
            store_names = names_by_id(client.get("/api/objects/shopping_locations"))
            for product in shaped:
                product["barcodes"] = [
                    shape_barcode(b, unit_names, store_names)
                    for b in barcodes
                    if b.get("product_id") == product["id"]
                ]
        return result

    @mcp.tool(annotations=READ_ONLY)
    def get_master_data() -> dict[str, list[dict[str, Any]]]:
        """
        List the storage locations, quantity units and product groups.

        Use it to discover the exact names and IDs other tools accept.

        Returns:
            {locations, quantity_units, product_groups}. Locations carry id,
            name, description and is_freezer; quantity units id, name,
            name_plural and description; product groups id, name and
            description.
        """
        return {
            kind: shape_response(client.get(f"/api/objects/{kind}"), keep)
            for kind, keep in _MASTER_DATA_KEEP.items()
        }

    def _create_named(kind: str, name: str, fields: dict[str, Any]) -> dict[str, Any]:
        clean = " ".join(name.split())
        if not clean:
            return {"status": "error", "error": "name must not be empty"}
        existing = next(
            (
                row
                for row in client.get(f"/api/objects/{kind}")
                if " ".join((row.get("name") or "").split()).casefold() == clean.casefold()
            ),
            None,
        )
        if existing is not None:
            return {"status": "exists", "id": int(existing["id"]), "name": existing["name"]}
        created = client.post(f"/api/objects/{kind}", {"name": clean, **fields})
        return {"status": "success", "id": int(created["created_object_id"]), "name": clean}

    @mcp.tool(annotations=WRITE.model_copy(update={"idempotentHint": True}))
    def create_location(
        name: str, description: str = "", is_freezer: bool = False
    ) -> dict[str, Any]:
        """
        Create a storage location, unless one with this name exists.

        Use it when no existing location fits a product, after the user
        agreed on the new location.

        Args:
            name: Location name; compared trimmed and ignoring case
            description: Optional description
            is_freezer: True for a freezer (Grocy then uses the freezing
                best-before days for stock moved there)

        Returns:
            status "success" with id and name of the new location, status
            "exists" with the existing one's id and name, or status "error".
        """
        return _create_named(
            "locations",
            name,
            {"description": description, "is_freezer": 1 if is_freezer else 0},
        )

    @mcp.tool(annotations=WRITE.model_copy(update={"idempotentHint": True}))
    def create_product_group(name: str, description: str = "") -> dict[str, Any]:
        """
        Create a product group, unless one with this name exists.

        Args:
            name: Group name; compared trimmed and ignoring case
            description: Optional description

        Returns:
            status "success" with id and name of the new group, status
            "exists" with the existing one's id and name, or status "error".
        """
        return _create_named("product_groups", name, {"description": description})
