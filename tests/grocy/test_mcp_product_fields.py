"""create_product/update_product fields, conversions by name, Grocy error texts."""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_create_product_with_parent_description_and_min_stock(
    call_tool, api_get, api_delete, create_product_api, name_factory
):
    parent = create_product_api(name_factory("Mayonnaise"))
    child_id = None
    try:
        result = await call_tool(
            "create_product",
            name=name_factory("Garlic mayo"),
            parent_product_name=parent["name"],
            description="Squeeze bottle",
            min_stock_amount=1,
            default_best_before_days=730,
        )
        assert result["status"] == "success", result
        assert "warnings" not in result
        child_id = int(result["product"]["created_object_id"])
        child = api_get(f"/api/objects/products/{child_id}")
        assert child["parent_product_id"] == int(parent["id"])
        assert child["description"] == "Squeeze bottle"
        assert float(child["min_stock_amount"]) == 1
        assert child["default_best_before_days"] == 730

        missing = await call_tool(
            "create_product",
            name=name_factory("orphan"),
            parent_product_name="qqq-no-such-parent-xyz",
        )
        assert missing["status"] == "error"
        assert "matches" in missing
    finally:
        if child_id is not None:
            api_delete(f"/api/objects/products/{child_id}")
        api_delete(f"/api/objects/products/{parent['id']}")


@pytest.mark.asyncio
async def test_update_product_stock_fields(
    call_tool, api_get, api_delete, create_product_api, name_factory
):
    locations = api_get("/api/objects/locations")
    if len(locations) < 2:
        pytest.skip("Two storage locations required; seed data required")
    product = create_product_api(name_factory("BBQ sauce"))
    try:
        result = await call_tool(
            "update_product",
            product_id=int(product["id"]),
            min_stock_amount=1,
            move_on_open=True,
            default_consume_location_name=locations[1]["name"],
            default_best_before_days_after_open=60,
            default_best_before_days=730,
        )
        assert result["status"] == "success", result
        assert "warnings" not in result
        # The result carries the product as it is now, shaped like get_products.
        assert result["product"]["id"] == int(product["id"])
        assert float(result["product"]["min_stock_amount"]) == 1
        assert result["product"]["qu_stock_name"]
        updated = api_get(f"/api/objects/products/{product['id']}")
        assert float(updated["min_stock_amount"]) == 1
        assert int(updated["move_on_open"]) == 1
        assert updated["default_consume_location_id"] == int(locations[1]["id"])
        assert updated["default_best_before_days_after_open"] == 60

        for flag in (False, True):
            result = await call_tool(
                "update_product",
                product_id=int(product["id"]),
                treat_opened_as_out_of_stock=flag,
            )
            assert result["product"]["treat_opened_as_out_of_stock"] is flag, result
            # An update without the parameter leaves the value alone.
            await call_tool(
                "update_product", product_id=int(product["id"]), min_stock_amount=1
            )
            found = await call_tool("get_products", query=product["name"])
            assert found["items"][0]["treat_opened_as_out_of_stock"] is flag
            stored = api_get(f"/api/objects/products/{product['id']}")
            assert int(stored["treat_opened_as_out_of_stock"]) == int(flag)

        mismatch = await call_tool(
            "update_product",
            product_id=int(product["id"]),
            default_consume_location_name=locations[0]["name"],
            default_consume_location_id=int(locations[1]["id"]),
        )
        assert mismatch["status"] == "error", mismatch
    finally:
        api_delete(f"/api/objects/products/{product['id']}")


@pytest.mark.asyncio
async def test_conversion_by_names_and_grocy_error_text(
    call_tool, api_get, api_delete, create_product_api, default_qu_id, name_factory
):
    units = api_get("/api/objects/quantity_units")
    stock_unit = next(u for u in units if int(u["id"]) == default_qu_id)
    kg = next((u for u in units if u["name"] == "kg"), None)
    if kg is None:
        pytest.skip("Unit 'kg' required; seed data required")
    product = create_product_api(name_factory("Bananas"))
    try:
        created = await call_tool(
            "create_quantity_unit_conversion",
            from_unit_name="kg",
            to_unit_name=stock_unit["name"],
            factor=6,
            product_name=product["name"],
        )
        assert created["status"] == "success", created
        conversions = api_get(
            "/api/objects/quantity_unit_conversions",
            params={"query[]": f"product_id={product['id']}"},
        )
        # Grocy adds the inverse conversion itself.
        assert (int(kg["id"]), default_qu_id, 6) in [
            (c["from_qu_id"], c["to_qu_id"], c["factor"]) for c in conversions
        ]

        # Grocy rejects a conversion to the same unit; its own error text
        # reaches the caller.
        same_unit = await call_tool(
            "create_quantity_unit_conversion",
            from_qu_id=default_qu_id,
            to_unit_name=stock_unit["name"],
            factor=6,
            product_id=int(product["id"]),
        )
        assert same_unit["status"] == "error"
        assert "already exists" in same_unit["error"], same_unit

        no_from = await call_tool(
            "create_quantity_unit_conversion", to_qu_id=default_qu_id, factor=2
        )
        assert no_from["status"] == "error"
        assert "from_unit_name" in no_from["error"]
    finally:
        api_delete(f"/api/objects/products/{product['id']}")


