"""
Meal planning tools for Grocy MCP server.

Plan meals: view meal plans, add recipes to specific dates, and manage
daily meal organization.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..utils.annotations import DESTRUCTIVE, READ_ONLY, WRITE
from ..utils.resolve import resolution_error, resolve_by_name
from ..utils.shape import names_by_id, shape_response
from .recipes import resolve_recipe

_MEAL_PLAN_KEEP = {
    "id",
    "day",
    "recipe_id",
    "product_id",
    "type",
    "recipe_servings",
    "section_id",
    "note",
}

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register meal planning tools."""

    @mcp.tool(annotations=READ_ONLY)
    def get_meal_plan(
        start_date: str = "", end_date: str = ""
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """
        Get the meal plan for a date range.

        Args:
            start_date: Start date (YYYY-MM-DD format). Defaults to today
            end_date: End date (YYYY-MM-DD format). Defaults to today

        Returns:
            List of meal plan entries with id, day, type ("recipe",
            "product" or "note"), recipe_id, recipe_name, recipe_servings,
            product_id, product_name, section_id, section_name (the meal
            type, e.g. "Dinner") and note. recipe_name, product_name and
            section_name are null when the entry has no recipe, product or
            section.
        """
        if not start_date:
            start_date = datetime.now().strftime("%Y-%m-%d")
        if not end_date:
            end_date = start_date

        entries = client.get("/api/objects/meal_plan")
        filtered = [
            entry
            for entry in entries
            if start_date <= str(entry.get("day", "")) <= end_date
        ]
        shaped = shape_response(filtered, _MEAL_PLAN_KEEP)
        if not shaped:
            return shaped
        recipe_names = names_by_id(client.get("/api/objects/recipes"))
        product_names = names_by_id(client.get("/api/objects/products"))
        section_names = names_by_id(client.get("/api/objects/meal_plan_sections"))
        for entry in shaped:
            entry["recipe_name"] = recipe_names.get(entry.get("recipe_id"))
            entry["product_name"] = product_names.get(entry.get("product_id"))
            entry["section_name"] = section_names.get(entry.get("section_id"))
        return shaped

    @mcp.tool(annotations=WRITE)
    def create_meal_plan_entry(
        recipe_name: str = "",
        recipe_id: int | None = None,
        day: str = "",
        meal_type: str = "",
        servings: float | None = None,
    ) -> dict[str, Any]:
        """
        Add a recipe to the meal plan for a specific date.

        Args:
            recipe_name: Recipe name (resolved to ID if provided)
            recipe_id: Recipe ID; if given with recipe_name, both must name
                       the same recipe
            day: Date for this meal (YYYY-MM-DD format). Defaults to today
            meal_type: Name of a meal plan section configured in Grocy
                       (e.g. "Breakfast", "Dinner"). Leave empty for no
                       section. An unknown name is an error that lists the
                       available sections.
            servings: Servings to plan; defaults to the recipe's base servings

        Returns:
            status "success" with the new entry as get_meal_plan lists it:
            id, day, type, recipe_id, recipe_name, recipe_servings,
            section_id and section_name (null without a section). Or status
            "error" with error, matches and suggestion (plus
            available_sections for an unknown meal_type)
        """
        if not day:
            day = datetime.now().strftime("%Y-%m-%d")

        resolved_recipe = resolve_recipe(client, recipe_id, recipe_name)
        if not resolved_recipe["ok"]:
            return {"status": "error", **resolution_error(resolved_recipe)}
        recipe_id = int(resolved_recipe["id"])

        section_id = -1  # Grocy's built-in "no section"
        section_name = None
        if meal_type:
            sections = [
                s
                for s in client.get("/api/objects/meal_plan_sections")
                if s.get("name")
            ]
            resolved_section = resolve_by_name(
                sections,
                meal_type,
                entity_label="meal plan section",
                reject_low_confidence=True,
            )
            if not resolved_section["ok"]:
                return {
                    "status": "error",
                    **resolution_error(resolved_section),
                    "available_sections": [s["name"] for s in sections],
                    "suggestion": (
                        "Use one of available_sections, leave meal_type empty, "
                        "or create the section in Grocy first"
                    ),
                }
            section_id = int(resolved_section["id"])
            section_name = resolved_section["name"]

        recipe = client.get(f"/api/objects/recipes/{recipe_id}")
        if servings is None:
            servings = int(recipe.get("base_servings") or 1)
        if servings <= 0:
            return {"status": "error", "error": "servings must be greater than 0"}

        body = {
            "type": "recipe",
            "recipe_id": recipe_id,
            "recipe_servings": servings,
            "day": day,
            "section_id": section_id,
        }

        try:
            created = client.post("/api/objects/meal_plan", body)
            return {
                "status": "success",
                "id": int(created["created_object_id"]),
                **body,
                "recipe_name": recipe["name"],
                "section_name": section_name,
            }
        except Exception as e:
            log.error("Failed to create meal plan entry: %s", e)
            return {"status": "error", "error": str(e)}

    @mcp.tool(annotations=DESTRUCTIVE)
    def delete_meal_plan_entry(meal_plan_id: int) -> dict[str, Any]:
        """
        Remove a meal from the meal plan.

        Args:
            meal_plan_id: The ID of the meal plan entry to remove

        Returns:
            Confirmation that the entry was deleted
        """
        try:
            client.delete(f"/api/objects/meal_plan/{meal_plan_id}")
            return {
                "status": "success",
                "message": f"Meal plan entry {meal_plan_id} deleted",
            }
        except Exception as e:
            log.error("Failed to delete meal plan entry: %s", e)
            return {"status": "error", "error": str(e)}
