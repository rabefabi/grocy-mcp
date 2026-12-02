from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_get_master_data_returns_locations_units_and_groups(
    call_tool, api_get, api_post, api_delete, name_factory
):
    group_id = int(
        api_post("/api/objects/product_groups", {"name": name_factory("group")})[
            "created_object_id"
        ]
    )
    try:
        result = await call_tool("get_master_data")

        assert set(result) == {"locations", "quantity_units", "product_groups"}
        assert [l["id"] for l in result["locations"]] == [
            l["id"] for l in api_get("/api/objects/locations")
        ]
        assert set(result["locations"][0]) <= {"id", "name", "description", "is_freezer"}
        assert set(result["quantity_units"][0]) <= {"id", "name", "name_plural", "description"}
        assert set(result["product_groups"][0]) <= {"id", "name", "description"}
        assert group_id in {g["id"] for g in result["product_groups"]}
    finally:
        api_delete(f"/api/objects/product_groups/{group_id}")


@pytest.mark.asyncio
async def test_create_location_and_product_group(call_tool, api_get, api_delete, name_factory):
    name = name_factory("Sink")
    created_ids: list[tuple[str, int]] = []
    try:
        location = await call_tool(
            "create_location", name=name, description="cleaning supplies", is_freezer=True
        )
        assert location["status"] == "success", location
        created_ids.append(("locations", location["id"]))
        row = api_get(f"/api/objects/locations/{location['id']}")
        assert int(row["is_freezer"]) == 1

        again = await call_tool("create_location", name=f" {name.lower()} ")
        assert again == {"status": "exists", "id": location["id"], "name": name}

        group = await call_tool("create_product_group", name=name_factory("Cleaning"))
        assert group["status"] == "success", group
        created_ids.append(("product_groups", group["id"]))
        assert (await call_tool("create_product_group", name=group["name"]))["status"] == "exists"

        assert (await call_tool("create_location", name="  "))["status"] == "error"
    finally:
        for kind, object_id in created_ids:
            api_delete(f"/api/objects/{kind}/{object_id}")
