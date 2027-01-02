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
            [unit_name] = {
                i["unit_name"]
                for i in (await call_tool("get_recipes", query=recipe_name, details=True))[
                    0
                ]["ingredients"]
            }
            assert added == {
                "status": "success",
                "recipe_id": recipe_id,
                "recipe_name": recipe_name,
                "added": [
                    {
                        "product_id": product_id,
                        "product_name": product_name,
                        "amount": 4.0,
                        "unit_name": unit_name,
                    }
                ],
            }
            again = await call_tool(
                "add_recipe_missing_to_shopping_list", recipe_id=recipe_id
            )
            assert again["status"] == "success", again
            assert again["added"] == []  # the list already covers it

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


@pytest.fixture
def list_rows(api_get, api_delete):
    """The shopping list as Grocy stores it; items the test left behind are deleted."""

    def _rows() -> dict[int, dict]:
        return {int(r["id"]): r for r in api_get("/api/objects/shopping_list")}

    before = set(_rows())
    yield _rows
    for item_id in set(_rows()) - before:
        api_delete(f"/api/objects/shopping_list/{item_id}")


@pytest.fixture
def product(create_product_api, api_delete, name_factory):
    product = create_product_api(name_factory("Käse"))
    yield product
    api_delete(f"/api/objects/products/{product['id']}")


class TestFreeText:
    """Items without a product: the note is the name."""

    @pytest.mark.asyncio
    async def test_add_read_and_remove(self, call_tool, list_rows, name_factory):
        text = name_factory("Geschenkpapier für Jürgen & Zoë")
        before = list_rows()

        added = await call_tool("add_to_shopping_list", free_text=f"  {text} ", amount=2)
        item_id = added["item_id"]
        assert added == {
            "status": "success",
            "item_id": item_id,
            "free_text": text,
            "amount": 2,
        }
        item = next(i for i in await call_tool("get_shopping_list") if i["id"] == item_id)
        assert item["note"] == text
        assert item["amount"] == 2
        assert item["product_id"] is None
        assert item["shopping_list_id"] == 1
        assert not item["done"]

        removed = await call_tool("remove_from_shopping_list", item_id=item_id)
        assert removed == {"status": "success", "removed_items": 1}
        assert list_rows() == before

    @pytest.mark.asyncio
    async def test_refused_combinations_change_nothing(
        self, call_tool, list_rows, product, name_factory
    ):
        text = name_factory("Kerzen")
        before = list_rows()
        for extra in (
            {"product_name": product["name"]},
            {"product_id": product["id"]},
            {"unit_name": "g"},
            {"note": "für den Kuchen"},
        ):
            result = await call_tool("add_to_shopping_list", free_text=text, **extra)
            assert result["status"] == "error", (extra, result)
            assert "free_text" in result["error"]
        for empty in ("", "   "):
            result = await call_tool("add_to_shopping_list", free_text=empty)
            assert result["status"] == "error", result
        assert list_rows() == before

    @pytest.mark.asyncio
    async def test_name_of_a_product_is_refused(self, call_tool, list_rows, product):
        before = list_rows()
        result = await call_tool(
            "add_to_shopping_list", free_text=f" {product['name'].upper()} "
        )
        assert result["status"] == "error", result
        assert [m["id"] for m in result["matches"]] == [product["id"]]
        assert "product_name" in result["suggestion"]
        assert list_rows() == before

    @pytest.mark.asyncio
    async def test_similar_and_inactive_names_are_added(
        self, call_tool, api_put, list_rows, product
    ):
        similar = await call_tool("add_to_shopping_list", free_text=f"{product['name']}x")
        assert similar["status"] == "success", similar

        api_put(f"/api/objects/products/{product['id']}", {"active": 0})
        inactive = await call_tool("add_to_shopping_list", free_text=product["name"])
        assert inactive["status"] == "success", inactive

    @pytest.mark.asyncio
    async def test_same_text_twice_is_one_item(
        self, call_tool, api_put, list_rows, name_factory
    ):
        text = name_factory("Öllampe")
        first = await call_tool("add_to_shopping_list", free_text=text, amount=2)
        before = list_rows()
        again = await call_tool("add_to_shopping_list", free_text=text.lower(), amount=5)
        assert again == {
            "status": "exists",
            "item_id": first["item_id"],
            "free_text": text,
            "amount": 2,
        }
        assert list_rows() == before

        # A ticked item is bought: the text is needed again.
        api_put(f"/api/objects/shopping_list/{first['item_id']}", {"done": 1})
        new = await call_tool("add_to_shopping_list", free_text=text)
        assert new["status"] == "success", new
        assert new["item_id"] != first["item_id"]

    @pytest.mark.asyncio
    async def test_unknown_product_names_free_text(self, call_tool, list_rows, product):
        before = list_rows()
        for name in ("Xylophonwachs", "Käse"):  # nothing similar, only similar
            result = await call_tool("add_to_shopping_list", product_name=name)
            assert result["status"] == "error", result
            assert "free_text" in result["suggestion"]
        assert list_rows() == before

    @pytest.mark.asyncio
    async def test_receipt_and_recipe_work_beside_free_text(
        self, call_tool, api_get, api_delete, list_rows, product, name_factory
    ):
        text = name_factory("Geschenkband")
        store = name_factory("Free text store")
        free = await call_tool("add_to_shopping_list", free_text=text)
        recipe = await call_tool(
            "create_recipe",
            name=name_factory("free-text-recipe"),
            servings=1,
            ingredients=[{"product_id": product["id"], "amount": 3}],
        )
        try:
            added = await call_tool(
                "add_recipe_missing_to_shopping_list", recipe_id=recipe["recipe"]["id"]
            )
            assert [a["amount"] for a in added["added"]] == [3], added

            booked = await call_tool(
                "purchase_receipt",
                store=store,
                total=6,
                lines=[
                    {
                        "text": text,
                        "price": 6,
                        "quantity": 3,
                        "product_id": product["id"],
                        "amount": 3,
                        "remember_alias": False,
                    }
                ],
            )
            assert booked["status"] == "booked", booked
            assert [(c["product_id"], c["left"]) for c in booked["shopping_list"]] == [
                (product["id"], 0)
            ]
            assert list_rows()[free["item_id"]]["note"] == text
        finally:
            api_delete(f"/api/objects/recipes/{recipe['recipe']['id']}")
            for row in api_get("/api/objects/shopping_locations"):
                if row["name"] == store:
                    api_delete(f"/api/objects/shopping_locations/{row['id']}")


