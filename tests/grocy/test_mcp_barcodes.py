"""Barcodes: add, look up by barcode, list per product, remove."""

from __future__ import annotations

import time

import pytest

from grocy_mcp.utils.barcodes import gtin_check_digit_ok


def _valid_gtin13() -> str:
    body = "2" + str(time.time_ns())[-11:]
    return next(body + d for d in "0123456789" if gtin_check_digit_ok(body + d))


@pytest.fixture
def two_products(create_product_api, api_delete, name_factory):
    """Two products; Grocy deletes their barcodes with them."""
    a = create_product_api(name_factory("barcode-sauce"))
    b = create_product_api(name_factory("barcode-dupe"))
    yield a, b
    for product in (a, b):
        api_delete(f"/api/objects/products/{product['id']}")


@pytest.mark.asyncio
async def test_add_lookup_list_and_remove(
    call_tool, api_get, two_products, default_qu_id, name_factory
):
    a, _ = two_products
    alias = f"shop:{name_factory('Smoky Sauce')}"
    ean = _valid_gtin13()
    units = api_get("/api/objects/quantity_units")
    other_unit = next(u for u in units if int(u["id"]) != default_qu_id)

    added = await call_tool(
        "add_product_barcode",
        product_name=a["name"],
        barcode=f"  {alias} ",
        amount=2,
        note="smoky",
    )
    assert added["status"] == "success", added
    assert added["product_name"] == a["name"]
    assert added["barcode"]["barcode"] == alias  # trimmed
    assert added["barcode"]["amount"] == 2
    assert added["barcode"]["qu_id"] == default_qu_id  # stock unit by default
    assert added["barcode"]["note"] == "smoky"

    added_ean = await call_tool(
        "add_product_barcode",
        product_id=int(a["id"]),
        barcode=ean,
        amount=500,
        unit_name=other_unit["name"],
    )
    assert added_ean["status"] == "success", added_ean
    assert added_ean["barcode"]["qu_id"] == int(other_unit["id"])
    assert added_ean["barcode"]["qu_name"] == other_unit["name"]

    found = (await call_tool("get_products", barcode=f" {alias.upper()} "))["items"]
    assert [p["id"] for p in found] == [int(a["id"])]
    assert {b["barcode"]: b["amount"] for b in found[0]["barcodes"]} == {
        alias: 2,
        ean: 500,
    }
    assert set(found[0]["barcodes"][0]) == {
        "id",
        "barcode",
        "amount",
        "qu_id",
        "qu_name",
        "note",
        "store_id",
        "store_name",
    }

    detailed = (await call_tool("get_products", query=a["name"], details=True))["items"]
    assert len(detailed[0]["barcodes"]) == 2
    plain = (await call_tool("get_products", query=a["name"]))["items"]
    assert "barcodes" not in plain[0]

    removed = await call_tool("remove_product_barcode", barcode=alias.lower())
    assert removed["status"] == "success", removed
    assert removed["product_id"] == int(a["id"])
    assert await call_tool("get_products", barcode=alias) == {"total": 0, "items": []}
    missing = await call_tool("remove_product_barcode", barcode=alias)
    assert missing["status"] == "error"


@pytest.mark.asyncio
async def test_barcode_on_same_product_is_not_duplicated(
    call_tool, api_get, two_products, name_factory
):
    a, _ = two_products
    alias = f"shop:{name_factory('Oat Drink')}"
    first = await call_tool("add_product_barcode", product_id=int(a["id"]), barcode=alias)
    assert first["status"] == "success", first

    again = await call_tool(
        "add_product_barcode", product_id=int(a["id"]), barcode=alias.upper()
    )
    assert again["status"] == "unchanged", again
    rows = api_get(
        "/api/objects/product_barcodes", params={"query[]": f"product_id={a['id']}"}
    )
    assert len(rows) == 1

    sized = await call_tool(
        "add_product_barcode", product_id=int(a["id"]), barcode=alias, amount=250, note="ja!"
    )
    assert sized["status"] == "updated", sized
    assert (sized["barcode"]["amount"], sized["barcode"]["note"]) == (250, "ja!")
    [row] = api_get("/api/objects/product_barcodes", params={"query[]": f"product_id={a['id']}"})
    assert (float(row["amount"]), row["note"], int(row["qu_id"])) == (250.0, "ja!", int(a["qu_id_stock"]))

    same = await call_tool("add_product_barcode", product_id=int(a["id"]), barcode=alias, amount=250)
    assert same["status"] == "unchanged", same


