"""Product and unit-conversion tools for Grocy MCP server."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any

import httpx

from ..client import GrocyAPIError
from ..utils.annotations import DESTRUCTIVE, WRITE
from ..utils.barcodes import (
    clean_barcode,
    find_barcode,
    invalid_gtin_reason,
    shape_barcode,
)
from ..utils.resolve import (
    int_or_none,
    resolution_error,
    resolve_by_name,
    resolve_name_and_id,
    resolve_object,
)
from ..utils.shape import names_by_id
from ..utils.stores import find_store
from ..utils.units import conversion_factors, convert, resolve_conversions
from .lookups import shape_product

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")


def _resolve_location(
    client: GrocyClient, location_name: str | None, location_id: int | None
) -> dict[str, Any]:
    return resolve_object(
        client,
        "locations",
        location_name,
        location_id,
        entity_label="location",
        reject_low_confidence=True,
    )


def _resolve_store(client: GrocyClient, store_name: str) -> dict[str, Any]:
    """{id} of the store with this name ("" gives None), or {error, suggestions}."""
    if not store_name.strip():
        return {"id": None}
    store = find_store(client, store_name)
    if store is None:
        stores = client.get("/api/objects/shopping_locations")
        return {
            "error": f"Store '{store_name.strip()}' not found",
            "suggestions": sorted(str(s["name"]) for s in stores),
        }
    return {"id": int(store["id"])}


def _resolve_unit_id(client: GrocyClient, unit_name: str) -> dict[str, Any]:
    """Resolve a quantity unit by name.

    The exact spelling wins; otherwise a unique case-insensitive match. Units
    that differ only by case (e.g. "Pack" and "pack") without an exact match
    are reported as ambiguous instead of picking one.
    """
    units = client.get("/api/objects/quantity_units")
    wanted = unit_name.strip()
    same_case = [u for u in units if str(u.get("name", "")).strip() == wanted]
    any_case = [
        u for u in units if str(u.get("name", "")).strip().lower() == wanted.lower()
    ]
    for hits in (same_case, any_case):
        if len(hits) == 1:
            return {
                "ok": True,
                "id": int(hits[0]["id"]),
                "name": hits[0].get("name"),
                "confidence": "high",
                "matches": [
                    {"id": int(hits[0]["id"]), "name": hits[0].get("name"), "score": 1.0}
                ],
                "error": None,
                "suggestion": None,
            }
    if any_case:
        return {
            "ok": False,
            "id": None,
            "name": None,
            "confidence": "none",
            "matches": [
                {"id": int(u["id"]), "name": u.get("name"), "score": 1.0}
                for u in sorted(any_case, key=lambda u: int(u["id"]))
            ],
            "error": f"Several quantity units are named '{unit_name}' apart from case",
            "suggestion": "Use the exact spelling or the unit ID",
        }

    return resolve_by_name(units, unit_name, entity_label="quantity unit")


def _resolve_unit(
    client: GrocyClient, unit_name: str | None, unit_id: int | None
) -> dict[str, Any]:
    return resolve_name_and_id(
        unit_name,
        unit_id,
        lambda name: _resolve_unit_id(client, name),
        entity_label="quantity unit",
    )


def _resolve_product(
    client: GrocyClient,
    product_name: str | None,
    product_id: int | None,
    *,
    entity_label: str = "product",
    required: bool = False,
) -> dict[str, Any]:
    """Resolve a product for a write: only an exact or near-identical name."""
    return resolve_object(
        client,
        "products",
        product_name,
        product_id,
        entity_label=entity_label,
        required=required,
        strict=True,
    )


def _upsert_conversion(
    client: GrocyClient,
    from_qu_id: int,
    to_qu_id: int,
    factor: float,
    product_id: int | None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """Create a conversion, or replace the factor of the one for the same units.

    Without ``overwrite`` only Grocy's 1:1 placeholder (ADR-057) is replaced.
    Grocy keeps the inverse conversion in step on create and update.
    """
    params = {"query[]": f"product_id={product_id}"} if product_id is not None else None
    existing = next(
        (
            c
            for c in client.get("/api/objects/quantity_unit_conversions", params=params)
            if int(c["from_qu_id"]) == from_qu_id
            and int(c["to_qu_id"]) == to_qu_id
            and c.get("product_id") == product_id
        ),
        None,
    )
    payload: dict[str, Any] = {
        "from_qu_id": from_qu_id,
        "to_qu_id": to_qu_id,
        "factor": factor,
    }
    if product_id is not None:
        payload["product_id"] = product_id
    if existing is None:
        created = client.post("/api/objects/quantity_unit_conversions", payload)
        return {"status": "success", "conversion": created}
    conversion = {"id": int(existing["id"]), "product_id": product_id, **payload}
    current = float(existing["factor"])
    if math.isclose(current, factor):  # Grocy keeps 14 digits of 1/3
        return {"status": "unchanged", "conversion": conversion}
    if not overwrite and (product_id is None or current != 1):
        return {
            "status": "exists",
            "conversion": {**conversion, "factor": existing["factor"]},
            "suggestion": (
                f"Nothing changed. Ask the user whether {current:g} or {factor:g} is "
                "right; overwrite=True replaces the factor"
            ),
        }
    client.put(
        f"/api/objects/quantity_unit_conversions/{int(existing['id'])}",
        {"factor": factor},
    )
    return {
        "status": "updated",
        "conversion": conversion,
        "previous_factor": existing["factor"],
    }


def _placeholder_warnings(
    client: GrocyClient,
    product_id: int,
    stock_unit: int,
    unit_names: dict[Any, Any],
    set_from: int | None = None,
) -> list[str]:
    """One warning per 1:1 conversion to the stock unit that Grocy set for the product.

    ``set_from`` is a unit whose factor the caller just set to 1 on purpose.
    """
    warnings: list[str] = []
    for conversion in client.get(
        "/api/objects/quantity_unit_conversions",
        params={"query[]": f"product_id={product_id}"},
    ):
        from_qu_id = int(conversion["from_qu_id"])
        if (
            int(conversion["to_qu_id"]) == stock_unit
            and float(conversion["factor"]) == 1
            and from_qu_id != set_from
        ):
            warnings.append(
                f"Grocy set 1 {unit_names.get(from_qu_id)} = "
                f"1 {unit_names.get(stock_unit)} for this product. If that is "
                "wrong, correct it with create_quantity_unit_conversion "
                "(next time pass purchase_to_stock_factor)."
            )
    return warnings


def _stock_where(client: GrocyClient, product_id: int) -> tuple[float, list[dict[str, Any]]]:
    """The product's total stock and the amount per location."""
    total = float(client.get(f"/api/stock/products/{product_id}").get("stock_amount") or 0)
    if not total:
        return 0.0, []
    return total, [
        {"location_name": row.get("location_name"), "amount": float(row["amount"])}
        for row in client.get(f"/api/stock/products/{product_id}/locations")
    ]


