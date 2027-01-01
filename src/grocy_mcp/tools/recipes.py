"""
Recipe tools for Grocy MCP server.

Browse recipes, check which can be cooked with current stock, and support
recipe authoring/import workflows.
"""

from __future__ import annotations

import base64
import io
import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Any

import httpx
from PIL import Image

from ..utils.annotations import DESTRUCTIVE, READ_ONLY, WRITE
from ..utils.resolve import (
    resolution_error,
    resolve_by_name,
    resolve_name_and_id,
)
from ..utils.shape import names_by_id, shape_response
from ..utils.units import Factors, conversion_factors, convert, to_stock_unit

_RECIPE_KEEP = {
    "id",
    "name",
    "base_servings",
    "desired_servings",
    "picture_file_name",
}

_INGREDIENT_KEEP = {
    "id",
    "product_id",
    "amount",
    "qu_id",
    "note",
    "ingredient_group",
    "variable_amount",
}

_FULFILLMENT_KEEP = {
    "recipe_id",
    "need_fulfilled",
    "need_fulfilled_with_shopping_list",
    "missing_products_count",
    "costs",
    "costs_per_serving",
    "calories",
    "due_score",
    "product_names_comma_separated",
}

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")

_UNIT_ALIASES = {
    "g": "g",
    "gram": "g",
    "grams": "g",
    "kg": "kg",
    "ml": "ml",
    "l": "l",
    "tbsp": "tbsp",
    "tsp": "tsp",
    "el": "tbsp",
    "tl": "tsp",
    "pcs": "piece",
    "piece": "piece",
    "st": "piece",
    "stk": "piece",
}


def user_recipes(client: GrocyClient) -> list[dict[str, Any]]:
    """Recipes of type "normal"; Grocy's internal meal plan recipes are left out."""
    return client.get("/api/objects/recipes", params={"query[]": "type=normal"})


def resolve_recipe(
    client: GrocyClient,
    recipe_id: int | None,
    recipe_name: str,
    *,
    required: bool = True,
) -> dict[str, Any]:
    return resolve_name_and_id(
        recipe_name,
        recipe_id,
        lambda name: resolve_by_name(
            user_recipes(client), name, entity_label="recipe"
        ),
        entity_label="recipe",
        required=required,
    )


def named_amounts(client: GrocyClient, amounts: dict[int, float]) -> list[dict[str, Any]]:
    """Turn {product_id: amount in the stock unit} into rows with product and unit name."""
    if not amounts:
        return []
    products = {p["id"]: p for p in client.get("/api/objects/products")}
    unit_names = names_by_id(client.get("/api/objects/quantity_units"))
    return [
        {
            "product_id": product_id,
            "product_name": products[product_id]["name"],
            "amount": round(amount, 6),
            "unit_name": unit_names.get(products[product_id]["qu_id_stock"]),
        }
        for product_id, amount in amounts.items()
    ]


def _match_product(client: GrocyClient, product_name: str) -> dict[str, Any]:
    """Match an ingredient's product name to a Grocy product.

    Only a confident match (the exact name, or a near-identical spelling)
    resolves. A partial match such as "chicken" for "Chicken stock" returns
    ok False with the candidate matches, so the caller chooses.
    """
    resolved = resolve_by_name(
        client.get("/api/objects/products"), product_name, entity_label="product"
    )
    if resolved["ok"] and resolved["confidence"] != "high":
        return {
            **resolved,
            "ok": False,
            "id": None,
            "name": None,
            "error": f"No confident product match for '{product_name}'",
            "suggestion": (
                "Choose one of the matches and pass its product_id, "
                "or create the product first"
            ),
        }
    return resolved


def _resolve_product(
    client: GrocyClient, product_id: int | None, product_name: str
) -> dict[str, Any]:
    return resolve_name_and_id(
        product_name,
        product_id,
        lambda name: _match_product(client, name),
        entity_label="product",
        required=True,
    )


