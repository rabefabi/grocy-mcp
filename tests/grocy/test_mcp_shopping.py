from __future__ import annotations

import pytest

SHOPPING_LIST_NOISE = {"row_created_timestamp"}


class TestShoppingListShape:
    @pytest.mark.asyncio
    async def test_shopping_list_excludes_noise(self, call_tool):
        result = await call_tool("get_shopping_list")
        if not result:
            pytest.skip("No shopping list items; seed data required")
        first = result[0]
        for field in SHOPPING_LIST_NOISE:
            assert field not in first, f"Noise field '{field}' present in shopping list"
        assert "product_id" in first
        assert "amount" in first
        # shopping_list_id is machine-actionable (Grocy supports multiple lists) and must be present
        assert "shopping_list_id" in first


class TestGrocyShoppingMCP:
    @pytest.mark.asyncio
    async def test_get_recipes_fulfillment_add_missing_to_shopping_list(
        self,
        call_tool,
        api_delete,
        create_product_api,
        name_factory,
    ):
        product_name = name_factory("shopping-product")
        recipe_name = name_factory("shopping-recipe")
        product_id = None
        recipe_id = None

        before_items = await call_tool("get_shopping_list")
        before_ids = {
            int(item["id"])
            for item in before_items
            if isinstance(item, dict) and item.get("id") is not None
        }

        try:
            product = create_product_api(product_name)
            product_id = int(product["id"])

            recipe = await call_tool(
                "create_recipe",
                name=recipe_name,
                servings=1,
                ingredients=[{"product_id": product_id, "amount": 4.0}],
            )
            assert recipe.get("status") == "success", recipe
            recipe_id = int(recipe["recipe"]["id"])

            recipes = await call_tool("get_recipes")
            assert any(int(r.get("id")) == recipe_id for r in recipes), recipes

            fulfillment = await call_tool(
                "get_recipes_fulfillment", recipe_id=recipe_id
            )
            assert len(fulfillment) == 1

            added = await call_tool(
                "add_recipe_missing_to_shopping_list", recipe_id=recipe_id
            )
            assert added.get("status") == "success", added

            after_items = await call_tool("get_shopping_list")
            new_items = [
                item
                for item in after_items
                if isinstance(item, dict)
                and item.get("id") is not None
                and int(item["id"]) not in before_ids
            ]
            assert any(
                int(item.get("product_id", -1)) == product_id for item in new_items
            ), after_items

            for item in new_items:
                api_delete(f"/api/objects/shopping_list/{int(item['id'])}")
        finally:
            if recipe_id is not None:
                api_delete(f"/api/objects/recipes/{recipe_id}")
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")


class TestShoppingListNames:
    @pytest.mark.asyncio
    async def test_item_carries_product_and_unit_name(
        self,
        call_tool,
        api_get,
        api_post,
        api_delete,
        create_product_api,
        default_qu_id,
        name_factory,
    ):
        product_name = name_factory("Crème fraîche Öl 茶")
        unit_name = api_get(f"/api/objects/quantity_units/{default_qu_id}")["name"]
        product_id = None
        item_id = None

        try:
            product_id = int(create_product_api(product_name)["id"])
            created = api_post(
                "/api/objects/shopping_list",
                {"product_id": product_id, "amount": 2, "qu_id": default_qu_id},
            )
            item_id = int(created["created_object_id"])

            items = await call_tool("get_shopping_list")
            item = next(i for i in items if int(i["id"]) == item_id)

            assert item["product_id"] == product_id
            assert item["product_name"] == product_name
            assert item["qu_id"] == default_qu_id
            assert item["unit_name"] == unit_name
        finally:
            if item_id is not None:
                api_delete(f"/api/objects/shopping_list/{item_id}")
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")

    @pytest.mark.asyncio
    async def test_note_only_item_has_null_names(
        self, call_tool, api_post, api_delete, name_factory
    ):
        note = name_factory("note-only")
        item_id = None

        try:
            created = api_post(
                "/api/objects/shopping_list", {"note": note, "amount": 1}
            )
            item_id = int(created["created_object_id"])

            items = await call_tool("get_shopping_list")
            item = next(i for i in items if int(i["id"]) == item_id)

            assert item["note"] == note
            assert item["product_id"] is None
            assert item["product_name"] is None
            assert item["qu_id"] is None
            assert item["unit_name"] is None
        finally:
            if item_id is not None:
                api_delete(f"/api/objects/shopping_list/{item_id}")


class TestShoppingListAmounts:
    @pytest.mark.asyncio
    async def test_add_and_remove_respect_amount(
        self, call_tool, api_get, api_delete, create_product_api, name_factory
    ):
        product_id = int(create_product_api(name_factory("list-amounts"))["id"])

        def amounts() -> list[float]:
            items = api_get(
                "/api/objects/shopping_list",
                params={"query[]": f"product_id={product_id}"},
            )
            return [float(i["amount"]) for i in items]

        try:
            added = await call_tool(
                "add_to_shopping_list", product_id=product_id, amount=5
            )
            assert added["status"] == "success", added
            assert amounts() == [5.0]

            partly = await call_tool(
                "remove_from_shopping_list", product_id=product_id, amount=2
            )
            assert partly["status"] == "success", partly
            assert amounts() == [3.0]

            fully = await call_tool("remove_from_shopping_list", product_id=product_id)
            assert fully["status"] == "success", fully
            assert amounts() == []

            absent = await call_tool("remove_from_shopping_list", product_id=product_id)
            assert absent["status"] == "error"
        finally:
            api_delete(f"/api/objects/products/{product_id}")


