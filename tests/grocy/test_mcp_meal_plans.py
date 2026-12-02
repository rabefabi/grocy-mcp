from __future__ import annotations

import pytest


@pytest.fixture
def planned(api_get, api_post, api_delete, name_factory):
    """A recipe (4 base servings) and a meal plan section; cleans up all entries."""
    recipe_name = name_factory("plan-recipe")
    section_name = name_factory("Supper")
    recipe_id = int(
        api_post(
            "/api/objects/recipes", {"name": recipe_name, "base_servings": 4}
        )["created_object_id"]
    )
    section_id = int(
        api_post("/api/objects/meal_plan_sections", {"name": section_name})[
            "created_object_id"
        ]
    )
    yield {
        "recipe_name": recipe_name,
        "recipe_id": recipe_id,
        "section_name": section_name,
        "section_id": section_id,
    }
    for entry in api_get(
        "/api/objects/meal_plan", params={"query[]": f"recipe_id={recipe_id}"}
    ):
        api_delete(f"/api/objects/meal_plan/{entry['id']}")
    api_delete(f"/api/objects/meal_plan_sections/{section_id}")
    api_delete(f"/api/objects/recipes/{recipe_id}")


class TestCreateMealPlanEntry:
    @pytest.mark.asyncio
    async def test_writes_recipe_entry_with_section_and_servings(
        self, call_tool, api_get, planned
    ):
        date = "2099-04-06"
        result = await call_tool(
            "create_meal_plan_entry",
            recipe_name=planned["recipe_name"],
            date=date,
            meal_type=planned["section_name"].lower(),
            servings=2,
        )
        assert result["status"] == "success", result
        entry_id = int(result["result"]["created_object_id"])

        row = api_get(f"/api/objects/meal_plan/{entry_id}")
        assert row["type"] == "recipe"
        assert row["recipe_id"] == planned["recipe_id"]
        assert row["section_id"] == planned["section_id"]
        assert row["recipe_servings"] == 2

        plan = await call_tool("get_meal_plan", from_date=date, to_date=date)
        entry = next(e for e in plan if e["id"] == entry_id)
        assert entry["section_id"] == planned["section_id"]
        assert entry["section_name"] == planned["section_name"]
        assert entry["recipe_servings"] == 2

    @pytest.mark.asyncio
    async def test_defaults_to_base_servings_and_no_section(
        self, call_tool, api_get, planned
    ):
        result = await call_tool(
            "create_meal_plan_entry", recipe_id=planned["recipe_id"], date="2099-04-07"
        )
        assert result["status"] == "success", result
        row = api_get(
            f"/api/objects/meal_plan/{int(result['result']['created_object_id'])}"
        )
        assert row["type"] == "recipe"
        assert row["recipe_servings"] == 4
        assert row["section_id"] == -1

        plan = await call_tool("get_meal_plan", from_date="2099-04-07")
        entry = next(e for e in plan if e["id"] == row["id"])
        assert entry["section_name"] is None

    @pytest.mark.asyncio
    async def test_unknown_meal_type_is_an_error_and_writes_nothing(
        self, call_tool, api_get, planned
    ):
        result = await call_tool(
            "create_meal_plan_entry",
            recipe_id=planned["recipe_id"],
            date="2099-04-08",
            meal_type="Zzqx Vwyk",
        )
        assert result["status"] == "error", result
        assert result["error"]
        assert planned["section_name"] in result["available_sections"]
        assert not api_get(
            "/api/objects/meal_plan",
            params={"query[]": f"recipe_id={planned['recipe_id']}"},
        )
