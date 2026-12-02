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


def _opened(api_get, product_id: int, location_id: int) -> float:
    return sum(
        float(e["amount"])
        for e in api_get(f"/api/stock/products/{product_id}/entries")
        if int(e["location_id"]) == location_id and int(e.get("open") or 0)
    )


class TestOpened:
    @pytest.mark.asyncio
    async def test_marks_exactly_the_opened_amount(
        self, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations
    ):
        counted, _ = two_locations
        loc = int(counted["id"])
        product_id = None
        try:
            product_id = int(create_product_api(name_factory("opened"))["id"])
            await call_tool("purchase_product", product_id=product_id, amount=3, location_id=loc)

            half = await call_tool(
                "set_stock_amount", location_id=loc,
                items=[{"product_id": product_id, "amount": 2.5, "opened": 0.5}],
            )
            assert half["status"] == "booked", half
            assert half["items"][0]["opened"] == 0.5
            assert _amounts(api_get, product_id) == {loc: 2.5}
            assert _opened(api_get, product_id, loc) == 0.5

            again = await call_tool(
                "set_stock_amount", location_id=loc,
                items=[{"product_id": product_id, "amount": 2.5, "opened": 0.5}],
            )
            assert again["items"][0]["change"] == 0
            assert _opened(api_get, product_id, loc) == 0.5

            closed = await call_tool(
                "set_stock_amount", location_id=loc,
                items=[{"product_id": product_id, "amount": 2.5, "opened": 0}],
            )
            assert closed["status"] == "booked", closed
            assert _opened(api_get, product_id, loc) == 0
            assert _amounts(api_get, product_id) == {loc: 2.5}
        finally:
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")

    @pytest.mark.asyncio
    async def test_leaves_marks_when_opening_would_move_the_stock(
        self, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations
    ):
        counted, consume = two_locations
        loc = int(counted["id"])
        product_id = None
        try:
            product_id = int(create_product_api(name_factory("move-on-open"))["id"])
            await call_tool(
                "update_product", product_id=product_id, move_on_open=True,
                default_consume_location_id=int(consume["id"]),
            )
            result = await call_tool(
                "set_stock_amount", location_id=loc,
                items=[{"product_id": product_id, "amount": 2, "opened": 0.5}],
            )
            assert result["status"] == "booked", result
            assert "note" in result["items"][0]
            assert _amounts(api_get, product_id) == {loc: 2.0}
            assert _opened(api_get, product_id, loc) == 0
        finally:
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")

    @pytest.mark.asyncio
    async def test_books_amount_when_product_cannot_be_opened(
        self, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations, client
    ):
        counted, _ = two_locations
        loc = int(counted["id"])
        ids = []
        try:
            closed_only = int(create_product_api(name_factory("no-open"))["id"])
            ids.append(closed_only)
            client.put(f"/api/objects/products/{closed_only}", json={"disable_open": 1}).raise_for_status()
            other = int(create_product_api(name_factory("after-no-open"))["id"])
            ids.append(other)
            result = await call_tool(
                "set_stock_amount", location_id=loc,
                items=[{"product_id": closed_only, "amount": 2, "opened": 0.5},
                       {"product_id": other, "amount": 1}],
            )
            assert result["status"] == "booked", result
            assert "note" in result["items"][0]
            assert _amounts(api_get, closed_only) == {loc: 2.0}
            assert _amounts(api_get, other) == {loc: 1.0}
        finally:
            for pid in ids:
                api_delete(f"/api/objects/products/{pid}")
