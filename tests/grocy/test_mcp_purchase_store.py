"""purchase_product with a store (Grocy shopping location) and a stock entry note."""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_purchase_creates_store_once_and_keeps_note(
    call_tool, api_get, api_delete, create_product_api, name_factory
):
    product = create_product_api(name_factory("store-product"))
    store_name = name_factory("Corner Shop")
    store_id = None
    try:
        first = await call_tool(
            "purchase_product",
            product_id=int(product["id"]),
            amount=2,
            price=1.25,
            note="Smoky",
            store_name=store_name,
        )
        assert first["status"] == "success", first
        assert first["store_created"] is True
        store_id = first["store"]["id"]
        assert first["store"]["name"] == store_name

        second = await call_tool(
            "purchase_product",
            product_id=int(product["id"]),
            store_name=f" {store_name.upper()} ",
        )
        assert second["status"] == "success", second
        assert second["store_created"] is False
        assert second["store"]["id"] == store_id

        entries = api_get(
            "/api/objects/stock", params={"query[]": f"product_id={product['id']}"}
        )
        assert {e["shopping_location_id"] for e in entries} == {store_id}
        noted = [e for e in entries if e["note"] == "Smoky"]
        assert len(noted) == 1 and float(noted[0]["price"]) == 1.25
        stores = api_get("/api/objects/shopping_locations")
        assert [s["id"] for s in stores if s["name"].lower() == store_name.lower()] == [
            store_id
        ]

        plain = await call_tool("purchase_product", product_id=int(product["id"]))
        assert "store_created" not in plain
    finally:
        api_delete(f"/api/objects/products/{product['id']}")
        if store_id is not None:
            api_delete(f"/api/objects/shopping_locations/{store_id}")