def _resolve_unit_id(
    client: GrocyClient, qu_id: int | None, unit_name: str
) -> dict[str, Any]:
    return resolve_name_and_id(
        unit_name,
        qu_id,
        lambda name: _resolve_unit_name(client, name),
        entity_label="quantity unit",
    )


def _resolve_unit_name(client: GrocyClient, unit_name: str) -> dict[str, Any]:
    units = client.get("/api/objects/quantity_units")
    normalized = _UNIT_ALIASES.get(unit_name.strip().lower(), unit_name.strip().lower())

    exact = []
    for unit in units:
        name = str(unit.get("name", "")).strip().lower()
        plural = str(unit.get("name_plural", "")).strip().lower()
        if normalized in {name, plural}:
            exact.append(unit)

    if len(exact) == 1:
        return {"ok": True, "id": int(exact[0]["id"]), "name": exact[0].get("name")}

    return resolve_by_name(units, normalized, entity_label="quantity unit")


def _ingredient_amount(
    client: GrocyClient, product_id: int, amount: float, qu_id: int | None
) -> dict[str, Any]:
    """Convert an ingredient amount in qu_id (default: stock unit) to the stock unit.

    Grocy stores recipe ingredient amounts in the product's stock unit; qu_id
    is only the unit the ingredient is shown in.
    """
    product = client.get(f"/api/objects/products/{product_id}")
    converted = to_stock_unit(
        client, product, amount, int(qu_id or product["qu_id_stock"])
    )
    return {**converted, "product": product}


def _ingredient_result(
    client: GrocyClient, ingredient_id: int, converted: dict[str, Any]
) -> dict[str, Any]:
    product = converted["product"]
    stock_unit = client.get(f"/api/objects/quantity_units/{converted['stock_qu_id']}")
    return {
        "status": "success",
        "ingredient_id": ingredient_id,
        "product_id": int(product["id"]),
        "product_name": product.get("name"),
        "stock_amount": converted["stock_amount"],
        "stock_unit_name": stock_unit.get("name"),
    }


def _show_in_ingredient_unit(
    ingredient: dict[str, Any],
    position: dict[str, Any],
    product: dict[str, Any],
    factors: Factors,
) -> None:
    """Turn the stored stock amount into the amount in the ingredient's unit.

    Adds stock_amount and stock_qu_id when the units differ. Without a
    conversion the stored unit and amount stay (Grocy counts them 1:1 in the
    stock unit) and no_conversion is set. With "only check a single unit in
    stock", Grocy keeps the amount as entered and never deducts it, so the
    amount stays as is and stock_amount is 0.
    """
    if position.get("only_check_single_unit_in_stock"):
        ingredient["stock_amount"] = 0
        return
    stock_qu_id = product.get("qu_id_stock")
    qu_id = ingredient.get("qu_id")
    if stock_qu_id is None or qu_id is None or int(qu_id) == int(stock_qu_id):
        return
    stock_amount = float(ingredient.get("amount") or 0)
    amount = convert(
        factors, int(product["id"]), stock_amount, int(stock_qu_id), int(qu_id)
    )
    if amount is None:
        ingredient["stock_amount"] = stock_amount
        ingredient["stock_qu_id"] = stock_qu_id
        ingredient["no_conversion"] = True
        return
    ingredient["amount"] = round(amount, 4)
    ingredient["stock_amount"] = stock_amount
    ingredient["stock_qu_id"] = stock_qu_id


