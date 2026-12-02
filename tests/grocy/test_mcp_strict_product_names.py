"""Write tools only accept a confident product name match ("oat" is not "Oat milk")."""

from __future__ import annotations

import pytest


@pytest.fixture
def oat_milk(create_product_api, api_delete, name_factory):
    tag = name_factory("strict")
    product = create_product_api(f"{tag} Oat milk barista")
    yield tag, product
    api_delete(f"/api/objects/products/{product['id']}")


def _assert_candidates(result: dict, product: dict) -> None:
    assert result.get("status") != "success", result
    assert "error" in result, result
    assert int(product["id"]) in [m["id"] for m in result["matches"]], result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "kwargs"),
    [
        ("add_to_shopping_list", {"amount": 1}),
        ("remove_from_shopping_list", {}),
        ("purchase_product", {"amount": 1}),
        ("consume_product", {"amount": 1}),
        ("open_product", {"amount": 1}),
        ("add_product_barcode", {"barcode": "strict:test alias"}),
        (
            "create_quantity_unit_conversion",
            {"from_unit_name": "kg", "to_unit_name": "g", "factor": 1000},
        ),
    ],
)
async def test_partial_product_name_returns_candidates(
    call_tool, api_get, oat_milk, tool, kwargs
):
    tag, product = oat_milk
    result = await call_tool(tool, product_name=tag, **kwargs)
    _assert_candidates(result, product)
    assert api_get(f"/api/stock/products/{product['id']}")["stock_amount"] in (0, None)
    for table in ("shopping_list", "product_barcodes", "quantity_unit_conversions"):
        rows = api_get(
            f"/api/objects/{table}", params={"query[]": f"product_id={product['id']}"}
        )
        assert rows == [], (table, rows)


@pytest.mark.asyncio
async def test_partial_parent_name_returns_candidates(
    call_tool, api_get, api_delete, oat_milk, create_product_api, name_factory
):
    tag, product = oat_milk
    new_name = name_factory("child")
    created = await call_tool("create_product", name=new_name, parent_product_name=tag)
    if created.get("status") == "success":
        api_delete(f"/api/objects/products/{created['product']['created_object_id']}")
    _assert_candidates(created, product)

    child = create_product_api(name_factory("child"))
    try:
        updated = await call_tool(
            "update_product", product_id=int(child["id"]), parent_product_name=tag
        )
        _assert_candidates(updated, product)

        updated = await call_tool(
            "update_product",
            product_id=int(child["id"]),
            parent_product_name=product["name"],
        )
        assert updated["status"] == "success", updated
        stored = api_get(f"/api/objects/products/{child['id']}")
        assert int(stored["parent_product_id"]) == int(product["id"])
    finally:
        api_delete(f"/api/objects/products/{child['id']}")