@pytest.mark.asyncio
async def test_barcode_on_other_product_names_it(
    call_tool, api_get, two_products, name_factory
):
    a, b = two_products
    alias = f"shop:{name_factory('BBQ')}"
    await call_tool("add_product_barcode", product_id=int(b["id"]), barcode=alias)

    # A different spelling would pass Grocy's case-sensitive UNIQUE constraint.
    result = await call_tool(
        "add_product_barcode", product_id=int(a["id"]), barcode=alias.lower()
    )
    assert result["status"] == "error", result
    assert b["name"] in result["error"]
    assert result["existing_product"] == {"id": int(b["id"]), "name": b["name"]}
    rows = api_get(
        "/api/objects/product_barcodes", params={"query[]": f"product_id={a['id']}"}
    )
    assert rows == []


@pytest.mark.asyncio
async def test_wrong_gtin_check_digit_is_rejected(call_tool, api_get, two_products):
    a, _ = two_products
    ean = _valid_gtin13()
    wrong = ean[:-1] + str((int(ean[-1]) + 1) % 10)

    result = await call_tool("add_product_barcode", product_id=int(a["id"]), barcode=wrong)
    assert result["status"] == "error", result
    assert "check digit" in result["error"]
    assert await call_tool("get_products", barcode=wrong) == {"total": 0, "items": []}


@pytest.mark.asyncio
async def test_inner_whitespace_is_collapsed(call_tool, two_products, name_factory):
    a, _ = two_products
    alias = f"shop:{name_factory('FETA')} 45%"
    spaced = alias.replace(" ", "   ")

    added = await call_tool("add_product_barcode", product_id=int(a["id"]), barcode=spaced)
    assert added["status"] == "success", added
    assert added["barcode"]["barcode"] == alias

    found = (await call_tool("get_products", barcode=spaced))["items"]
    assert [p["id"] for p in found] == [int(a["id"])]
    removed = await call_tool("remove_product_barcode", barcode=spaced)
    assert removed["status"] == "success", removed


@pytest.mark.asyncio
async def test_barcode_store_set_and_cleared(
    call_tool, api_get, api_post, api_delete, two_products, name_factory
):
    a, _ = two_products
    store_name = name_factory("Corner Shop")
    store_id = int(api_post("/api/objects/shopping_locations", {"name": store_name})["created_object_id"])
    try:
        code = f"shop:{name_factory('Hot Sauce')}"
        added = await call_tool(
            "add_product_barcode", product_name=a["name"], barcode=code, store_name=store_name
        )
        assert added["status"] == "success", added
        assert added["barcode"]["store_id"] == store_id
        assert added["barcode"]["store_name"] == store_name

        listed = await call_tool("get_products", barcode=code)
        assert listed["items"][0]["barcodes"][0]["store_name"] == store_name

        cleared = await call_tool(
            "add_product_barcode", product_name=a["name"], barcode=code, store_name=""
        )
        assert cleared["status"] == "updated", cleared
        assert cleared["barcode"]["id"] == added["barcode"]["id"]
        assert cleared["barcode"]["store_id"] is None
        row = api_get(f"/api/objects/product_barcodes/{added['barcode']['id']}")
        assert row["shopping_location_id"] is None

        unknown = await call_tool(
            "add_product_barcode", product_name=a["name"], barcode=code, store_name="No Such Store"
        )
        assert unknown["status"] == "error", unknown
        assert store_name in unknown["suggestions"]
    finally:
        api_delete(f"/api/objects/shopping_locations/{store_id}")