@pytest.fixture
def pack_product(api_get, api_post, api_delete, client, name_factory):
    def api_put(path: str, body: dict) -> None:
        client.put(path, json=body).raise_for_status()

    """A product stocked in g and bought in packs of 500 g."""
    units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
    product_id = int(
        api_post(
            "/api/objects/products",
            {
                "name": name_factory("list-units"),
                "qu_id_stock": units["g"],
                "qu_id_purchase": units["pack"],
                "qu_id_consume": units["g"],
                "location_id": int(api_get("/api/objects/locations")[0]["id"]),
            },
        )["created_object_id"]
    )
    # Grocy created 1 pack = 1 g; make it 500 g (Grocy updates the inverse too).
    placeholder = next(
        c
        for c in api_get(
            "/api/objects/quantity_unit_conversions",
            params={"query[]": f"product_id={product_id}"},
        )
        if int(c["from_qu_id"]) == units["pack"]
    )
    api_put(f"/api/objects/quantity_unit_conversions/{placeholder['id']}", {"factor": 500})
    yield api_get(f"/api/objects/products/{product_id}"), units
    api_delete(f"/api/objects/products/{product_id}")


class TestShoppingListUnits:
    """Grocy stores shopping list amounts in the stock unit; qu_id is the display unit."""

    @pytest.mark.asyncio
    async def test_amounts_are_in_purchase_unit(self, call_tool, api_get, pack_product):
        product, units = pack_product
        product_id = int(product["id"])

        def stored() -> list[float]:
            items = api_get(
                "/api/objects/shopping_list",
                params={"query[]": f"product_id={product_id}"},
            )
            return [float(i["amount"]) for i in items]

        added = await call_tool("add_to_shopping_list", product_id=product_id, amount=2)
        assert added["status"] == "success", added
        assert stored() == [1000.0]

        item = next(
            i for i in await call_tool("get_shopping_list") if i["product_id"] == product_id
        )
        assert item["amount"] == 2
        assert item["qu_id"] == units["pack"] and item["unit_name"] == "pack"
        assert item["stock_amount"] == 1000
        assert item["stock_unit_name"] == "g"

        added = await call_tool(
            "add_to_shopping_list", product_id=product_id, amount=250, unit_name="g"
        )
        assert added["status"] == "success", added
        assert stored() == [1250.0]

        removed = await call_tool(
            "remove_from_shopping_list", product_id=product_id, amount=1
        )
        assert removed["status"] == "success", removed
        assert stored() == [750.0]

    @pytest.mark.asyncio
    async def test_unit_without_conversion_is_an_error(
        self, call_tool, api_get, pack_product
    ):
        product, _units = pack_product
        product_id = int(product["id"])

        for tool in ("add_to_shopping_list", "remove_from_shopping_list"):
            result = await call_tool(tool, product_id=product_id, amount=1, unit_name="ml")
            assert result["status"] == "error", result
            assert "ml" in result["error"]
        assert (
            api_get(
                "/api/objects/shopping_list",
                params={"query[]": f"product_id={product_id}"},
            )
            == []
        )

    @pytest.mark.asyncio
    async def test_same_unit_has_no_stock_fields(
        self, call_tool, api_post, api_delete, create_product_api, name_factory
    ):
        product_id = int(create_product_api(name_factory("list-plain"))["id"])
        try:
            await call_tool("add_to_shopping_list", product_id=product_id, amount=3)
            item = next(
                i
                for i in await call_tool("get_shopping_list")
                if i["product_id"] == product_id
            )
            assert item["amount"] == 3
            assert "stock_amount" not in item
        finally:
            api_delete(f"/api/objects/products/{product_id}")


class TestRemoveWholeProduct:
    @pytest.mark.asyncio
    async def test_removes_every_row_on_every_list(
        self, call_tool, api_get, api_post, api_delete, create_product_api, name_factory
    ):
        product_id = int(create_product_api(name_factory("two-lists"))["id"])
        list_id = int(
            api_post("/api/objects/shopping_lists", {"name": name_factory("second")})[
                "created_object_id"
            ]
        )
        try:
            for target in (1, list_id):
                api_post(
                    "/api/objects/shopping_list",
                    {"product_id": product_id, "amount": 2, "shopping_list_id": target},
                )
            removed = await call_tool("remove_from_shopping_list", product_id=product_id)
            assert removed["status"] == "success", removed
            assert (
                api_get(
                    "/api/objects/shopping_list",
                    params={"query[]": f"product_id={product_id}"},
                )
                == []
            )
        finally:
            api_delete(f"/api/objects/products/{product_id}")
            api_delete(f"/api/objects/shopping_lists/{list_id}")
