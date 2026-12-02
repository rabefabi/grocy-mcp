from __future__ import annotations

from typing import Any

import pytest


def _amounts(api_get, product_id: int) -> dict[int, float]:
    rows = api_get(f"/api/stock/products/{product_id}/locations")
    return {int(r["location_id"]): float(r["amount"]) for r in rows}


@pytest.fixture
def two_locations(api_get) -> tuple[dict[str, Any], dict[str, Any]]:
    locations = api_get("/api/objects/locations")
    if len(locations) < 2:
        pytest.skip("Two storage locations required; seed data required")
    return locations[0], locations[1]


class TestSetStockAmount:
    @pytest.mark.asyncio
    async def test_changes_only_the_counted_location(
        self, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations
    ):
        counted, other = two_locations
        product_name = name_factory("inventory")
        product_id = None
        try:
            product_id = int(create_product_api(product_name)["id"])
            for amount, location in ((3.0, counted), (2.0, other)):
                purchase = await call_tool(
                    "purchase_product",
                    product_id=product_id,
                    amount=amount,
                    location_id=int(location["id"]),
                )
                assert purchase.get("status") == "success", purchase

            lower = await call_tool(
                "set_stock_amount",
                location_name=counted["name"],
                items=[{"product_name": product_name, "amount": 1}],
            )
            assert lower["status"] == "booked", lower
            assert (lower["items"][0]["before"], lower["items"][0]["after"]) == (3.0, 1.0)
            assert lower["items"][0]["change"] == -2.0
            assert _amounts(api_get, product_id) == {
                int(counted["id"]): 1.0,
                int(other["id"]): 2.0,
            }

            higher = await call_tool(
                "set_stock_amount",
                location_id=int(counted["id"]),
                items=[{"product_id": product_id, "amount": 4}],
            )
            assert higher["status"] == "booked", higher
            assert _amounts(api_get, product_id) == {
                int(counted["id"]): 4.0,
                int(other["id"]): 2.0,
            }

            zero = await call_tool(
                "set_stock_amount",
                location_id=int(counted["id"]),
                items=[{"product_id": product_id, "amount": 0}],
            )
            assert zero["status"] == "booked", zero
            assert _amounts(api_get, product_id) == {int(other["id"]): 2.0}
        finally:
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")

    @pytest.mark.asyncio
    async def test_books_nothing_when_an_item_has_an_issue(
        self, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations
    ):
        counted, _ = two_locations
        product_name = name_factory("inventory-reject")
        product_id = None
        try:
            product_id = int(create_product_api(product_name)["id"])
            result = await call_tool(
                "set_stock_amount",
                location_id=int(counted["id"]),
                items=[
                    {"product_id": product_id, "amount": 5},
                    {"product_name": name_factory("no-such-product"), "amount": 1},
                    {"product_id": product_id, "amount": 1},
                ],
            )
            assert result["status"] == "rejected", result
            assert [i["item"] for i in result["items"]] == [2, 3]
            assert _amounts(api_get, product_id) == {}
        finally:
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")
