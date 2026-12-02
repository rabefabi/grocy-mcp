from __future__ import annotations

import base64
import io

import pytest
from PIL import Image


@pytest.fixture
def cleanup(api_delete):
    paths: list[str] = []
    yield paths
    for path in paths:
        api_delete(path)


class TestInternalRecipesHidden:
    @pytest.mark.asyncio
    async def test_meal_plan_shadow_recipes_are_not_listed(
        self, call_tool, api_get, api_post, cleanup, name_factory
    ):
        recipe_id = int(
            api_post("/api/objects/recipes", {"name": name_factory("shadowed")})[
                "created_object_id"
            ]
        )
        cleanup.append(f"/api/objects/recipes/{recipe_id}")
        entry = api_post(
            "/api/objects/meal_plan",
            {"day": "2099-06-01", "type": "recipe", "recipe_id": recipe_id},
        )
        cleanup.insert(0, f"/api/objects/meal_plan/{entry['created_object_id']}")
        internal = [
            r for r in api_get("/api/objects/recipes") if r["type"] != "normal"
        ]
        assert internal, "Grocy should create internal meal plan recipes"

        recipes = await call_tool("get_recipes")
        assert recipe_id in {r["id"] for r in recipes}
        assert all(r["id"] > 0 for r in recipes)
        assert not {r["id"] for r in internal} & {r["id"] for r in recipes}
        assert await call_tool("get_recipes", query="2099-06-01") == []

        everything = await call_tool(
            "get_recipes_fulfillment", include_unfulfillable=True
        )
        assert recipe_id in {e["recipe_id"] for e in everything}
        assert all(e["recipe_id"] > 0 for e in everything)
        cookable = await call_tool("get_recipes_fulfillment")
        assert all(e["recipe_id"] > 0 for e in cookable)


class TestListModeIsShort:
    @pytest.mark.asyncio
    async def test_description_only_with_details(
        self, call_tool, api_post, cleanup, name_factory
    ):
        name = name_factory("long-text")
        recipe_id = int(
            api_post(
                "/api/objects/recipes",
                {"name": name, "description": "<p>Stir for a long time.</p>"},
            )["created_object_id"]
        )
        cleanup.append(f"/api/objects/recipes/{recipe_id}")

        short = await call_tool("get_recipes", query=name)
        assert set(short[0]) == {
            "id",
            "name",
            "base_servings",
            "desired_servings",
            "picture_file_name",
        }

        detailed = await call_tool("get_recipes", query=name, details=True)
        assert detailed[0]["description"] == "<p>Stir for a long time.</p>"
        assert detailed[0]["ingredients"] == []


class TestRecipesWithoutIngredients:
    @pytest.mark.asyncio
    async def test_are_not_cookable_and_show_ingredient_count(
        self, call_tool, cleanup, create_product_api, name_factory
    ):
        empty = await call_tool("create_recipe", name=name_factory("placeholder"))
        empty_id = int(empty["recipe_id"])
        cleanup.append(f"/api/objects/recipes/{empty_id}")
        product = create_product_api(name_factory("filling"))
        cleanup.append(f"/api/objects/products/{product['id']}")
        full = await call_tool(
            "create_recipe",
            name=name_factory("filled"),
            ingredients=[{"product_id": int(product["id"]), "amount": 1}],
        )
        full_id = int(full["recipe_id"])
        cleanup.insert(0, f"/api/objects/recipes/{full_id}")

        cookable = await call_tool("get_recipes_fulfillment")
        assert empty_id not in {e["recipe_id"] for e in cookable}
        assert all(e["ingredient_count"] > 0 for e in cookable)

        everything = {
            e["recipe_id"]: e
            for e in await call_tool(
                "get_recipes_fulfillment", include_unfulfillable=True
            )
        }
        assert everything[empty_id]["ingredient_count"] == 0
        assert everything[full_id]["ingredient_count"] == 1

        one = await call_tool("get_recipes_fulfillment", recipe_id=empty_id)
        assert one[0]["ingredient_count"] == 0


class TestUploadRecipeImage:
    @pytest.mark.asyncio
    async def test_uploads_and_attaches_picture(
        self, call_tool, client, api_get, api_post, cleanup, name_factory
    ):
        recipe_id = int(
            api_post("/api/objects/recipes", {"name": name_factory("pictured")})[
                "created_object_id"
            ]
        )
        cleanup.append(f"/api/objects/recipes/{recipe_id}")
        png = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(png, format="PNG")

        result = await call_tool(
            "upload_recipe_image",
            recipe_id=recipe_id,
            image_data=base64.b64encode(png.getvalue()).decode(),
        )
        assert result["status"] == "success", result
        file_name = result["filename"]
        encoded = base64.b64encode(file_name.encode()).decode()
        cleanup.insert(0, f"/api/files/recipepictures/{encoded}")

        assert api_get(f"/api/objects/recipes/{recipe_id}")["picture_file_name"] == file_name
        picture = client.get(f"/api/files/recipepictures/{encoded}")
        assert picture.status_code == 200
        assert picture.content[:2] == b"\xff\xd8"  # JPEG
