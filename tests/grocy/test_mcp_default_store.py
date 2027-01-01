"""The default store of a product: create_product, update_product, get_products."""

from __future__ import annotations

import pytest


@pytest.fixture
def store(api_post, api_delete, name_factory):
    name = name_factory("Corner Shop")
    store_id = int(api_post("/api/objects/shopping_locations", {"name": name})["created_object_id"])
    yield {"id": store_id, "name": name}
    api_delete(f"/api/objects/shopping_locations/{store_id}")


@pytest.mark.asyncio
async def test_create_product_sets_the_default_store(
    call_tool, api_get, api_delete, name_factory, store
):
    name = name_factory("Rice")
    result = await call_tool("create_product", name=name, store_name=store["name"].upper())
    assert result["status"] == "success", result
    product_id = int(result["product"]["created_object_id"])
    try:
        stored = api_get(f"/api/objects/products/{product_id}")
        assert stored["shopping_location_id"] == store["id"]

        found = await call_tool("get_products", query=name, details=True)
        assert found["items"][0]["store_id"] == store["id"]
        assert found["items"][0]["store_name"] == store["name"]
        listed = await call_tool("get_products", query=name)
        assert "store_name" not in listed["items"][0]
    finally:
        api_delete(f"/api/objects/products/{product_id}")


@pytest.mark.asyncio
async def test_update_product_sets_and_clears_the_default_store(
    call_tool, api_get, api_delete, create_product_api, name_factory, store
):
    product = create_product_api(name_factory("Rice"))
    path = f"/api/objects/products/{product['id']}"
    try:
        result = await call_tool(
            "update_product", product_id=int(product["id"]), store_name=store["name"]
        )
        assert result["product"]["store_name"] == store["name"], result
        assert api_get(path)["shopping_location_id"] == store["id"]

        # An update without the parameter leaves the store alone.
        await call_tool("update_product", product_id=int(product["id"]), min_stock_amount=1)
        assert api_get(path)["shopping_location_id"] == store["id"]

        result = await call_tool("update_product", product_id=int(product["id"]), store_name="")
        assert result["status"] == "success", result
        assert result["product"]["store_name"] is None
        assert api_get(path)["shopping_location_id"] is None
    finally:
        api_delete(f"/api/objects/products/{product['id']}")


@pytest.mark.asyncio
async def test_unknown_store_changes_nothing(
    call_tool, api_get, api_delete, create_product_api, name_factory, store
):
    product = create_product_api(name_factory("Rice"))
    try:
        updated = await call_tool(
            "update_product",
            product_id=int(product["id"]),
            description="new",
            store_name="qqq-no-such-store",
        )
        assert updated["status"] == "error", updated
        assert store["name"] in updated["suggestions"]
        assert not api_get(f"/api/objects/products/{product['id']}")["description"]

        name = name_factory("Orphan")
        created = await call_tool("create_product", name=name, store_name="qqq-no-such-store")
        assert created["status"] == "error", created
        assert store["name"] in created["suggestions"]
        assert name not in {p["name"] for p in api_get("/api/objects/products")}
    finally:
        api_delete(f"/api/objects/products/{product['id']}")
