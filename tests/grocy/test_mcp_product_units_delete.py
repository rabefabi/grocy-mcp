"""update_product unit changes and delete_product."""

from __future__ import annotations

from typing import Any

import pytest


def _unit_ids(api_get) -> dict[str, int]:
    units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
    if not {"g", "ml", "pack"} <= set(units):
        pytest.skip("Units 'g', 'ml' and 'pack' required; seed data required")
    return units


@pytest.fixture
def make_product(api_post, api_delete, client, default_location_id, name_factory):
    created: list[int] = []

    def _make(unit_id: int, prefix: str = "Mustard") -> dict[str, Any]:
        name = name_factory(prefix)
        body: dict[str, Any] = {
            "name": name,
            "qu_id_stock": unit_id,
            "qu_id_purchase": unit_id,
            "qu_id_consume": unit_id,
            "qu_id_price": unit_id,
        }
        if default_location_id is not None:
            body["location_id"] = default_location_id
        pid = int(api_post("/api/objects/products", body)["created_object_id"])
        created.append(pid)
        return {"id": pid, "name": name}

    yield _make
    for pid in created:
        if client.get(f"/api/objects/products/{pid}").status_code == 404:
            continue  # deleted by the test
        api_delete(f"/api/objects/products/{pid}")


@pytest.mark.asyncio
async def test_update_product_changes_stock_unit_without_stock(
    call_tool, api_get, make_product
):
    units = _unit_ids(api_get)
    product = make_product(units["ml"])

    result = await call_tool("update_product", product_id=product["id"], qu_stock_name="g")

    assert result["status"] == "success", result
    # Purchase and consume units that were the old stock unit follow it.
    row = api_get(f"/api/objects/products/{product['id']}")
    assert (row["qu_id_stock"], row["qu_id_purchase"], row["qu_id_consume"]) == (
        units["g"],
        units["g"],
        units["g"],
    )
    assert result["product"]["qu_stock_name"] == "g"


@pytest.mark.asyncio
async def test_update_product_sets_purchase_unit_with_factor(
    call_tool, api_get, make_product
):
    units = _unit_ids(api_get)
    product = make_product(units["g"])

    result = await call_tool(
        "update_product",
        product_id=product["id"],
        qu_purchase_name="pack",
        purchase_to_stock_factor=250,
    )

    assert result["status"] == "success", result
    assert "warnings" not in result, result
    conversions = api_get(
        "/api/objects/quantity_unit_conversions",
        params={"query[]": f"product_id={product['id']}"},
    )
    assert any(
        (c["from_qu_id"], c["to_qu_id"], float(c["factor"]))
        == (units["pack"], units["g"], 250.0)
        for c in conversions
    ), conversions

    # Without a factor the 1:1 placeholder is reported.
    other = make_product(units["g"])
    result = await call_tool("update_product", product_id=other["id"], qu_purchase_name="pack")
    assert result["status"] == "success", result
    assert any("1 pack = 1 g" in w for w in result["warnings"]), result


@pytest.mark.asyncio
async def test_update_product_refuses_stock_unit_change_with_stock(
    call_tool, api_get, api_post, make_product
):
    units = _unit_ids(api_get)
    product = make_product(units["ml"])
    api_post(f"/api/stock/products/{product['id']}/add", {"amount": 200})

    result = await call_tool("update_product", product_id=product["id"], qu_stock_name="g")

    assert result["status"] == "error", result
    assert "200 ml" in result["error"], result
    assert api_get(f"/api/objects/products/{product['id']}")["qu_id_stock"] == units["ml"]


@pytest.mark.asyncio
async def test_update_product_once_stocked_needs_a_conversion(
    call_tool, api_get, api_post, make_product
):
    units = _unit_ids(api_get)
    product = make_product(units["g"], prefix="Pickled radish")
    api_post(f"/api/stock/products/{product['id']}/add", {"amount": 300})
    api_post(f"/api/stock/products/{product['id']}/consume", {"amount": 300})

    result = await call_tool(
        "update_product", product_id=product["id"], qu_stock_name="pack"
    )
    assert result["status"] == "error", result
    assert "create_quantity_unit_conversion" in result["suggestion"], result

    created = await call_tool(
        "create_quantity_unit_conversion",
        from_unit_name="pack",
        to_unit_name="g",
        factor=300,
        product_id=product["id"],
    )
    assert created["status"] in {"success", "updated"}, created
    result = await call_tool(
        "update_product", product_id=product["id"], qu_stock_name="pack"
    )
    assert result["status"] == "success", result
    assert api_get(f"/api/objects/products/{product['id']}")["qu_id_stock"] == units["pack"]


@pytest.mark.asyncio
async def test_delete_product(call_tool, api_get, client, make_product):
    units = _unit_ids(api_get)
    product = make_product(units["g"], prefix="Duplicate")

    result = await call_tool("delete_product", product_name=product["name"])

    assert result["status"] == "success", result
    assert result["deleted"] == {"id": product["id"], "name": product["name"]}
    assert client.get(f"/api/objects/products/{product['id']}").status_code == 404


@pytest.mark.asyncio
async def test_delete_product_refuses_with_stock(
    call_tool, api_get, api_post, client, make_product
):
    units = _unit_ids(api_get)
    product = make_product(units["g"], prefix="Stocked")
    api_post(f"/api/stock/products/{product['id']}/add", {"amount": 5})

    result = await call_tool("delete_product", product_id=product["id"])

    assert result["status"] == "error", result
    assert "5 g" in result["error"], result
    assert client.get(f"/api/objects/products/{product['id']}").status_code == 200


@pytest.mark.asyncio
async def test_delete_product_names_references_and_force_deletes(
    call_tool, api_get, api_post, client, make_product
):
    units = _unit_ids(api_get)
    product = make_product(units["g"], prefix="Referenced")
    child = make_product(units["g"], prefix="Referenced child")
    client.put(
        f"/api/objects/products/{child['id']}", json={"parent_product_id": product["id"]}
    ).raise_for_status()
    entry = api_post("/api/objects/shopping_list", {"product_id": product["id"], "amount": 1})

    result = await call_tool("delete_product", product_id=product["id"])
    assert result["status"] == "error", result
    assert result["references"] == {
        "shopping_list_entries": 1,
        "child_products": [child["name"]],
    }, result
    assert client.get(f"/api/objects/products/{product['id']}").status_code == 200

    result = await call_tool("delete_product", product_id=product["id"], force=True)
    assert result["status"] == "success", result
    assert client.get(f"/api/objects/products/{product['id']}").status_code == 404
    assert (
        client.get(f"/api/objects/shopping_list/{entry['created_object_id']}").status_code
        == 404
    )
    assert api_get(f"/api/objects/products/{child['id']}")["parent_product_id"] is None