def _add_single_ingredient(
    client: GrocyClient,
    recipe_id: int,
    amount: float,
    product_id: int | None = None,
    product_name: str = "",
    qu_id: int | None = None,
    unit_name: str = "",
    ingredient_group: str = "",
    note: str = "",
    optional: bool = False,
) -> dict[str, Any]:
    if amount <= 0:
        return {"status": "error", "error": "amount must be greater than 0"}

    if product_id is None and not product_name:
        return {
            "status": "error",
            "error": "Either product_id or product_name is required",
        }

    resolved_product = _resolve_product(client, product_id, product_name)
    if not resolved_product["ok"]:
        return {"status": "error", **resolution_error(resolved_product)}

    resolved_unit = _resolve_unit_id(client, qu_id, unit_name)
    if not resolved_unit["ok"]:
        return {"status": "error", **resolution_error(resolved_unit)}

    converted = _ingredient_amount(
        client, int(resolved_product["id"]), amount, resolved_unit["id"]
    )
    if not converted["ok"]:
        converted.pop("product")
        return {"status": "error", **converted}

    payload: dict[str, Any] = {
        "recipe_id": recipe_id,
        "product_id": int(resolved_product["id"]),
        "amount": converted["stock_amount"],
        "qu_id": int(resolved_unit["id"] or converted["stock_qu_id"]),
    }
    if ingredient_group:
        payload["ingredient_group"] = ingredient_group
    if note:
        payload["note"] = note
    if optional:
        payload["not_check_stock_fulfillment"] = 1

    try:
        created = client.post("/api/objects/recipes_pos", payload)
    except Exception as exc:
        log.error("Failed to add recipe ingredient: %s", exc)
        return {"status": "error", "error": str(exc)}
    return _ingredient_result(client, int(created["created_object_id"]), converted)


def _add_ingredients(
    client: GrocyClient, recipe_id: int, ingredients: list[dict[str, Any]]
) -> dict[str, Any]:
    """Add ingredient positions one by one and report the result of each."""
    results = []
    succeeded = 0

    for ingredient in ingredients:
        if not isinstance(ingredient, dict):
            results.append(
                {
                    "status": "error",
                    "ingredient": ingredient,
                    "error": "Ingredient entries must be objects",
                }
            )
            continue

        qu_id = ingredient.get("qu_id")
        if isinstance(qu_id, str):
            try:
                qu_id = int(qu_id)
            except ValueError:
                qu_id = None

        result = _add_single_ingredient(
            client,
            recipe_id,
            amount=float(ingredient.get("amount", 0)),
            product_id=ingredient.get("product_id"),
            product_name=str(ingredient.get("product_name", "")),
            qu_id=qu_id,
            unit_name=str(ingredient.get("unit_name", "")),
            ingredient_group=str(
                ingredient.get("ingredient_group") or ingredient.get("group") or ""
            ),
            note=str(ingredient.get("note", "")),
            optional=bool(ingredient.get("optional", False)),
        )
        results.append({"ingredient": ingredient, **result})
        if result.get("status") == "success":
            succeeded += 1

    failed = len(ingredients) - succeeded
    return {
        "status": "success" if failed == 0 else "partial_success",
        "recipe_id": recipe_id,
        "total": len(ingredients),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }


def _download_image(url: str) -> bytes:
    headers = {"User-Agent": "grocy-mcp/0.1 (+https://github.com/rabefabi/grocy-mcp)"}
    response = httpx.get(url, headers=headers, timeout=20)
    response.raise_for_status()
    return response.content


