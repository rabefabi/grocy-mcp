"""conversion_factors drops Grocy's 1:1 placeholder conversions, also inside chains.

Grocy creates a product-specific 1:1 conversion (and its inverse) for a
purchase or consume unit that differs from the stock unit (ADR-057).
"""

from __future__ import annotations

import pytest

from grocy_mcp.client import GrocyClient
from grocy_mcp.utils.units import conversion_factors


@pytest.fixture
def grocy(grocy_url, grocy_api_token) -> GrocyClient:
    return GrocyClient(base_url=grocy_url, api_token=grocy_api_token)


@pytest.fixture
def unit_ids(api_get) -> dict[str, int]:
    return {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}


@pytest.fixture
def piece_product_bought_in_g(api_post, api_delete, unit_ids, default_location_id, name_factory):
    """Stocked in pieces, purchase unit g: Grocy adds a 1:1 g <-> piece placeholder."""
    pid = int(
        api_post(
            "/api/objects/products",
            {
                "name": name_factory("Placeholder probe"),
                "qu_id_stock": unit_ids["piece"],
                "qu_id_purchase": unit_ids["g"],
                "qu_id_consume": unit_ids["piece"],
                "location_id": default_location_id,
            },
        )["created_object_id"]
    )
    yield pid
    api_delete(f"/api/objects/products/{pid}")


def test_direct_placeholder_is_no_factor(grocy, unit_ids, piece_product_bought_in_g):
    pid = piece_product_bought_in_g
    factors = conversion_factors(grocy, pid)
    assert (pid, unit_ids["g"], unit_ids["piece"]) not in factors
    assert (pid, unit_ids["piece"], unit_ids["g"]) not in factors


def test_chain_through_placeholder_is_no_factor(
    grocy, api_get, api_post, api_delete, unit_ids, piece_product_bought_in_g
):
    pid = piece_product_bought_in_g
    kg, g, piece = unit_ids["kg"], unit_ids["g"], unit_ids["piece"]
    existing = [
        c
        for c in api_get("/api/objects/quantity_unit_conversions")
        if c["product_id"] is None and {c["from_qu_id"], c["to_qu_id"]} == {kg, g}
    ]
    created = None
    if not existing:
        created = api_post(
            "/api/objects/quantity_unit_conversions",
            {"from_qu_id": kg, "to_qu_id": g, "factor": 1000},
        )["created_object_id"]
    try:
        factors = conversion_factors(grocy, pid)
        assert factors[(pid, kg, g)] == 1000  # the global conversion itself is real
        assert (pid, kg, piece) not in factors  # kg -> g -> piece runs through the placeholder
    finally:
        if created is not None:
            # Deleting a conversion deletes its inverse too.
            api_delete(f"/api/objects/quantity_unit_conversions/{created}")