@pytest.mark.asyncio
async def test_delete_conversion_removes_both_directions(
    call_tool, api_get, api_delete, create_product_api, default_qu_id, name_factory
):
    units = api_get("/api/objects/quantity_units")
    stock_unit = next(u for u in units if int(u["id"]) == default_qu_id)
    kg = next((u for u in units if u["name"] == "kg"), None)
    if kg is None:
        pytest.skip("Unit 'kg' required; seed data required")
    product = create_product_api(name_factory("Apples"))

    def product_conversions() -> list[tuple[int, int]]:
        return [
            (c["from_qu_id"], c["to_qu_id"])
            for c in api_get(
                "/api/objects/quantity_unit_conversions",
                params={"query[]": f"product_id={product['id']}"},
            )
        ]

    try:
        created = await call_tool(
            "create_quantity_unit_conversion",
            from_unit_name="kg",
            to_unit_name=stock_unit["name"],
            factor=5,
            product_name=product["name"],
        )
        assert created["status"] == "success", created
        assert len(product_conversions()) == 2

        missing = await call_tool(
            "delete_quantity_unit_conversion",
            from_unit_name="kg",
            to_unit_name="kg" if stock_unit["name"] != "kg" else "g",
            product_name=product["name"],
        )
        assert missing["status"] == "error", missing
        assert len(missing["existing_conversions"]) == 2

        deleted = await call_tool(
            "delete_quantity_unit_conversion",
            from_unit_name="kg",
            to_unit_name=stock_unit["name"],
            product_name=product["name"],
        )
        assert deleted["status"] == "success", deleted
        assert len(deleted["deleted"]) == 2
        assert product_conversions() == []
    finally:
        api_delete(f"/api/objects/products/{product['id']}")


@pytest.mark.asyncio
@pytest.mark.parametrize("cumulate", [0, 1])
@pytest.mark.parametrize("parent_flag", [False, True])
async def test_child_min_stock_follows_parent_opened_setting(
    call_tool, api_get, api_post, api_put, api_delete, create_product_api,
    name_factory, cumulate, parent_flag,
):
    """Pins what update_product's docstring says about child products."""
    parent = create_product_api(name_factory("Cheese"))
    child = create_product_api(name_factory("Cheese slices"))
    parent_id, child_id = int(parent["id"]), int(child["id"])
    try:
        result = await call_tool(
            "update_product",
            product_id=parent_id,
            treat_opened_as_out_of_stock=parent_flag,
        )
        assert result["status"] == "success", result
        updated = await call_tool(
            "update_product",
            product_id=child_id,
            parent_product_id=parent_id,
            min_stock_amount=1,
            # The opposite of the parent's value, so the two can be told apart.
            treat_opened_as_out_of_stock=not parent_flag,
        )
        assert updated["status"] == "success", updated
        api_put(
            f"/api/objects/products/{parent_id}",
            {"cumulate_min_stock_amount_of_sub_products": cumulate},
        )
        if cumulate:
            # Grocy zeroes the children's minimum; the parent's counts instead.
            await call_tool("update_product", product_id=parent_id, min_stock_amount=1)
        api_post(f"/api/stock/products/{child_id}/add", {"amount": 1})
        api_post(f"/api/stock/products/{child_id}/open", {"amount": 1})

        missing = {
            int(m["id"])
            for m in api_get("/api/stock/volatile")["missing_products"]
        }
        # Grocy reports the parent when it sums its children's minimum stock.
        reported = parent_id if cumulate else child_id
        assert (reported in missing) is parent_flag
    finally:
        api_post(f"/api/stock/products/{child_id}/consume", {"amount": 1})
        api_delete(f"/api/objects/products/{child_id}")
        api_delete(f"/api/objects/products/{parent_id}")
