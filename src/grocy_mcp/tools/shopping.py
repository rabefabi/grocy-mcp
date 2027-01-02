"""
Shopping list tools for Grocy MCP server.

Manage shopping lists: view, add items, remove items, and integrate with recipes.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Any

import httpx

from ..utils.annotations import DESTRUCTIVE, READ_ONLY, WRITE
from ..utils.resolve import _normalize, resolution_error, resolve_object
from ..utils.shape import names_by_id, shape_response
from ..utils.units import conversion_factors, convert, to_stock_unit
from .products import _resolve_unit_id
from .recipes import named_amounts

_SHOPPING_LIST_KEEP = {
    "id",
    "product_id",
    "amount",
    "note",
    "done",
    "shopping_list_id",  # machine-actionable: identifies which shopping list an item belongs to
    "qu_id",
}

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")


def _resolve_list_product(
    client: GrocyClient, product_name: str, product_id: int | None
) -> dict[str, Any]:
    """Resolve the product of a shopping list write; only a confident name match."""
    return resolve_object(
        client,
        "products",
        product_name,
        product_id,
        entity_label="product",
        required=True,
        strict=True,
    )


def _to_stock_amount(
    client: GrocyClient, product_id: int, amount: float, unit_name: str
) -> dict[str, Any]:
    """Convert an amount in unit_name (default: purchase unit) to the stock unit.

    Grocy stores shopping list amounts in the product's stock unit. Returns
    {ok, stock_amount, stock_qu_id, product}, or {ok: False, error, ...}.
    """
    product = client.get(f"/api/objects/products/{product_id}")
    qu_id = int(product["qu_id_purchase"])
    if unit_name:
        resolved_unit = _resolve_unit_id(client, unit_name)
        if not resolved_unit["ok"]:
            return {"ok": False, **resolution_error(resolved_unit)}
        qu_id = int(resolved_unit["id"])
    return {"product": product, **to_stock_unit(client, product, amount, qu_id)}


def _conversion_error(converted: dict[str, Any]) -> dict[str, Any]:
    fields = ("error", "matches", "valid_units", "suggestion")
    return {"status": "error", **{k: converted[k] for k in fields if k in converted}}


def _is_ticked(item: dict[str, Any]) -> bool:
    return bool(int(item.get("done") or 0))


def _add_free_text(client: GrocyClient, free_text: str, amount: float) -> dict[str, Any]:
    """Put an item without a product on list 1; its note is the name."""
    text = free_text.strip()
    if not text:
        return {"status": "error", "error": "free_text is empty"}
    name = _normalize(text)
    products = [
        {"id": p["id"], "name": p["name"], "score": 1.0}
        for p in client.get("/api/objects/products")
        if int(p.get("active") or 0) and _normalize(p["name"]) == name
    ]
    if products:
        return {
            "status": "error",
            "error": f"'{text}' is a product, not free text",
            "matches": products,
            "suggestion": "Use product_name instead of free_text",
        }
    for item in client.get("/api/objects/shopping_list"):
        if (
            item.get("product_id") is None
            and int(item["shopping_list_id"]) == 1
            and not _is_ticked(item)
            and _normalize(item.get("note") or "") == name
        ):
            return {
                "status": "exists",
                "item_id": int(item["id"]),
                "free_text": item["note"],
                "amount": item["amount"],
            }
    created = client.post(
        "/api/objects/shopping_list",
        {"note": text, "amount": amount, "shopping_list_id": 1},
    )
    return {
        "status": "success",
        "item_id": int(created["created_object_id"]),
        "free_text": text,
        "amount": amount,
    }


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register shopping list tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_shopping_list() -> list[dict[str, Any]]:
        """
        Get the current shopping list.

        Returns:
            List of items with id, shopping_list_id, product_id, product_name,
            qu_id, unit_name, amount, note, and done. amount is in unit_name
            (usually the purchase unit, e.g. 2 pack); when that differs from
            the product's stock unit, stock_amount and stock_unit_name give
            the amount in the stock unit (e.g. 1000 g). Without a conversion
            between the two, amount and unit are the stock unit's.
            product_name and unit_name are null when the item has no product
            or unit. Without a product (free text), note is the item's name.
            done is 1 for a ticked item.
        """
        items = shape_response(
            client.get("/api/objects/shopping_list"), _SHOPPING_LIST_KEEP
        )
        products = {p["id"]: p for p in client.get("/api/objects/products")}
        unit_names = names_by_id(client.get("/api/objects/quantity_units"))
        factors = conversion_factors(client) if items else {}
        for item in items:
            product = products.get(item.get("product_id"))
            item["product_name"] = product.get("name") if product else None
            # Grocy stores the amount in the stock unit; qu_id is the display unit.
            if product and item.get("qu_id") is not None:
                stock_qu_id = int(product["qu_id_stock"])
                stock_amount = float(item.get("amount") or 0)
                amount = convert(
                    factors, int(product["id"]), stock_amount, stock_qu_id, int(item["qu_id"])
                )
                if amount is None:
                    item["qu_id"] = stock_qu_id
                elif int(item["qu_id"]) != stock_qu_id:
                    item["amount"] = round(amount, 4)
                    item["stock_amount"] = stock_amount
                    item["stock_unit_name"] = unit_names.get(stock_qu_id)
            item["unit_name"] = unit_names.get(item.get("qu_id"))
        return items

    @mcp.tool(annotations=WRITE)
    def add_to_shopping_list(
        product_name: str = "",
        product_id: int | None = None,
        amount: float = 1.0,
        note: str = "",
        unit_name: str = "",
        free_text: str = "",
    ) -> dict[str, Any]:
        """
        Add a product, or free text without a product, to the shopping list.

        The product name must match exactly or nearly; otherwise the result
        lists the candidate matches. If the product is on the list already,
        amount is added to it; a ticked item is opened again with the new
        amount and note instead.

        Args:
            product_name: Product name (resolved to ID if provided)
            product_id: Product ID; if given with product_name, both must name
                        the same product
            amount: Quantity to add, in unit_name
            note: Optional note (e.g., "For the pasta recipe")
            unit_name: Unit of amount; defaults to the product's purchase
                       unit. Needs a conversion to the product's stock unit.
            free_text: Name of a one-off item that is no product (e.g.
                       "Wrapping paper"). Only together with amount, a plain
                       number.

        Returns:
            status, product_name and stock_amount/stock_unit_name (what
            was added in the stock unit), or status "error" (e.g. no
            conversion from unit_name to the stock unit, with valid_units).
            For free_text: status, item_id, free_text and amount. Status
            "exists" means the same text is open on the list already and
            nothing was changed.
        """
        if free_text:
            if product_name or product_id is not None or unit_name or note:
                return {
                    "status": "error",
                    "error": "free_text cannot be combined with product_name, "
                    "product_id, unit_name or note, only with amount",
                }
            return _add_free_text(client, free_text, amount)

        resolved_product = _resolve_list_product(client, product_name, product_id)
        if not resolved_product["ok"]:
            error = {"status": "error", **resolution_error(resolved_product)}
            if product_name and product_id is None:
                error["suggestion"] = (
                    "Use the exact name or product_id of a match. If none of them is "
                    "meant, pass free_text for a one-off item that needs no product"
                )
            return error
        product_id = int(resolved_product["id"])
        converted = _to_stock_amount(client, product_id, amount, unit_name)
        if not converted["ok"]:
            return _conversion_error(converted)

        body: dict[str, Any] = {
            "product_id": product_id,
            "product_amount": converted["stock_amount"],
        }
        if note:
            body["note"] = note

        product = converted["product"]
        try:
            listed = client.get(
                "/api/objects/shopping_list",
                params={"query[]": [f"product_id={product_id}", "shopping_list_id=1"]},
            )
            # add-product raises the amount of the first item even if it is ticked,
            # and leaves it ticked. It refuses inactive products; a PUT would not.
            if listed and _is_ticked(listed[0]) and int(product["active"]):
                client.put(
                    f"/api/objects/shopping_list/{int(listed[0]['id'])}",
                    {
                        "amount": converted["stock_amount"],
                        "qu_id": product["qu_id_purchase"],
                        "note": note,
                        "done": 0,
                    },
                )
            else:
                client.post("/api/stock/shoppinglist/add-product", body)
            return {
                "status": "success",
                "product_name": product["name"],
                "stock_amount": converted["stock_amount"],
                "stock_unit_name": client.get(
                    f"/api/objects/quantity_units/{converted['stock_qu_id']}"
                ).get("name"),
            }
        except Exception as e:
            log.error("Failed to add to shopping list: %s", e)
            return {"status": "error", "error": str(e)}

    @mcp.tool(annotations=DESTRUCTIVE)
    def remove_from_shopping_list(
        product_name: str = "",
        product_id: int | None = None,
        amount: float | None = None,
        unit_name: str = "",
        item_id: int | None = None,
        done_only: bool = False,
    ) -> dict[str, Any]:
        """
        Remove a product, one item or all ticked items from the shopping list.

        Without amount, the product is removed from every shopping list.
        With amount, it is subtracted from the product's first list item;
        an item whose amount reaches 0 disappears. The product name must
        match exactly or nearly; otherwise the result lists the candidates.

        Args:
            product_name: Product name
            product_id: Product ID; if given with product_name, both must name
                        the same product
            amount: Optional amount to remove, in unit_name
            unit_name: Unit of amount; defaults to the product's purchase
                       unit. Needs a conversion to the product's stock unit.
            item_id: id of one item from get_shopping_list, with or without a
                     product. Not together with any other argument.
            done_only: True removes all ticked items on every shopping list;
                       open ones stay. Not together with any other argument.

        Returns:
            status and, unless amount was given, removed_items (0 if
            done_only found nothing ticked), or status "error" (not on the
            list, or no conversion from unit_name to the stock unit, with
            valid_units).
        """
        if item_id is not None or done_only:
            if (
                (item_id is not None and done_only)
                or product_name
                or product_id is not None
                or amount is not None
                or unit_name
            ):
                return {
                    "status": "error",
                    "error": "item_id and done_only cannot be combined with each "
                    "other or with any other argument",
                }
            ids = [
                int(item["id"])
                for item in client.get("/api/objects/shopping_list")
                if (_is_ticked(item) if done_only else int(item["id"]) == item_id)
            ]
            if not ids and not done_only:
                return {
                    "status": "error",
                    "error": f"No item with id {item_id} on the shopping list",
                }
            for found_id in ids:
                client.delete(f"/api/objects/shopping_list/{found_id}")
            return {"status": "success", "removed_items": len(ids)}

        resolved_product = _resolve_list_product(client, product_name, product_id)
        if not resolved_product["ok"]:
            return {"status": "error", **resolution_error(resolved_product)}
        product_id = int(resolved_product["id"])

        try:
            if amount is None:
                items = client.get(
                    "/api/objects/shopping_list",
                    params={"query[]": f"product_id={product_id}"},
                )
                if not items:
                    return {
                        "status": "error",
                        "error": f"Product {product_id} is not on the shopping list",
                    }
                # Grocy's remove-product touches only the first matching item.
                for item in items:
                    client.delete(f"/api/objects/shopping_list/{int(item['id'])}")
                return {"status": "success", "removed_items": len(items)}

            converted = _to_stock_amount(client, product_id, amount, unit_name)
            if not converted["ok"]:
                return _conversion_error(converted)
            body = {"product_id": product_id, "product_amount": converted["stock_amount"]}
            client.post("/api/stock/shoppinglist/remove-product", body)
            return {"status": "success"}
        except Exception as e:
            log.error("Failed to remove from shopping list: %s", e)
            return {"status": "error", "error": str(e)}

    @mcp.tool(annotations=WRITE)
    def add_recipe_missing_to_shopping_list(
        recipe_name: str = "",
        recipe_id: int | None = None,
    ) -> dict[str, Any]:
        """
        Add missing ingredients from a recipe to the shopping list.

        Uses Grocy's built-in logic to determine what's missing based on current stock.

        Args:
            recipe_name: Recipe name (resolved to ID if provided)
            recipe_id: Recipe ID; if given with recipe_name, both must name
                       the same recipe

        Returns:
            status "success" with recipe_id, recipe_name and added: one entry
            per product put on the list with product_id, product_name, amount
            and unit_name (the stock unit). Empty when nothing is missing or
            the list already covers it. A warning instead of added means:
            done, but what was added could not be read.
        """
        resolved_recipe = resolve_object(
            client,
            "recipes",
            recipe_name,
            recipe_id,
            entity_label="recipe",
            required=True,
        )
        if not resolved_recipe["ok"]:
            return resolution_error(resolved_recipe)
        recipe_id = int(resolved_recipe["id"])

        def listed() -> dict[Any, float]:
            amounts: dict[Any, float] = defaultdict(float)
            for item in client.get("/api/objects/shopping_list"):
                amounts[item.get("product_id")] += float(item.get("amount") or 0)
            return amounts

        try:
            recipe = client.get(f"/api/objects/recipes/{recipe_id}")
            before = listed()
            client.post(
                f"/api/recipes/{recipe_id}/add-not-fulfilled-products-to-shoppinglist",
                {},
            )
        except Exception as e:
            log.error("Failed to add recipe to shopping list: %s", e)
            return {"status": "error", "error": str(e)}
        result = {
            "status": "success",
            "recipe_id": recipe_id,
            "recipe_name": recipe["name"],
        }
        try:
            # Grocy answers with nothing; what it added is the difference.
            added = {
                product_id: amount - before[product_id]
                for product_id, amount in listed().items()
                if product_id is not None and amount > before[product_id]
            }
            return {**result, "added": named_amounts(client, added)}
        except httpx.HTTPError as e:
            # The items are on the list; after an error the caller would repeat the call.
            warning = f"Added, do not repeat. What was added is not readable: {e}"
            return {**result, "warning": warning}
