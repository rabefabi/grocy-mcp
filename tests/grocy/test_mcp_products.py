"""Purchase-to-stock factor on create_product, conversion upsert, get_products paging."""

from __future__ import annotations

from typing import Any

import pytest


def _unit_ids(api_get) -> dict[str, int]:
    # Names resolve by their exact spelling first ("pack", not "Pack").
    units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
    if not {"g", "pack"} <= set(units):
        pytest.skip("Units 'g' and 'pack' required; seed data required")
    return units


def _conversions(api_get, product_id: int) -> set[tuple[int, int, float]]:
    rows = api_get(
        "/api/objects/quantity_unit_conversions",
        params={"query[]": f"product_id={product_id}"},
    )
    return {(r["from_qu_id"], r["to_qu_id"], round(float(r["factor"]), 6)) for r in rows}


@pytest.mark.asyncio
async def test_create_product_sets_purchase_to_stock_factor(
    call_tool, api_get, api_delete, name_factory
):
    units = _unit_ids(api_get)
    created_ids: list[int] = []
    try:
        result = await call_tool(
            "create_product",
            name=name_factory("Frozen fries"),
            qu_stock_name="g",
            qu_purchase_name="pack",
            purchase_to_stock_factor=750,
        )
        assert result["status"] == "success", result
        assert "warnings" not in result
        product_id = int(result["product"]["created_object_id"])
        created_ids.append(product_id)
        # Grocy keeps the inverse conversion in step.
        assert _conversions(api_get, product_id) == {
            (units["pack"], units["g"], 750),
            (units["g"], units["pack"], round(1 / 750, 6)),
        }

        # Without the factor Grocy silently creates 1 pack = 1 g: say so.
        result = await call_tool(
            "create_product",
            name=name_factory("Frozen peas"),
            qu_stock_name="g",
            qu_purchase_name="pack",
        )
        assert result["status"] == "success", result
        created_ids.append(int(result["product"]["created_object_id"]))
        assert len(result["warnings"]) == 1, result
        assert "1 pack = 1 g" in result["warnings"][0].lower()
        assert "purchase_to_stock_factor" in result["warnings"][0]

        same_unit = await call_tool(
            "create_product",
            name=name_factory("Loose flour"),
            qu_stock_name="g",
            purchase_to_stock_factor=1000,
        )
        assert same_unit["status"] == "error", same_unit
        assert "purchase_to_stock_factor" in same_unit["error"]
    finally:
        for product_id in created_ids:
            api_delete(f"/api/objects/products/{product_id}")


@pytest.mark.asyncio
async def test_create_conversion_updates_existing_one(
    call_tool, api_get, api_post, api_delete, default_location_id, name_factory
):
    units = _unit_ids(api_get)
    created = api_post(
        "/api/objects/products",
        {
            "name": name_factory("Oat flakes"),
            "qu_id_stock": units["g"],
            "qu_id_purchase": units["pack"],
            "qu_id_consume": units["g"],
            "location_id": default_location_id,
        },
    )
    product_id = int(created["created_object_id"])
    try:
        # Grocy created 1 pack = 1 g; correcting it updates that conversion.
        result = await call_tool(
            "create_quantity_unit_conversion",
            from_unit_name="pack",
            to_unit_name="g",
            factor=500,
            product_id=product_id,
        )
        assert result["status"] == "updated", result
        assert result["previous_factor"] == 1
        assert result["conversion"]["factor"] == 500
        assert _conversions(api_get, product_id) == {
            (units["pack"], units["g"], 500),
            (units["g"], units["pack"], 0.002),
        }

        # The inverse direction is the same conversion pair.
        result = await call_tool(
            "create_quantity_unit_conversion",
            from_unit_name="g",
            to_unit_name="pack",
            factor=0.004,
            product_id=product_id,
        )
        assert result["status"] == "updated", result
        assert result["previous_factor"] == 0.002
        assert _conversions(api_get, product_id) == {
            (units["pack"], units["g"], 250),
            (units["g"], units["pack"], 0.004),
        }
    finally:
        api_delete(f"/api/objects/products/{product_id}")


@pytest.mark.asyncio
async def test_get_products_total_and_paging(
    call_tool, api_delete, create_product_api, name_factory
):
    prefix = name_factory("paging-products")
    names = [f"{prefix}-{suffix}" for suffix in ("c", "a", "b")]
    products: list[dict[str, Any]] = []
    try:
        for name in names:
            products.append(create_product_api(name))

        everything = await call_tool("get_products", query=prefix)
        assert set(everything) == {"total", "items"}
        assert everything["total"] == 3
        assert [p["name"] for p in everything["items"]] == sorted(names)

        page = await call_tool("get_products", query=prefix, limit=1, offset=1)
        assert page["total"] == 3
        assert [p["name"] for p in page["items"]] == [sorted(names)[1]]

        all_products = await call_tool("get_products", limit=2)
        assert all_products["total"] >= 3
        assert len(all_products["items"]) == 2

        bad = await call_tool("get_products", offset=-1)
        assert "error" in bad
    finally:
        for product in products:
            api_delete(f"/api/objects/products/{product['id']}")


@pytest.mark.asyncio
async def test_unit_names_differing_only_by_case_are_not_guessed(call_tool, api_get):
    names = [u["name"] for u in api_get("/api/objects/quantity_units")]
    if not {"Pack", "pack"} <= set(names):
        pytest.skip("Units 'Pack' and 'pack' required; seed data required")

    result = await call_tool(
        "create_quantity_unit_conversion",
        from_unit_name="PACK",
        to_unit_name="g",
        factor=500,
    )

    assert result["status"] == "error", result
    assert {m["name"] for m in result["matches"]} == {"Pack", "pack"}