def _stock_text(total: float, where: list[dict[str, Any]], unit: Any) -> str:
    places = ", ".join(f"{w['amount']:g} {unit} in {w['location_name']}" for w in where)
    return f"{total:g} {unit} in stock" + (f" ({places})" if places else "")


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register product and conversion tools."""

    @mcp.tool(annotations=WRITE)
    def create_product(
        name: str,
        location_name: str = "",
        location_id: int | None = None,
        qu_id_stock: int | None = None,
        qu_id_purchase: int | None = None,
        qu_id_consume: int | None = None,
        qu_stock_name: str = "",
        qu_purchase_name: str = "",
        qu_consume_name: str = "",
        default_best_before_days: int = 0,
        calories: float | None = None,
        product_group_id: int | None = None,
        parent_product_name: str = "",
        parent_product_id: int | None = None,
        description: str = "",
        min_stock_amount: float | None = None,
        purchase_to_stock_factor: float | None = None,
        store_name: str = "",
    ) -> dict[str, Any]:
        """
        Create a new Grocy product.

        Before creating, search for similar products with get_products: a
        product the household already has (a synonym, the dried form of a
        fresh herb, another brand of the same thing) is usually the better
        choice. Interchangeable varieties are one product with one barcode per
        variety (add_product_barcode); a parent product with a child per
        variety only when a recipe asks for a specific variety.

        Uses sensible defaults when optional IDs are omitted:
        - default location from existing products (if available)
        - first quantity unit as fallback for stock/purchase/consume units

        Location, units and the parent product can be given by name or ID.
        When both are given (e.g. location_name and location_id), they must
        name the same entity. The parent product's name must match exactly or
        nearly.

        Args:
            min_stock_amount: Minimum stock in the stock unit; below it Grocy
                lists the product as missing (e.g. 1 for "buy again when
                empty").
            purchase_to_stock_factor: Stock units in one purchase unit, e.g.
                750 for a 750 g pack when stocked in g. Required in practice
                when the purchase unit differs from the stock unit: Grocy
                otherwise sets 1 purchase unit = 1 stock unit.
            store_name: Default store, where the product is usually bought
                (an existing Grocy shopping location; exact name, ignoring
                case). An unknown one gives an error with the store names in
                suggestions.

        Returns:
            status and product (Grocy's create response). warnings lists
            each unit Grocy converts 1:1 to the stock unit, because no
            factor was given; correct it with create_quantity_unit_conversion.
        """
        # Grocy API does not support query param - fetch all and filter client-side
        all_products = client.get("/api/objects/products")
        name_lower = name.strip().lower()
        dup = [
            p
            for p in all_products
            if str(p.get("name", "")).strip().lower() == name_lower
        ]
        if dup:
            return {
                "status": "error",
                "error": f"Product '{name}' already exists",
                "existing_product": {
                    "id": dup[0].get("id"),
                    "name": dup[0].get("name"),
                },
                "suggestion": "Use the existing product or choose a different name",
            }

        resolved = _resolve_location(client, location_name, location_id)
        if not resolved["ok"]:
            return {"status": "error", **resolution_error(resolved)}
        resolved_location_id = resolved["id"]

        store = _resolve_store(client, store_name)
        if "error" in store:
            return {"status": "error", **store}

        units = client.get("/api/objects/quantity_units")
        fallback_unit_id = int(units[0]["id"]) if units else None

        resolved_parent = _resolve_product(
            client, parent_product_name, parent_product_id, entity_label="parent product"
        )
        if not resolved_parent["ok"]:
            return {"status": "error", **resolution_error(resolved_parent)}

        resolved_units: list[int | None] = []
        for unit_name, unit_id in (
            (qu_stock_name, qu_id_stock),
            (qu_purchase_name, qu_id_purchase),
            (qu_consume_name, qu_id_consume),
        ):
            resolved = _resolve_unit(client, unit_name, unit_id)
            if not resolved["ok"]:
                return {"status": "error", **resolution_error(resolved)}
            resolved_units.append(resolved["id"])
        stock_unit, purchase_unit, consume_unit = resolved_units

        if stock_unit is None:
            stock_unit = fallback_unit_id
        if stock_unit is None:
            return {
                "status": "error",
                "error": "No quantity units available; cannot create product",
                "suggestion": "Create at least one quantity unit in Grocy first",
            }
        if purchase_unit is None:
            purchase_unit = stock_unit
        if consume_unit is None:
            consume_unit = stock_unit
        if purchase_to_stock_factor is not None and purchase_unit == stock_unit:
            return {
                "status": "error",
                "error": "purchase_to_stock_factor needs a purchase unit other than the stock unit",
            }

        if resolved_location_id is None:
            products = client.get("/api/objects/products")
            default_loc = next(
                (
                    p.get("location_id")
                    for p in products
                    if p.get("location_id") is not None
                ),
                None,
            )
            resolved_location_id = default_loc

        payload: dict[str, Any] = {
            "name": name,
            "qu_id_stock": int(stock_unit),
            "qu_id_purchase": int(purchase_unit),
            "qu_id_consume": int(consume_unit),
            "default_best_before_days": default_best_before_days,
        }

        if resolved_location_id is not None:
            payload["location_id"] = int(resolved_location_id)
        if calories is not None:
            payload["calories"] = calories
        if product_group_id is not None:
            payload["product_group_id"] = product_group_id
        if resolved_parent["id"] is not None:
            payload["parent_product_id"] = int(resolved_parent["id"])
        if description:
            payload["description"] = description
        if min_stock_amount is not None:
            payload["min_stock_amount"] = min_stock_amount
        if store["id"] is not None:
            payload["shopping_location_id"] = store["id"]

        try:
            created = client.post("/api/objects/products", payload)
        except Exception as exc:
            log.error("Failed to create product '%s': %s", name, exc)
            return {
                "status": "error",
                "error": str(exc),
                "suggestion": "Check required fields and uniqueness constraints",
            }
        result: dict[str, Any] = {"status": "success", "product": created}
        product_id = int(created["created_object_id"])
        warnings: list[str] = []
        if purchase_to_stock_factor is not None:
            try:
                _upsert_conversion(
                    client,
                    int(purchase_unit),
                    int(stock_unit),
                    purchase_to_stock_factor,
                    product_id,
                )
            except httpx.HTTPStatusError as exc:
                warnings.append(f"Product created, but setting the factor failed: {exc}")
        # Grocy converts each other unit of a new product 1:1 to the stock unit.
        warnings += _placeholder_warnings(
            client,
            product_id,
            int(stock_unit),
            names_by_id(units),
            int(purchase_unit) if purchase_to_stock_factor is not None else None,
        )
        if warnings:
            result["warnings"] = warnings
        return result

    @mcp.tool(annotations=DESTRUCTIVE)
    def update_product(
        product_id: int,
        name: str | None = None,
        description: str | None = None,
        location_id: int | None = None,
        location_name: str | None = None,
        parent_product_name: str | None = None,
        parent_product_id: int | None = None,
        default_best_before_days: int | None = None,
        calories: float | None = None,
        product_group_id: int | None = None,
        min_stock_amount: float | None = None,
        treat_opened_as_out_of_stock: bool | None = None,
        move_on_open: bool | None = None,
        default_consume_location_name: str | None = None,
        default_consume_location_id: int | None = None,
        default_best_before_days_after_open: int | None = None,
        quick_consume_amount: float | None = None,
        quick_open_amount: float | None = None,
        qu_id_stock: int | None = None,
        qu_id_purchase: int | None = None,
        qu_id_consume: int | None = None,
        qu_stock_name: str | None = None,
        qu_purchase_name: str | None = None,
        qu_consume_name: str | None = None,
        purchase_to_stock_factor: float | None = None,
        store_name: str | None = None,
    ) -> dict[str, Any]:
        """
        Update an existing Grocy product.

        Only explicitly provided fields are sent to the API. Locations, units
        and the parent product can be given by name or ID; when both are
        given, they must name the same entity.

        Units: the stock unit changes only while the product has no stock
        (book it to 0 first, then back in the new unit). Purchase and consume
        units that were the old stock unit follow the new one unless given.
        Grocy keeps stock amounts as numbers, so a product that was ever in
        stock also needs a conversion between the old and the new stock unit
        (e.g. 1 jar = 300 g, create_quantity_unit_conversion) first. With the
        stock unit, min_stock_amount is converted and the quick amounts are
        set to 1, unless given.

        Args:
            parent_product_name: Parent product; its name must match exactly
                or nearly.
            parent_product_id: The same by ID.
            min_stock_amount: Minimum stock in the stock unit; below it Grocy
                lists the product as missing.
            treat_opened_as_out_of_stock: True: opened stock does NOT count
                towards min_stock_amount (Grocy's default); False: it counts.
                For a child product Grocy applies the parent's setting; the
                child's own value has no effect.
            move_on_open: Move stock to the default consume location when it
                is opened (e.g. from the pantry to the fridge).
            default_consume_location_name: Where opened stock goes and where
                consumption takes from first.
            default_consume_location_id: The same by ID.
            default_best_before_days_after_open: Days the product keeps once
                opened; 0 leaves the best-before date unchanged on opening.
            quick_consume_amount: Amount in the stock unit that the quick
                consume button in Grocy's stock overview books.
            quick_open_amount: The same for the quick open button.
            purchase_to_stock_factor: Stock units in one purchase unit, e.g.
                250 for a 250 g pack when stocked in g; sets or corrects the
                product's conversion. Needs a purchase unit other than the
                stock unit.
            store_name: Default store (an existing Grocy shopping location;
                exact name, ignoring case); "" clears it.

        Returns:
            status "success" with the updated product, shaped like an entry
            of get_products(details=True) without conversions and barcodes.
            After a stock unit change, adjusted holds the old and new value
            of min_stock_amount and the quick amounts that were changed
            without being given. warnings lists each unit Grocy converts 1:1 to the stock
            unit after a unit change, and a min_stock_amount that could not
            be converted.
        """
        payload: dict[str, Any] = {}

        if name is not None:
            if not name.strip():
                return {"status": "error", "error": "name cannot be empty"}
            payload["name"] = name.strip()

        if description is not None:
            payload["description"] = description

        resolved = _resolve_location(client, location_name, location_id)
        if not resolved["ok"]:
            return {"status": "error", **resolution_error(resolved)}
        if resolved["id"] is not None:
            payload["location_id"] = int(resolved["id"])

        resolved = _resolve_location(
            client, default_consume_location_name, default_consume_location_id
        )
        if not resolved["ok"]:
            return {"status": "error", **resolution_error(resolved)}
        if resolved["id"] is not None:
            payload["default_consume_location_id"] = int(resolved["id"])

        if store_name is not None:
            store = _resolve_store(client, store_name)
            if "error" in store:
                return {"status": "error", **store}
            payload["shopping_location_id"] = store["id"]

        if min_stock_amount is not None:
            payload["min_stock_amount"] = min_stock_amount
        if treat_opened_as_out_of_stock is not None:
            payload["treat_opened_as_out_of_stock"] = int(treat_opened_as_out_of_stock)
        if move_on_open is not None:
            payload["move_on_open"] = int(move_on_open)
        if default_best_before_days_after_open is not None:
            payload["default_best_before_days_after_open"] = int(
                default_best_before_days_after_open
            )
        for key, amount in (
            ("quick_consume_amount", quick_consume_amount),
            ("quick_open_amount", quick_open_amount),
        ):
            if amount is not None:
                if amount <= 0:
                    return {"status": "error", "error": f"{key} must be greater than 0"}
                payload[key] = amount

        resolved = _resolve_product(
            client, parent_product_name, parent_product_id, entity_label="parent product"
        )
        if not resolved["ok"]:
            return {"status": "error", **resolution_error(resolved)}
        if resolved["id"] is not None:
            payload["parent_product_id"] = int(resolved["id"])

        if default_best_before_days is not None:
            if default_best_before_days < 0:
                return {
                    "status": "error",
                    "error": "default_best_before_days cannot be negative",
                }
            payload["default_best_before_days"] = int(default_best_before_days)

        if calories is not None:
            payload["calories"] = calories

        if product_group_id is not None:
            payload["product_group_id"] = int(product_group_id)

        new_units: dict[str, int] = {}
        for key, unit_name, unit_id in (
            ("qu_id_stock", qu_stock_name, qu_id_stock),
            ("qu_id_purchase", qu_purchase_name, qu_id_purchase),
            ("qu_id_consume", qu_consume_name, qu_id_consume),
        ):
            resolved = _resolve_unit(client, unit_name, unit_id)
            if not resolved["ok"]:
                return {"status": "error", **resolution_error(resolved)}
            if resolved["id"] is not None:
                new_units[key] = int(resolved["id"])

        warnings: list[str] = []
        adjusted: dict[str, dict[str, Any]] = {}
        unit_names: dict[Any, Any] = {}
        old_stock_unit: int | None = None
        stock_unit: int | None = None
        purchase_unit: int | None = None
        if new_units or purchase_to_stock_factor is not None:
            product = client.get(f"/api/objects/products/{product_id}")
            unit_names = names_by_id(client.get("/api/objects/quantity_units"))
            old_stock_unit = int(product["qu_id_stock"])
            stock_unit = new_units.get("qu_id_stock", old_stock_unit)
            if stock_unit != old_stock_unit:
                total, where = _stock_where(client, int(product_id))
                if total:
                    return {
                        "status": "error",
                        "error": (
                            f"The stock unit of '{product['name']}' can only change "
                            "while it has no stock: "
                            + _stock_text(total, where, unit_names.get(old_stock_unit))
                        ),
                        "suggestion": (
                            "Book the stock to 0 (set_stock_amount), change the unit, "
                            "then book the stock again in the new unit"
                        ),
                    }
                for key in ("qu_id_purchase", "qu_id_consume", "qu_id_price"):
                    if (
                        key not in new_units
                        and product.get(key) is not None
                        and int(product[key]) == old_stock_unit
                    ):
                        new_units[key] = stock_unit
            purchase_unit = new_units.get("qu_id_purchase", int(product["qu_id_purchase"]))
            if purchase_to_stock_factor is not None and purchase_unit == stock_unit:
                return {
                    "status": "error",
                    "error": "purchase_to_stock_factor needs a purchase unit other than the stock unit",
                }
            if purchase_to_stock_factor is not None:
                # Before the unit changes, so that amounts are converted with it.
                _upsert_conversion(
                    client, purchase_unit, stock_unit, purchase_to_stock_factor, int(product_id)
                )
            if stock_unit != old_stock_unit:
                for key in ("quick_consume_amount", "quick_open_amount"):
                    if key not in payload:
                        payload[key] = 1
                        if float(product[key]) != 1:
                            adjusted[key] = {"old": product[key], "new": 1}
                minimum = float(product["min_stock_amount"])
                if minimum > 0 and min_stock_amount is None:
                    # Grocy converts every other amount, but not this one.
                    converted = convert(
                        conversion_factors(client, int(product_id)),
                        int(product_id),
                        minimum,
                        old_stock_unit,
                        stock_unit,
                    )
                    if converted is None:
                        old, new = unit_names.get(old_stock_unit), unit_names.get(stock_unit)
                        warnings.append(
                            f"min_stock_amount is still {minimum:g}, which now means "
                            f"{minimum:g} {new} instead of {minimum:g} {old}: there is "
                            "no real conversion between them. Set it with min_stock_amount."
                        )
                    else:
                        payload["min_stock_amount"] = round(converted, 6)
                        adjusted["min_stock_amount"] = {
                            "old": product["min_stock_amount"],
                            "new": payload["min_stock_amount"],
                        }
            payload.update(
                {
                    key: unit
                    for key, unit in new_units.items()
                    if product.get(key) is None or int(product[key]) != unit
                }
            )

        if not payload and purchase_to_stock_factor is None:
            return {
                "status": "error",
                "error": "No fields to update",
                "suggestion": "Provide at least one product field",
            }

        # Grocy converts these three along with the stock unit, even when the
        # same request sets them, so they follow in a second one.
        after_unit_change = {
            key: payload.pop(key)
            for key in ("quick_consume_amount", "quick_open_amount", "calories")
            if "qu_id_stock" in payload and key in payload
        }
        if payload:
            try:
                client.put(f"/api/objects/products/{product_id}", payload)
            except Exception as exc:
                log.error("Failed to update product %s: %s", product_id, exc)
                if not (
                    isinstance(exc, GrocyAPIError)
                    and "qu_id_stock can only be changed" in str(exc)
                ):
                    return {
                        "status": "error",
                        "error": str(exc),
                        "suggestion": "Verify product_id and updatable fields",
                    }
                old, new = unit_names.get(old_stock_unit), unit_names.get(stock_unit)
                return {
                    "status": "error",
                    "error": (
                        f"Grocy changes the stock unit from {old} to {new} only when "
                        "the product has a conversion between them, because it was "
                        "in stock before"
                    ),
                    "suggestion": (
                        f"Ask how many {old} one {new} is, set it with "
                        f"create_quantity_unit_conversion(from_unit_name='{new}', "
                        f"to_unit_name='{old}', factor=..., product_id={product_id}), "
                        "then change the unit again"
                    ),
                }
        if after_unit_change:
            client.put(f"/api/objects/products/{product_id}", after_unit_change)
        if any(key.startswith("qu_id_") for key in payload):
            assert stock_unit is not None
            warnings += _placeholder_warnings(
                client,
                int(product_id),
                stock_unit,
                unit_names,
                purchase_unit if purchase_to_stock_factor is not None else None,
            )
        result: dict[str, Any] = {
            "status": "success",
            "product": shape_product(client, int(product_id)),
        }
        if adjusted:
            result["adjusted"] = adjusted
        if warnings:
            result["warnings"] = warnings
        return result

    @mcp.tool(annotations=DESTRUCTIVE)
    def delete_product(
        product_name: str = "",
        product_id: int | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """
        Delete a product, e.g. a duplicate created by mistake.

        For a duplicate with stock, barcodes or recipes use merge_products,
        which moves them to the product that stays.

        Refused while the product has stock: book it to 0 first. Also refused
        while recipes, shopping list entries, meal plan entries or child
        products reference it; the result names them. force=True deletes it
        anyway: Grocy then removes the recipe ingredients, shopping list and
        meal plan entries with it, and the child products lose their parent.
        Grocy cannot restore a deleted product. The name must match exactly
        or nearly.

        Returns:
            status "success" with the deleted product's id and name, or
            status "error" with the stock or the references that block it.
        """
        resolved = _resolve_product(client, product_name, product_id, required=True)
        if not resolved["ok"]:
            return {"status": "error", **resolution_error(resolved)}
        pid = int(resolved["id"])
        product = client.get(f"/api/objects/products/{pid}")
        name = product["name"]

        total, where = _stock_where(client, pid)
        if total:
            unit = names_by_id(client.get("/api/objects/quantity_units")).get(
                product["qu_id_stock"]
            )
            return {
                "status": "error",
                "error": f"'{name}' has stock: {_stock_text(total, where, unit)}",
                "suggestion": (
                    "If it is a duplicate, merge_products moves the stock to the "
                    "product that stays. Otherwise book it to 0 with "
                    "set_stock_amount, then delete"
                ),
            }

        def rows(entity: str, field: str) -> list[dict[str, Any]]:
            return client.get(
                f"/api/objects/{entity}", params={"query[]": f"{field}={pid}"}
            )

        recipe_names = names_by_id(client.get("/api/objects/recipes"))
        references: dict[str, Any] = {}
        recipes = sorted(
            {str(recipe_names.get(r["recipe_id"])) for r in rows("recipes_pos", "product_id")}
        )
        if recipes:
            references["recipes"] = recipes
        if shopping := rows("shopping_list", "product_id"):
            references["shopping_list_entries"] = len(shopping)
        if meals := rows("meal_plan", "product_id"):
            references["meal_plan_days"] = sorted({str(m["day"]) for m in meals})
        children = rows("products", "parent_product_id")
        if children:
            references["child_products"] = [c["name"] for c in children]
        if references and not force:
            return {
                "status": "error",
                "error": f"'{name}' is still used: " + ", ".join(sorted(references)),
                "references": references,
                "suggestion": (
                    "Ask the user. force=True deletes it anyway and removes it from "
                    "these recipes and lists; child products lose their parent"
                ),
            }

        for child in children:
            client.put(f"/api/objects/products/{int(child['id'])}", {"parent_product_id": None})
        try:
            client.delete(f"/api/objects/products/{pid}")
        except GrocyAPIError as exc:
            log.error("Failed to delete product %s: %s", pid, exc)
            return {
                "status": "error",
                "error": f"Grocy refused to delete '{name}': {exc}",
            }
        result: dict[str, Any] = {"status": "success", "deleted": {"id": pid, "name": name}}
        if references:
            result["removed_references"] = references
        return result

    @mcp.tool(annotations=DESTRUCTIVE)
    def merge_products(
        keep_product_name: str = "",
        keep_product_id: int | None = None,
        remove_product_name: str = "",
        remove_product_id: int | None = None,
    ) -> dict[str, Any]:
        """
        Merge a duplicate product into the one to keep and delete the duplicate.

        Stock (with its best-before dates, prices and opened state), the
        stock journal, barcodes, unit conversions, recipe ingredients, meal
        plan and shopping list entries move to the kept product. Its own
        settings (name, units, location, parent, minimum stock) stay as they
        are. Grocy cannot undo a merge, so ask the user first which product
        to keep. Names must match exactly or nearly.

        Refused, with nothing changed, when the two have different stock
        units or different real sizes for a unit (1 jar = 400 g and 500 g),
        when the duplicate has child products or when one of them is inactive.

        Returns:
            status "success" with kept and removed (id and name), or status
            "error" with what to do first.
        """
        products: list[dict[str, Any]] = []
        for label, product_name, product_id in (
            ("keep_product", keep_product_name, keep_product_id),
            ("remove_product", remove_product_name, remove_product_id),
        ):
            resolved = _resolve_product(
                client, product_name, product_id, entity_label=label, required=True
            )
            if not resolved["ok"]:
                return {"status": "error", **resolution_error(resolved)}
            products.append(client.get(f"/api/objects/products/{int(resolved['id'])}"))
        keep, remove = products
        keep_id, remove_id = int(keep["id"]), int(remove["id"])
        unit_names = names_by_id(client.get("/api/objects/quantity_units"))

        def refused(error: str, suggestion: str) -> dict[str, Any]:
            return {"status": "error", "error": error, "suggestion": suggestion}

        if keep_id == remove_id or not (int(keep["active"]) and int(remove["active"])):
            return refused(
                f"'{keep['name']}' and '{remove['name']}' are not two different, active products",
                "Ask the user to activate an inactive one in Grocy first",
            )
        if keep["qu_id_stock"] != remove["qu_id_stock"]:
            return refused(
                f"'{keep['name']}' is stocked in {unit_names.get(keep['qu_id_stock'])}, "
                f"'{remove['name']}' in {unit_names.get(remove['qu_id_stock'])}",
                "Give both the same stock unit first (update_product with qu_stock_name; "
                "that product must have no stock and needs a conversion between the units)",
            )
        children = client.get(
            "/api/objects/products", params={"query[]": f"parent_product_id={remove_id}"}
        )
        if children:
            return refused(
                f"'{remove['name']}' has child products: "
                + ", ".join(sorted(c["name"] for c in children)),
                "Give them another parent first (update_product with parent_product_name)",
            )

        # Grocy refuses to merge products that both convert between the same units,
        # so the duplicate's copies must go. That is safe when its real factors are
        # the kept product's too; a 1:1 placeholder (ADR-057) of the duplicate gives
        # way, one of the kept product must be corrected first.
        factors, placeholders = resolve_conversions(client, keep_id)
        kept_factors = dict.fromkeys(placeholders, 1.0) | factors
        for (_, a, b), factor in sorted(
            conversion_factors(client, remove_id).items(),
            key=lambda item: item[0][2] != keep["qu_id_stock"],  # name these first
        ):
            kept = kept_factors.get((keep_id, a, b), factor)
            if factor >= 1 and not math.isclose(factor, kept):
                return refused(
                    f"1 {unit_names.get(a)} is {kept:g} {unit_names.get(b)} for "
                    f"'{keep['name']}', but {factor:g} for '{remove['name']}'",
                    f"Ask the user which is right and set {unit_names.get(a)} -> "
                    f"{unit_names.get(b)} of the other product with "
                    "create_quantity_unit_conversion(overwrite=True); its recipe amounts "
                    "keep their number of stock units, so check them",
                )
        dropped = [
            c
            for c in client.get(
                "/api/objects/quantity_unit_conversions",
                params={"query[]": f"product_id={remove_id}"},
            )
            if c["from_qu_id"] < c["to_qu_id"]  # Grocy deletes the inverse itself
            and (keep_id, c["from_qu_id"], c["to_qu_id"]) in kept_factors
        ]
        for row in dropped:
            client.delete(f"/api/objects/quantity_unit_conversions/{int(row['id'])}")
        try:
            client.post(f"/api/stock/products/{keep_id}/merge/{remove_id}", {})
        except GrocyAPIError as exc:
            log.error("Failed to merge product %s into %s: %s", remove_id, keep_id, exc)
            for row in dropped:
                client.post(
                    "/api/objects/quantity_unit_conversions",
                    {k: row[k] for k in ("product_id", "from_qu_id", "to_qu_id", "factor")},
                )
            return {"status": "error", "error": f"Grocy refused the merge: {exc}"}
        return {
            "status": "success",
            "kept": {"id": keep_id, "name": keep["name"]},
            "removed": {"id": remove_id, "name": remove["name"]},
        }

    @mcp.tool(annotations=DESTRUCTIVE)
    def create_quantity_unit_conversion(
        factor: float,
        from_unit_name: str = "",
        from_qu_id: int | None = None,
        to_unit_name: str = "",
        to_qu_id: int | None = None,
        product_name: str = "",
        product_id: int | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """
        Create or correct a quantity-unit conversion: 1 from unit = factor to units.

        Units and the product can be given by name or ID; a name and an ID
        for the same entity must agree, and a product name must match
        exactly or nearly. Without a product this creates a
        global conversion. Example: bananas stocked in pieces but sold by
        weight, about 6 per kg: from_unit_name="kg", to_unit_name="piece",
        factor=6, product_name="Bananas".

        If the product (or, without a product, the global table) already
        has a conversion between these units with another factor, nothing
        changes unless overwrite=True; ask the user first. The 1:1
        conversion Grocy creates for a product whose purchase or consume
        unit differs from its stock unit is always replaced. Grocy keeps
        the inverse conversion in step.

        Returns:
            status "success" with Grocy's create response; "updated" with
            the conversion and its previous_factor; "exists" with the
            unchanged conversion and its current factor; or "unchanged"
            when it already has this factor.
        """
        resolved_units: list[int] = []
        for end, unit_name, unit_id in (
            ("from", from_unit_name, from_qu_id),
            ("to", to_unit_name, to_qu_id),
        ):
            resolved = _resolve_unit(client, unit_name, unit_id)
            if not resolved["ok"]:
                return {"status": "error", **resolution_error(resolved)}
            if resolved["id"] is None:
                return {
                    "status": "error",
                    "error": f"Either {end}_unit_name or {end}_qu_id is required",
                }
            resolved_units.append(int(resolved["id"]))
        resolved_product = _resolve_product(client, product_name, product_id)
        if not resolved_product["ok"]:
            return {"status": "error", **resolution_error(resolved_product)}

        try:
            return _upsert_conversion(
                client,
                resolved_units[0],
                resolved_units[1],
                factor,
                int_or_none(resolved_product["id"]),
                overwrite,
            )
        except Exception as exc:
            log.error("Failed to create conversion: %s", exc)
            return {
                "status": "error",
                "error": str(exc),
                "suggestion": "Verify unit IDs and conversion factor",
            }

    @mcp.tool(annotations=DESTRUCTIVE)
    def delete_quantity_unit_conversion(
        from_unit_name: str = "",
        from_qu_id: int | None = None,
        to_unit_name: str = "",
        to_qu_id: int | None = None,
        product_name: str = "",
        product_id: int | None = None,
    ) -> dict[str, Any]:
        """
        Delete a quantity-unit conversion and its inverse.

        Units and the product can be given by name or ID, as in
        create_quantity_unit_conversion. Without a product this deletes a
        global conversion; a product's conversion is only deleted when the
        product is given.

        Returns:
            status "success" with the deleted conversions (both directions),
            or status "error" listing the conversions that exist for the
            product (or the global ones) when none matches.
        """
        resolved_units: list[int] = []
        for end, unit_name, unit_id in (
            ("from", from_unit_name, from_qu_id),
            ("to", to_unit_name, to_qu_id),
        ):
            resolved = _resolve_unit(client, unit_name, unit_id)
            if not resolved["ok"]:
                return {"status": "error", **resolution_error(resolved)}
            if resolved["id"] is None:
                return {
                    "status": "error",
                    "error": f"Either {end}_unit_name or {end}_qu_id is required",
                }
            resolved_units.append(int(resolved["id"]))
        resolved_product = _resolve_product(client, product_name, product_id)
        if not resolved_product["ok"]:
            return {"status": "error", **resolution_error(resolved_product)}
        pid = int_or_none(resolved_product["id"])

        params = {"query[]": f"product_id={pid}"} if pid is not None else None
        rows = [
            c
            for c in client.get("/api/objects/quantity_unit_conversions", params=params)
            if c.get("product_id") == pid
        ]
        unit_names = names_by_id(client.get("/api/objects/quantity_units"))

        def shaped(c: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": int(c["id"]),
                "product_id": c.get("product_id"),
                "from_qu_id": int(c["from_qu_id"]),
                "from_qu_name": unit_names.get(c["from_qu_id"]),
                "to_qu_id": int(c["to_qu_id"]),
                "to_qu_name": unit_names.get(c["to_qu_id"]),
                "factor": c["factor"],
            }

        a, b = resolved_units
        matches = [
            c
            for c in rows
            if {(int(c["from_qu_id"]), int(c["to_qu_id"]))} & {(a, b), (b, a)}
        ]
        if not any(
            (int(c["from_qu_id"]), int(c["to_qu_id"])) == (a, b) for c in matches
        ):
            return {
                "status": "error",
                "error": "No such conversion"
                + (" for this product" if pid is not None else " (global)"),
                "existing_conversions": [shaped(c) for c in rows],
            }
        # Grocy deletes the inverse itself; delete it explicitly only if it remains.
        forward = next(
            c for c in matches if (int(c["from_qu_id"]), int(c["to_qu_id"])) == (a, b)
        )
        client.delete(f"/api/objects/quantity_unit_conversions/{int(forward['id'])}")
        remaining = {
            int(c["id"])
            for c in client.get("/api/objects/quantity_unit_conversions", params=params)
        }
        for c in matches:
            if int(c["id"]) in remaining:
                client.delete(f"/api/objects/quantity_unit_conversions/{int(c['id'])}")
        return {"status": "success", "deleted": [shaped(c) for c in matches]}

    @mcp.tool(annotations=WRITE)
    def add_product_barcode(
        barcode: str,
        product_name: str = "",
        product_id: int | None = None,
        amount: float | None = None,
        unit_name: str = "",
        note: str = "",
        store_name: str | None = None,
    ) -> dict[str, Any]:
        """
        Attach a barcode to a product, or set the package size, note or
        store of a barcode the product already has.

        One product can carry many barcodes: when the variety does not matter
        to the household, give each variety its own barcode on one product
        instead of creating a product per variety. A barcode belongs to at
        most one product. Barcodes are stored trimmed with inner whitespace
        collapsed, and compare that way and ignoring case.

        Args:
            barcode: The barcode text: an EAN/GTIN read from the package, or
                any other code. All-digit codes of 8, 12, 13 or 14 digits must
                pass the GTIN check digit.
            product_name: Product name; it must match exactly or nearly,
                          otherwise the result lists the candidate matches
            product_id: Product ID; if given with product_name, both must name
                the same product
            amount: Package size in unit_name, e.g. 500 for a 500 ml bottle
                when the product is stocked in ml. Scanning the barcode then
                books that amount.
            unit_name: Unit of amount; defaults to the product's stock unit
            note: Brand or variety. Grocy copies it onto stock entries booked
                with this barcode.
            store_name: Store (Grocy shopping location) the barcode belongs
                to; it must exist already. "" clears it, omitted leaves it.

        Returns:
            status "success" with the new barcode (id, barcode, amount, qu_id,
            qu_name, note) and product_id/product_name; status "updated" when
            the product already carries the barcode and amount or note
            changed it; status "unchanged" when the product already carries
            it as given; status "error" when
            the barcode fails the check digit or belongs to another product
            (named in existing_product).
        """
        code = clean_barcode(barcode)
        if not code:
            return {"status": "error", "error": "barcode must not be empty"}
        reason = invalid_gtin_reason(code)
        if reason:
            return {"status": "error", "error": reason}

        resolved_product = _resolve_product(
            client, product_name, product_id, required=True
        )
        if not resolved_product["ok"]:
            return {"status": "error", **resolution_error(resolved_product)}
        product = client.get(f"/api/objects/products/{int(resolved_product['id'])}")
        unit_names = names_by_id(client.get("/api/objects/quantity_units"))

        resolved_unit = _resolve_unit(client, unit_name, None)
        if not resolved_unit["ok"]:
            return {"status": "error", **resolution_error(resolved_unit)}
        qu_id = int(resolved_unit["id"] or product["qu_id_stock"])

        stores = client.get("/api/objects/shopping_locations")
        store_names = names_by_id(stores)
        store_id: int | None = None
        if store_name:
            store = find_store(client, store_name)
            if store is None:
                return {
                    "status": "error",
                    "error": f"Store '{store_name.strip()}' not found",
                    "suggestions": sorted(str(s["name"]) for s in stores),
                }
            store_id = int(store["id"])

        existing = find_barcode(client, code)
        if existing is not None:
            owner_id = int(existing["product_id"])
            if owner_id == int(product["id"]):
                changes: dict[str, Any] = {}
                if amount is not None and (
                    existing.get("amount") is None
                    or float(existing["amount"]) != amount
                    or int(existing.get("qu_id") or 0) != qu_id
                ):
                    changes.update(amount=amount, qu_id=qu_id)
                if note and note != existing.get("note"):
                    changes["note"] = note
                if store_name is not None and existing.get("shopping_location_id") != store_id:
                    changes["shopping_location_id"] = store_id
                if changes:
                    try:
                        client.put(f"/api/objects/product_barcodes/{int(existing['id'])}", changes)
                    except Exception as exc:
                        log.error("Failed to update barcode '%s': %s", code, exc)
                        return {"status": "error", "error": str(exc)}
                    return {
                        "status": "updated",
                        "product_id": owner_id,
                        "product_name": product["name"],
                        "barcode": shape_barcode({**existing, **changes}, unit_names, store_names),
                    }
                return {
                    "status": "unchanged",
                    "message": f"Product '{product['name']}' already has barcode '{existing['barcode']}'",
                    "product_id": owner_id,
                    "product_name": product["name"],
                    "barcode": shape_barcode(existing, unit_names, store_names),
                }
            owner = client.get(f"/api/objects/products/{owner_id}")
            return {
                "status": "error",
                "error": f"Barcode '{existing['barcode']}' already belongs to product '{owner['name']}' (ID {owner_id})",
                "existing_product": {"id": owner_id, "name": owner["name"]},
                "suggestion": (
                    "Use that product, or if it is a duplicate of this one, ask "
                    "the user which to keep and merge them (merge_products)"
                ),
            }

        payload: dict[str, Any] = {
            "product_id": int(product["id"]),
            "barcode": code,
            "qu_id": qu_id,
        }
        if amount is not None:
            payload["amount"] = amount
        if note:
            payload["note"] = note
        if store_id is not None:
            payload["shopping_location_id"] = store_id
        try:
            created = client.post("/api/objects/product_barcodes", payload)
        except Exception as exc:
            log.error("Failed to add barcode '%s': %s", code, exc)
            return {"status": "error", "error": str(exc)}
        row = {"id": int(created["created_object_id"]), **payload}
        return {
            "status": "success",
            "product_id": int(product["id"]),
            "product_name": product["name"],
            "barcode": shape_barcode(row, unit_names, store_names),
        }

    @mcp.tool(annotations=DESTRUCTIVE)
    def remove_product_barcode(barcode: str) -> dict[str, Any]:
        """
        Remove a barcode from the product that carries it.

        The barcode is matched trimmed, with whitespace collapsed and
        ignoring case. The product and its stock stay.

        Returns:
            status "success" with the removed barcode and the product_id and
            product_name it belonged to, or status "error" when no product
            carries the barcode.
        """
        existing = find_barcode(client, barcode)
        if existing is None:
            return {
                "status": "error",
                "error": f"No product has barcode '{clean_barcode(barcode)}'",
            }
        client.delete(f"/api/objects/product_barcodes/{int(existing['id'])}")
        product = client.get(f"/api/objects/products/{int(existing['product_id'])}")
        return {
            "status": "success",
            "removed": existing["barcode"],
            "product_id": int(existing["product_id"]),
            "product_name": product["name"],
        }