class TestTickedItems:
    @pytest.mark.asyncio
    async def test_ticked_product_is_opened_again(
        self, call_tool, api_post, list_rows, product
    ):
        def item(**fields) -> int:
            body = {"product_id": product["id"], "shopping_list_id": 1, **fields}
            return int(api_post("/api/objects/shopping_list", body)["created_object_id"])

        item_id = item(amount=2, note="old", done=1)

        added = await call_tool("add_to_shopping_list", product_id=product["id"], amount=1)
        assert added["status"] == "success", added
        assert added["stock_amount"] == 1
        row = list_rows()[item_id]
        assert (row["amount"], row["done"]) == (1, 0)
        assert not row["note"]
        assert row["qu_id"] == product["qu_id_purchase"]

        # Open again: the next add raises the amount, as for any open item.
        await call_tool(
            "add_to_shopping_list", product_id=product["id"], amount=2, note="new"
        )
        mine = [r for r in list_rows().values() if r["product_id"] == product["id"]]
        assert [(r["id"], r["amount"], r["done"], r["note"]) for r in mine] == [
            (item_id, 3, 0, "new")
        ]

    @pytest.mark.asyncio
    async def test_inactive_product_stays_ticked(
        self, call_tool, api_post, api_put, list_rows, product
    ):
        api_post(
            "/api/objects/shopping_list",
            {"product_id": product["id"], "amount": 2, "done": 1},
        )
        api_put(f"/api/objects/products/{product['id']}", {"active": 0})
        before = list_rows()
        result = await call_tool("add_to_shopping_list", product_id=product["id"])
        assert result["status"] == "error", result
        assert list_rows() == before

    @pytest.mark.asyncio
    async def test_done_only_removes_ticked_items_on_all_lists(
        self, call_tool, api_post, api_delete, list_rows, product, name_factory
    ):
        if any(r["done"] for r in list_rows().values()):
            pytest.skip("The list already has ticked items")
        second = int(
            api_post("/api/objects/shopping_lists", {"name": name_factory("second")})[
                "created_object_id"
            ]
        )
        before = set(list_rows())

        def item(**fields) -> int:
            return int(
                api_post("/api/objects/shopping_list", {"amount": 1, **fields})[
                    "created_object_id"
                ]
            )

        try:
            item(product_id=product["id"], done=1)
            item(note=name_factory("ticked"), done=1)
            item(note=name_factory("ticked"), done=1, shopping_list_id=second)
            still_open = {
                item(product_id=product["id"], shopping_list_id=second),
                item(note=name_factory("open")),
            }
            removed = await call_tool("remove_from_shopping_list", done_only=True)
            assert removed == {"status": "success", "removed_items": 3}
            assert set(list_rows()) == before | still_open

            again = await call_tool("remove_from_shopping_list", done_only=True)
            assert again == {"status": "success", "removed_items": 0}
        finally:
            api_delete(f"/api/objects/shopping_lists/{second}")

    @pytest.mark.asyncio
    async def test_refused_removals_change_nothing(self, call_tool, api_post, list_rows, product):
        item_id = int(
            api_post(
                "/api/objects/shopping_list",
                {"product_id": product["id"], "amount": 2, "done": 1},
            )["created_object_id"]
        )
        before = list_rows()
        for arguments in (
            {},
            {"item_id": 99999999},
            {"item_id": item_id, "done_only": True},
            *(
                {**selection, **extra}
                for selection in ({"item_id": item_id}, {"done_only": True})
                for extra in (
                    {"product_name": product["name"]},
                    {"product_id": product["id"]},
                    {"amount": 1},
                    {"unit_name": "g"},
                )
            ),
        ):
            result = await call_tool("remove_from_shopping_list", **arguments)
            assert result["status"] == "error", (arguments, result)
        assert list_rows() == before