def _compress_to_jpeg(image_bytes: bytes, max_size: int = 500_000) -> bytes:
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    quality = 90
    while quality >= 55:
        output = io.BytesIO()
        img.save(output, format="JPEG", quality=quality, optimize=True)
        data = output.getvalue()
        if len(data) <= max_size:
            return data
        quality -= 10

    output = io.BytesIO()
    img.save(output, format="JPEG", quality=50, optimize=True)
    return output.getvalue()


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register recipe tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_recipes(
        query: str = "", details: bool = False, recipe_id: int | None = None
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """
        Search or list recipes by name.

        Args:
            query: Search term to filter recipes by name (case-insensitive).
                   Leave empty to list all recipes.
            details: Also return each recipe's ingredients. Narrow the query
                     first; details for every recipe make a large response.
            recipe_id: Only this recipe, always with details; an empty list
                       when there is none with this ID.

        Returns:
            List of recipes with id, name, base_servings, desired_servings
            and picture_file_name. With details, each recipe also carries
            description (the instructions, HTML) and ingredients: id,
            product_id, product_name, amount and qu_id/unit_name (the
            ingredient's unit), note, ingredient_group, variable_amount and
            optional (true: not checked against stock). When the
            ingredient's unit is not the product's stock unit, also
            stock_amount and stock_unit_name, the amount Grocy deducts.
            stock_amount 0: Grocy only checks that some is in stock and
            deducts nothing. Without a conversion between the two units the
            ingredient keeps its stored unit and carries a warning, and the
            recipe unit_warnings (their count).
        """
        recipes = user_recipes(client)
        if query:
            query_lower = query.lower()
            recipes = [
                r for r in recipes if query_lower in str(r.get("name", "")).lower()
            ]
        if recipe_id is not None:
            details = True
            recipes = [r for r in recipes if r["id"] == recipe_id]
        if not details:
            return shape_response(recipes, _RECIPE_KEEP)
        shaped = shape_response(recipes, _RECIPE_KEEP | {"description"})
        if not shaped:
            return shaped

        by_recipe: dict[Any, list[dict[str, Any]]] = {r["id"]: [] for r in shaped}
        products = {p["id"]: p for p in client.get("/api/objects/products")}
        unit_names = names_by_id(client.get("/api/objects/quantity_units"))
        factors = conversion_factors(client)
        for position in client.get("/api/objects/recipes_pos"):
            ingredients = by_recipe.get(position.get("recipe_id"))
            if ingredients is None:
                continue
            ingredient = shape_response(position, _INGREDIENT_KEEP)
            product = products.get(ingredient.get("product_id"), {})
            ingredient["product_name"] = product.get("name")
            ingredient["optional"] = bool(position.get("not_check_stock_fulfillment"))
            _show_in_ingredient_unit(ingredient, position, product, factors)
            ingredient["unit_name"] = unit_names.get(ingredient.get("qu_id"))
            if "stock_qu_id" in ingredient:
                ingredient["stock_unit_name"] = unit_names.get(
                    ingredient.pop("stock_qu_id")
                )
            if ingredient.pop("no_conversion", False):
                ingredient["warning"] = (
                    f"No conversion {ingredient['unit_name']} → "
                    f"{ingredient['stock_unit_name']} for {ingredient['product_name']}; "
                    "Grocy counts the amount 1:1 in the stock unit. Fix it with "
                    "create_quantity_unit_conversion."
                )
            ingredients.append(ingredient)
        for recipe in shaped:
            recipe["ingredients"] = by_recipe[recipe["id"]]
            unit_warnings = sum("warning" in i for i in recipe["ingredients"])
            if unit_warnings:
                recipe["unit_warnings"] = unit_warnings
        return shaped

    @mcp.tool(annotations=READ_ONLY)
    def get_recipes_fulfillment(
        recipe_id: int | None = None,
        recipe_name: str = "",
        include_unfulfillable: bool = False,
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """
        Check which recipes can be cooked with the current stock.

        Without a recipe: the recipes whose ingredients are all in stock
        (recipes without ingredients do not count), or all recipes with
        include_unfulfillable. With a recipe (by name or
        ID): a one-element list for that recipe, also when it cannot be
        cooked, so you see what is missing.

        Args:
            recipe_id: Recipe ID; if given with recipe_name, both must name
                       the same recipe
            recipe_name: Recipe name
            include_unfulfillable: Also list recipes that cannot be cooked;
                                   ignored when a recipe is given

        Returns:
            List of entries with recipe_id, recipe_name, ingredient_count
            (including those of nested recipes), need_fulfilled,
            need_fulfilled_with_shopping_list, missing_products_count, costs,
            costs_per_serving, calories, due_score,
            product_names_comma_separated (all ingredients, missing or not)
            and missing: the ingredients not in stock in the needed amount,
            each with product_id, product_name, missing_amount and unit_name
            (the product's stock unit). Optional ingredients are never
            missing. A recipe with ingredient_count 0 is a placeholder: Grocy
            reports it as fulfilled, but there is nothing to cook.
        """
        resolved = resolve_recipe(client, recipe_id, recipe_name, required=False)
        if not resolved["ok"]:
            return {"status": "error", **resolution_error(resolved)}

        recipe_names = names_by_id(user_recipes(client))
        if resolved["id"] is not None:
            entries = [client.get(f"/api/recipes/{int(resolved['id'])}/fulfillment")]
        else:
            entries = [
                e
                for e in client.get("/api/recipes/fulfillment")
                if e.get("recipe_id") in recipe_names
            ]

        counts: dict[Any, int] = {}
        missing: dict[Any, list[dict[str, Any]]] = {}
        stock_units: dict[Any, Any] = {}
        unit_names: dict[Any, str | None] = {}
        for position in client.get("/api/objects/recipes_pos_resolved"):
            recipe = position.get("recipe_id")
            counts[recipe] = counts.get(recipe, 0) + 1
            if not position.get("missing_amount"):
                continue
            if not stock_units:
                stock_units = {
                    p["id"]: p.get("qu_id_stock")
                    for p in client.get("/api/objects/products")
                }
                unit_names = names_by_id(client.get("/api/objects/quantity_units"))
            missing.setdefault(recipe, []).append(
                {
                    "product_id": position.get("product_id"),
                    "product_name": position.get("product_name"),
                    "missing_amount": position.get("missing_amount"),
                    "unit_name": unit_names.get(
                        stock_units.get(position.get("product_id"))
                    ),
                }
            )

        shaped = shape_response(entries, _FULFILLMENT_KEEP)
        for entry in shaped:
            entry["recipe_name"] = recipe_names.get(entry.get("recipe_id"))
            entry["ingredient_count"] = counts.get(entry.get("recipe_id"), 0)
            entry["missing"] = missing.get(entry.get("recipe_id"), [])
        if resolved["id"] is None and not include_unfulfillable:
            shaped = [
                e
                for e in shaped
                if e.get("need_fulfilled") == 1 and e["ingredient_count"] > 0
            ]
        return shaped

    @mcp.tool(annotations=WRITE)
    def consume_recipe(
        recipe_id: int | None = None, recipe_name: str = ""
    ) -> dict[str, Any]:
        """
        Mark a recipe as cooked and deduct its ingredients from stock.

        Grocy always books the servings set in the recipe (desired_servings
        in get_recipes). If the user cooked another number, book each
        ingredient with consume_product instead, scaled to that number.

        Returns:
            status "success" with recipe_id, recipe_name, servings (the
            number booked) and consumed: one entry per product taken from
            stock with product_id, product_name, amount and unit_name (the
            stock unit). Grocy takes only what is in stock, so a missing
            ingredient is absent or has less. A warning instead of consumed
            means: booked, but what was taken could not be read.
        """
        resolved = resolve_recipe(client, recipe_id, recipe_name)
        if not resolved["ok"]:
            return {
                "status": "error",
                "error": resolved["error"],
                "matches": resolved.get("matches", []),
                "suggestion": resolved.get("suggestion"),
            }

        recipe_id = int(resolved["id"])
        try:
            recipe = client.get(f"/api/objects/recipes/{recipe_id}")
            last = client.get(
                "/api/objects/stock_log", params={"order": "id:desc", "limit": 1}
            )
            client.post(f"/api/recipes/{recipe_id}/consume", {})
        except Exception as exc:
            log.error("Failed to consume recipe: %s", exc)
            return {"status": "error", "error": str(exc)}

        result = {
            "status": "success",
            "recipe_id": recipe_id,
            "recipe_name": recipe["name"],
            "servings": recipe["desired_servings"],
        }
        # Grocy answers with nothing; its journal has what this call booked.
        consumed: dict[int, float] = defaultdict(float)
        try:
            for row in client.get(
                "/api/objects/stock_log",
                params={
                    "query[]": [
                        f"recipe_id={recipe_id}",
                        f"id>{last[0]['id'] if last else 0}",
                    ]
                },
            ):
                consumed[row["product_id"]] -= float(row["amount"])
            return {**result, "consumed": named_amounts(client, consumed)}
        except httpx.HTTPError as exc:
            # The booking stands; after an error the caller would book again.
            warning = f"Booked, do not repeat. What was consumed is not readable: {exc}"
            return {**result, "warning": warning}

    @mcp.tool(annotations=WRITE)
    def create_recipe(
        name: str,
        description: str = "",
        servings: int = 4,
        picture_file_name: str = "",
        ingredients: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        Create a new recipe together with its ingredients.

        Args:
            name: Recipe name
            description: Instructions; supports HTML
            servings: Number of servings the amounts are for
            picture_file_name: File name of an already uploaded picture
            ingredients: Ingredient objects with amount, product_name or
                product_id, and optionally unit_name or qu_id (default: the
                product's stock unit), ingredient_group, note and optional
                (true: not checked against stock, e.g. a garnish). A
                product name must match an existing product exactly or
                nearly; otherwise that ingredient is not added and its
                result lists the candidate matches. The amount is
                converted to the product's stock unit; a unit without a
                conversion to it is an error listing valid_units.

        Returns:
            status ("success", or "partial_success" when an ingredient
            failed), recipe_id, recipe, and total, succeeded, failed and
            results (one per ingredient) as add_recipe_ingredients returns
            them. The recipe is created even when ingredients fail.
        """
        if not name.strip():
            return {"status": "error", "error": "Recipe name is required"}

        payload: dict[str, Any] = {
            "name": name.strip(),
            "description": description,
            "base_servings": servings,
            "desired_servings": servings,
        }
        if picture_file_name:
            payload["picture_file_name"] = picture_file_name

        try:
            created = client.post("/api/objects/recipes", payload)
            recipe_id = int(created.get("created_object_id", 0))
        except Exception as exc:
            log.error("Failed to create recipe '%s': %s", name, exc)
            return {"status": "error", "error": str(exc)}

        return {
            **_add_ingredients(client, recipe_id, ingredients or []),
            "recipe": {"id": recipe_id, **created},
        }

    @mcp.tool(annotations=DESTRUCTIVE)
    def update_recipe(
        recipe_id: int | None = None,
        recipe_name: str = "",
        name: str | None = None,
        description: str | None = None,
        servings: int | None = None,
    ) -> dict[str, Any]:
        """Update existing recipe metadata without changing ingredients."""
        resolved = resolve_recipe(client, recipe_id, recipe_name)
        if not resolved["ok"]:
            return {
                "status": "error",
                "error": resolved["error"],
                "matches": resolved.get("matches", []),
                "suggestion": resolved.get("suggestion"),
            }

        payload: dict[str, Any] = {}
        updated_fields: list[str] = []

        if name is not None:
            if not name.strip():
                return {"status": "error", "error": "name cannot be empty"}
            payload["name"] = name.strip()
            updated_fields.append("name")

        if description is not None:
            payload["description"] = description
            updated_fields.append("description")

        if servings is not None:
            if servings <= 0:
                return {"status": "error", "error": "servings must be greater than 0"}
            payload["base_servings"] = int(servings)
            payload["desired_servings"] = int(servings)
            updated_fields.extend(["base_servings", "desired_servings"])

        if not payload:
            return {
                "status": "error",
                "error": "No fields to update",
                "suggestion": "Provide name, description, or servings",
            }

        try:
            updated = client.put(f"/api/objects/recipes/{int(resolved['id'])}", payload)
            return {
                "status": "success",
                "recipe_id": int(resolved["id"]),
                "updated_fields": updated_fields,
                "recipe": updated,
            }
        except Exception as exc:
            log.error("Failed to update recipe %s: %s", resolved["id"], exc)
            return {
                "status": "error",
                "error": str(exc),
                "suggestion": "Verify recipe_id and updatable fields",
            }

    @mcp.tool(annotations=WRITE)
    def add_recipe_ingredients(
        recipe_id: int,
        ingredients: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        Add ingredients to an existing recipe; pass a list, also for one item.

        Each ingredient takes the fields create_recipe describes. Returns
        status, recipe_id, total, succeeded, failed and results, one per
        ingredient: the input as ingredient, status, and on success
        ingredient_id, product_id, product_name, stock_amount and
        stock_unit_name (the amount converted to the product's stock unit).
        """
        return _add_ingredients(client, recipe_id, ingredients)

    @mcp.tool(annotations=DESTRUCTIVE)
    def update_recipe_ingredient(
        ingredient_id: int,
        product_name: str = "",
        product_id: int | None = None,
        amount: float | None = None,
        unit_name: str = "",
        qu_id: int | None = None,
        note: str | None = None,
        ingredient_group: str | None = None,
        optional: bool | None = None,
    ) -> dict[str, Any]:
        """
        Change one ingredient of a recipe; fields left out stay as they are.

        Args:
            ingredient_id: The ingredient's id from get_recipes(details=True)
            product_name: Replace the ingredient's product with this one;
                          it must match exactly or nearly. Without amount,
                          the current amount and unit stay (200 g butter
                          becomes 200 g margarine)
            product_id: New product by ID
            amount: New amount, in the given unit or else the ingredient's
                    current unit; converted to the product's stock unit
            unit_name: New unit by name (or qu_id). Without amount, the
                       quantity stays and is shown in the new unit;
                       together with a new product, amount is required
            qu_id: New unit by ID
            note: New note; "" clears it
            ingredient_group: New group; "" clears it
            optional: true: not checked against stock

        Returns:
            status, ingredient_id, product_id, product_name, stock_amount,
            stock_unit_name and updated_fields; an error with valid_units
            when the unit has no conversion to the (new) product's stock
            unit, or with matches when the product name is ambiguous.
        """
        try:
            position = client.get(f"/api/objects/recipes_pos/{ingredient_id}")
        except Exception as exc:
            return {"status": "error", "error": f"Ingredient {ingredient_id}: {exc}"}

        payload: dict[str, Any] = {}
        old_product_id = int(position["product_id"])
        if product_name or product_id is not None:
            resolved_product = _resolve_product(client, product_id, product_name)
            if not resolved_product["ok"]:
                return {"status": "error", **resolution_error(resolved_product)}
            payload["product_id"] = int(resolved_product["id"])
        new_product_id = payload.get("product_id", old_product_id)
        resolved_unit = {"id": None}
        if unit_name or qu_id is not None:
            resolved_unit = _resolve_unit_id(client, qu_id, unit_name)
            if not resolved_unit["ok"]:
                return {"status": "error", **resolution_error(resolved_unit)}
            payload["qu_id"] = int(resolved_unit["id"])
        if amount is not None and amount <= 0:
            return {"status": "error", "error": "amount must be greater than 0"}

        if amount is None and new_product_id != old_product_id:
            # The stored amount is in the old product's stock unit, except with
            # "only check a single unit in stock", which keeps it as entered.
            as_entered = bool(position.get("only_check_single_unit_in_stock"))
            if not as_entered:
                old_product = client.get(f"/api/objects/products/{old_product_id}")
                amount = convert(
                    conversion_factors(client, old_product_id),
                    old_product_id,
                    float(position.get("amount") or 0),
                    int(old_product["qu_id_stock"]),
                    int(position["qu_id"]),
                )
            if "qu_id" in payload or (amount is None and not as_entered):
                return {
                    "status": "error",
                    "error": "The current amount cannot be kept for the new product",
                    "suggestion": "Pass amount and unit_name along with the product",
                }
            if amount is not None:
                # 250.00000000001 g would count as missing with 250 g in stock.
                amount = round(amount, 8)
        if amount is None and "qu_id" not in payload:
            product = client.get(f"/api/objects/products/{new_product_id}")
            converted = {
                "product": product,
                "stock_amount": float(position.get("amount") or 0),
                "stock_qu_id": int(product["qu_id_stock"]),
            }
        else:
            # Converting the new amount (or 1 of a new unit) checks the unit.
            converted = _ingredient_amount(
                client,
                new_product_id,
                amount if amount is not None else 1,
                resolved_unit["id"] or position.get("qu_id"),
            )
            if not converted["ok"]:
                converted.pop("product")
                return {"status": "error", **converted}
            if amount is None:
                converted["stock_amount"] = float(position.get("amount") or 0)
            else:
                payload["amount"] = converted["stock_amount"]
        if note is not None:
            payload["note"] = note
        if ingredient_group is not None:
            payload["ingredient_group"] = ingredient_group
        if optional is not None:
            payload["not_check_stock_fulfillment"] = int(optional)
        if not payload:
            return {
                "status": "error",
                "error": "No fields to update",
                "suggestion": (
                    "Provide product_name, amount, unit_name, note, "
                    "ingredient_group or optional"
                ),
            }

        try:
            client.put(f"/api/objects/recipes_pos/{ingredient_id}", payload)
        except Exception as exc:
            log.error("Failed to update recipe ingredient %s: %s", ingredient_id, exc)
            return {"status": "error", "error": str(exc)}
        return {
            **_ingredient_result(client, ingredient_id, converted),
            "updated_fields": sorted(
                "optional" if f == "not_check_stock_fulfillment" else f
                for f in payload
            ),
        }

    @mcp.tool(annotations=DESTRUCTIVE)
    def remove_recipe_ingredient(ingredient_id: int) -> dict[str, Any]:
        """
        Remove one ingredient from its recipe.

        Args:
            ingredient_id: The ingredient's id from get_recipes(details=True)

        Returns:
            status, and the removed ingredient's ingredient_id, recipe_id
            and product_id.
        """
        try:
            position = client.get(f"/api/objects/recipes_pos/{ingredient_id}")
            client.delete(f"/api/objects/recipes_pos/{ingredient_id}")
        except Exception as exc:
            return {"status": "error", "error": f"Ingredient {ingredient_id}: {exc}"}
        return {
            "status": "success",
            "ingredient_id": ingredient_id,
            "recipe_id": position.get("recipe_id"),
            "product_id": position.get("product_id"),
        }

    @mcp.tool(annotations=DESTRUCTIVE)
    def upload_recipe_image(
        recipe_id: int, image_url: str = "", image_data: str = ""
    ) -> dict[str, Any]:
        """Upload a recipe image from URL or base64 data and attach it to a recipe."""
        if not image_url and not image_data:
            return {
                "status": "error",
                "error": "Provide either image_url or image_data",
            }

        try:
            raw = (
                _download_image(image_url)
                if image_url
                else base64.b64decode(image_data)
            )
            compressed = _compress_to_jpeg(raw)
            filename = f"recipe_{recipe_id}.jpg"
            encoded = base64.b64encode(filename.encode()).decode()

            client.put_bytes(
                f"/api/files/recipepictures/{encoded}",
                compressed,
                content_type="application/octet-stream",
            )
            updated = client.put(
                f"/api/objects/recipes/{recipe_id}", {"picture_file_name": filename}
            )

            return {
                "status": "success",
                "filename": filename,
                "size_bytes": len(compressed),
                "recipe": updated,
            }
        except Exception as exc:
            log.error("Failed to upload recipe image for recipe %s: %s", recipe_id, exc)
            return {
                "status": "error",
                "error": str(exc),
                "suggestion": (
                    "Check the recipe ID; for image_url, check the URL serves an image"
                ),
            }
