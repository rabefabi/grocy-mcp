"""check_receipt and purchase_receipt: receipt import with receipt aliases (ADR-059).

Every test uses its own store name, so the receipt aliases (`<store>:<text>`)
of one test never resolve lines of another. Receipt lines are invented.
"""

from __future__ import annotations

from typing import Any

import pytest

from grocy_mcp.tools.receipts import alias_for


def _unit_id(api_get, name: str) -> int:
    units = [u for u in api_get("/api/objects/quantity_units") if u["name"] == name]
    if not units:
        pytest.skip(f"No quantity unit named {name!r} in the test instance")
    return int(units[0]["id"])


@pytest.fixture
def make_product(api_get, api_post, api_delete, default_location_id, name_factory):
    """Create a product with stock and purchase unit by name; deleted after the test.

    The name gets a unique suffix; use the returned product's name.
    Grocy creates factor-1 conversions between purchase and stock unit by
    itself; with ``pack_factor`` they are replaced by 1 purchase unit =
    pack_factor stock units.
    """
    created: list[int] = []

    def _make(
        name: str,
        stock_unit: str = "piece",
        purchase_unit: str | None = None,
        pack_factor: float | None = None,
        parent_id: int | None = None,
    ) -> dict[str, Any]:
        stock = _unit_id(api_get, stock_unit)
        purchase = _unit_id(api_get, purchase_unit) if purchase_unit else stock
        body: dict[str, Any] = {
            "name": name_factory(name),
            "qu_id_stock": stock,
            "qu_id_purchase": purchase,
            "qu_id_consume": stock,
            "default_best_before_days": 0,
            "location_id": default_location_id,
        }
        if parent_id is not None:
            body["parent_product_id"] = parent_id
        pid = int(api_post("/api/objects/products", body)["created_object_id"])
        created.append(pid)
        if pack_factor is not None:
            # Deleting a conversion deletes its inverse too, so list again each time.
            while convs := [
                c
                for c in api_get("/api/objects/quantity_unit_conversions")
                if c["product_id"] == pid
            ]:
                api_delete(f"/api/objects/quantity_unit_conversions/{convs[0]['id']}")
            api_post(
                "/api/objects/quantity_unit_conversions",
                {
                    "from_qu_id": purchase,
                    "to_qu_id": stock,
                    "factor": pack_factor,
                    "product_id": pid,
                },
            )
        return api_get(f"/api/objects/products/{pid}")

    yield _make
    for pid in reversed(created):
        api_delete(f"/api/objects/products/{pid}")


@pytest.fixture
def store(api_get, api_delete, name_factory):
    """A unique store name; the Grocy store of that name is deleted after the test."""
    name = name_factory("Shop")
    yield name
    for s in api_get("/api/objects/shopping_locations"):
        if s["name"].casefold() == name.casefold():
            api_delete(f"/api/objects/shopping_locations/{s['id']}")


def _stock(api_get, product_id: int) -> list[dict[str, Any]]:
    return api_get("/api/objects/stock", params={"query[]": f"product_id={product_id}"})


def _barcodes(api_get, product_id: int) -> list[dict[str, Any]]:
    return api_get(
        "/api/objects/product_barcodes", params={"query[]": f"product_id={product_id}"}
    )


def _line(result: dict[str, Any], number: int) -> dict[str, Any]:
    return next(line for line in result["lines"] if line["line"] == number)


def test_alias_value_lowercases_store_and_collapses_whitespace():
    assert alias_for(" REWE ", "  BIO  FETA   45% ") == "rewe:BIO FETA 45%"


async def test_known_alias_with_package_amount_and_skipped_deposit(
    call_tool, api_get, api_post, make_product, store
):
    feta = make_product("Feta", stock_unit="g")
    api_post(
        "/api/objects/product_barcodes",
        {
            "product_id": feta["id"],
            "barcode": alias_for(store, "GREEK FETA"),
            "qu_id": feta["qu_id_stock"],
            "amount": 200,
        },
    )
    lines = [
        {"text": "greek  feta", "price": 6.00, "quantity": 3},
        {"text": "DEPOSIT 0,25", "price": 0.25, "skip": True},
    ]

    plan = await call_tool("check_receipt", store=store, total=6.25, lines=lines)
    assert plan["ok"] is True, plan
    first = _line(plan, 1)
    assert first["status"] == "alias"
    assert first["product_id"] == feta["id"] and first["product_name"] == feta["name"]
    assert first["amount"] == 600 and first["unit_name"] == "g"
    assert _line(plan, 2)["status"] == "skipped"
    assert plan["sum"] == {"lines": 6.25, "total": 6.25, "difference": 0.0, "ok": True}
    assert _stock(api_get, feta["id"]) == []  # check_receipt books nothing

    result = await call_tool(
        "purchase_receipt", store=store, total=6.25, lines=lines, note="Shop 2026-01-02"
    )
    assert result["status"] == "booked", result
    assert result["store_created"] is True
    assert result["aliases_learned"] == []
    entries = _stock(api_get, feta["id"])
    assert sum(float(e["amount"]) for e in entries) == 600
    assert {e["note"] for e in entries} == {"Shop 2026-01-02"}
    assert float(entries[0]["price"]) == pytest.approx(0.01)
    assert {e["shopping_location_id"] for e in entries} == {result["store"]["id"]}


async def test_receipt_alias_notes_and_last_purchase_unit_prices(
    call_tool, api_get, api_post, make_product, store
):
    jar = make_product("Willow jar", stock_unit="g")
    pear = make_product("Copper pear")
    pouch = make_product("Meadow pouch", stock_unit="g")
    alias_note = "Orchard series, 200 g jar"
    receipt_note = "Fictional Market 2026-04-18"
    for product, text, package, note in (
        (jar, "WILLOW JAR", 200, alias_note),
        (pear, "COPPER PEAR", 1, None),
    ):
        body = {
            "product_id": product["id"],
            "barcode": alias_for(store, text),
            "qu_id": product["qu_id_stock"],
            "amount": package,
        }
        if note is not None:
            body["note"] = note
        api_post("/api/objects/product_barcodes", body)

    products = [jar, pear, pouch]
    lines = [
        {"text": "willow  jar", "price": 6.00, "quantity": 3},
        {"text": "COPPER PEAR", "price": 3.50, "quantity": 2},
        {
            "text": "MEADOW POUCH",
            "price": 8.40,
            "quantity": 2,
            "product_id": pouch["id"],
            "amount": 800,
        },
    ]
    before = [_barcodes(api_get, p["id"]) for p in products]
    plan = await call_tool("check_receipt", store=store, total=17.90, lines=lines)
    assert plan["ok"] is True, plan
    assert [line["amount"] for line in plan["lines"]] == [600, 2, 800]
    assert [_barcodes(api_get, p["id"]) for p in products] == before
    assert all(not _stock(api_get, p["id"]) for p in products)

    booked = await call_tool(
        "purchase_receipt", store=store, total=17.90, lines=lines, note=receipt_note
    )
    assert booked["status"] == "booked", booked
    assert "alias_errors" not in booked, booked
    assert [entry["alias"] for entry in booked["aliases_learned"]] == [
        alias_for(store, "MEADOW POUCH")
    ]
    for product, stock_note, amount, stock_price, alias_price, saved_note in (
        (jar, f"{alias_note} · {receipt_note}", 600, 0.01, 2.00, alias_note),
        (pear, receipt_note, 2, 1.75, 1.75, None),
        (pouch, receipt_note, 800, 0.0105, 4.20, None),
    ):
        [entry] = _stock(api_get, product["id"])
        assert entry["note"] == stock_note
        assert float(entry["amount"]) == amount
        assert float(entry["price"]) == pytest.approx(stock_price)
        [barcode] = _barcodes(api_get, product["id"])
        assert float(barcode["last_price"]) == pytest.approx(alias_price)
        assert (barcode.get("note") or None) == saved_note


async def test_assigned_line_learns_alias_and_next_receipt_resolves_it(
    call_tool, api_get, make_product, store
):
    milk = make_product("Milk", stock_unit="ml")
    line = {"text": "UHT MILK 1.5", "price": 12.00, "quantity": 12}

    plan = await call_tool("check_receipt", store=store, total=12.0, lines=[line])
    assert plan["ok"] is False
    assert _line(plan, 1)["status"] == "unknown"

    assigned = {**line, "product_name": milk["name"].upper(), "amount": 12000}
    plan = await call_tool("check_receipt", store=store, total=12.0, lines=[assigned])
    assert plan["ok"] is True, plan
    first = _line(plan, 1)
    assert first["status"] == "assigned" and first["product_id"] == milk["id"]
    assert first["learns_alias"] == alias_for(store, "UHT MILK 1.5")

    first_receipt = await call_tool(
        "purchase_receipt", store=store, total=12.0, lines=[assigned]
    )
    assert first_receipt["status"] == "booked", first_receipt
    assert first_receipt["store_created"] is True
    assert [a["alias"] for a in first_receipt["aliases_learned"]] == [
        alias_for(store, "UHT MILK 1.5")
    ]
    [barcode] = _barcodes(api_get, milk["id"])
    assert barcode["qu_id"] == milk["qu_id_stock"] and float(barcode["amount"]) == 1000

    check = await call_tool(
        "check_receipt", store=f" {store.upper()} ", total=0.0, lines=[]
    )
    assert check["store_exists"] is True

    second_receipt = await call_tool(
        "purchase_receipt",
        store=store.upper(),
        total=6.0,
        lines=[{"text": "uht milk 1.5", "price": 6.0, "quantity": 6}],
    )
    assert second_receipt["status"] == "booked", second_receipt
    assert second_receipt["store_created"] is False
    assert second_receipt["store"]["id"] == first_receipt["store"]["id"]
    assert second_receipt["booked"][0]["amount"] == 6000
    assert sum(float(e["amount"]) for e in _stock(api_get, milk["id"])) == 18000
    assert len(_barcodes(api_get, milk["id"])) == 1


async def test_piece_line_without_alias_uses_purchase_conversion(
    call_tool, make_product, store
):
    eggs = make_product("Eggs", stock_unit="piece", purchase_unit="pack", pack_factor=10)
    plan = await call_tool(
        "check_receipt",
        store=store,
        total=5.0,
        lines=[{"text": "EGGS L", "price": 5.0, "quantity": 2, "product_name": eggs["name"]}],
    )
    assert _line(plan, 1)["amount"] == 20, plan


async def test_piece_line_of_product_stocked_in_g_needs_package_size(
    call_tool, make_product, store
):
    cheese = make_product("Cheese", stock_unit="g")
    line = {"text": "CHEESE SLICES", "price": 1.99, "product_name": cheese["name"]}
    plan = await call_tool("check_receipt", store=store, total=1.99, lines=[line])
    assert plan["ok"] is False
    assert "package size" in _line(plan, 1)["issue"]
    assert "remembered" in _line(plan, 1)["issue"]
    plan = await call_tool(
        "check_receipt", store=store, total=1.99, lines=[{**line, "remember_alias": False}]
    )
    assert "remembered" not in _line(plan, 1)["issue"]

    plan = await call_tool(
        "check_receipt", store=store, total=1.99, lines=[{**line, "amount": 150}]
    )
    assert plan["ok"] is True, plan
    assert _line(plan, 1)["amount"] == 150


async def test_kg_line_needs_conversion_then_books(
    call_tool, api_get, api_post, make_product, store
):
    banana = make_product("Banana", stock_unit="piece")
    line = {
        "text": "BANANAS",
        "price": 2.40,
        "quantity": 1.2,
        "unit": "kg",
        "product_name": banana["name"],
    }

    plan = await call_tool("check_receipt", store=store, total=2.4, lines=[line])
    assert plan["ok"] is False
    first = _line(plan, 1)
    assert first["status"] == "needs_conversion"
    assert "kg" in first["issue"] and "piece" in first["issue"]

    rejected = await call_tool("purchase_receipt", store=store, total=2.4, lines=[line])
    assert rejected["status"] == "rejected"
    assert _stock(api_get, banana["id"]) == []

    api_post(
        "/api/objects/quantity_unit_conversions",
        {
            "from_qu_id": _unit_id(api_get, "kg"),
            "to_qu_id": banana["qu_id_stock"],
            "factor": 6,
            "product_id": banana["id"],
        },
    )
    result = await call_tool("purchase_receipt", store=store, total=2.4, lines=[line])
    assert result["status"] == "booked", result
    assert result["booked"][0]["amount"] == pytest.approx(7.2)
    [barcode] = _barcodes(api_get, banana["id"])
    assert barcode["barcode"] == alias_for(store, "BANANAS")
    assert barcode["amount"] is None  # weight lines remember the product only


async def test_kg_line_for_product_stocked_in_kg(call_tool, make_product, store):
    pumpkin = make_product("Pumpkin", stock_unit="kg")
    plan = await call_tool(
        "check_receipt",
        store=store,
        total=3.02,
        lines=[
            {
                "text": "PUMPKIN",
                "price": 3.02,
                "quantity": 1.379,
                "unit": "kg",
                "product_name": pumpkin["name"],
            }
        ],
    )
    assert plan["ok"] is True, plan
    assert _line(plan, 1)["amount"] == pytest.approx(1.379)


async def test_sum_mismatch_books_nothing(call_tool, api_get, make_product, store):
    oats = make_product("Oats")
    lines = [
        {"text": "OAT FLAKES", "price": 1.69, "product_name": oats["name"]},
        {"text": "BAG FEE", "price": 0.20, "skip": True},
    ]
    result = await call_tool("purchase_receipt", store=store, total=1.99, lines=lines)
    assert result["status"] == "rejected"
    assert result["sum"]["ok"] is False
    assert result["sum"]["difference"] == pytest.approx(0.10)
    assert _stock(api_get, oats["id"]) == []
    assert _barcodes(api_get, oats["id"]) == []
    stores = [
        s for s in api_get("/api/objects/shopping_locations") if s["name"] == store
    ]
    assert stores == []


async def test_unknown_line_returns_candidates(call_tool, make_product, name_factory, store):
    jam = make_product("Zorbleberry jam")
    name = jam["name"]
    plan = await call_tool(
        "check_receipt",
        store=store,
        total=2.49,
        lines=[{"text": "ZORBLEBERRY JAM", "price": 2.49}],
    )
    first = _line(plan, 1)
    assert first["status"] == "unknown"
    assert first["issue"]
    assert {"id": jam["id"], "name": name} in [
        {"id": c["id"], "name": c["name"]} for c in first["candidates"]
    ]
    assert len(first["candidates"]) <= 3


async def test_remember_alias_false_and_bare_number_learn_nothing(
    call_tool, api_get, make_product, store
):
    wafers = make_product("Wafers")
    lines = [
        {"text": "Mixed varieties", "price": 2.35, "product_name": wafers["name"], "remember_alias": False},
        {"text": "0", "price": 1.40, "product_name": wafers["name"]},
    ]
    result = await call_tool("purchase_receipt", store=store, total=3.75, lines=lines)
    assert result["status"] == "booked", result
    assert result["aliases_learned"] == []
    assert _barcodes(api_get, wafers["id"]) == []


async def test_alias_of_another_product_blocks_assignment(
    call_tool, api_post, make_product, store
):
    quince = make_product("Quince")
    papaya = make_product("Papaya")
    api_post(
        "/api/objects/product_barcodes",
        {"product_id": quince["id"], "barcode": alias_for(store, "GOLDEN FRUIT")},
    )
    line = {"text": "GOLDEN FRUIT", "price": 1.0, "product_name": papaya["name"]}
    plan = await call_tool("check_receipt", store=store, total=1.0, lines=[line])
    assert plan["ok"] is False
    assert quince["name"] in _line(plan, 1)["issue"]

    plan = await call_tool(
        "check_receipt", store=store, total=1.0, lines=[{**line, "remember_alias": False}]
    )
    assert plan["ok"] is True, plan


async def test_shopping_list_reduced_and_deleted_including_parent(
    call_tool, api_get, api_post, api_delete, make_product, store
):
    fruit = make_product("Fruit")
    apple = make_product("Apple", parent_id=int(fruit["id"]))
    pear = make_product("Pear")
    rows = []
    for product, amount in ((fruit, 5), (apple, 2), (pear, 5)):
        rows.append(
            int(
                api_post(
                    "/api/objects/shopping_list",
                    {"product_id": product["id"], "amount": amount, "shopping_list_id": 1},
                )["created_object_id"]
            )
        )
    try:
        result = await call_tool(
            "purchase_receipt",
            store=store,
            total=4.0,
            lines=[
                {"text": "APPLES", "price": 3.0, "quantity": 3, "product_name": apple["name"]},
                {"text": "PEAR", "price": 1.0, "quantity": 2, "product_name": pear["name"]},
            ],
        )
        assert result["status"] == "booked", result
        left = {
            int(r["product_id"]): float(r["amount"])
            for r in api_get("/api/objects/shopping_list")
            if int(r["id"]) in rows
        }
        assert left == {int(fruit["id"]): 4, int(pear["id"]): 3}
        changes = {c["product_name"]: c for c in result["shopping_list"]}
        assert changes[apple["name"]]["left"] == 0
        assert changes[fruit["name"]]["left"] == 4
        assert changes[pear["name"]]["left"] == 3
        assert {c["unit_name"] for c in result["shopping_list"]} == {"piece"}
    finally:
        for row in api_get("/api/objects/shopping_list"):
            if int(row["id"]) in rows:
                api_delete(f"/api/objects/shopping_list/{row['id']}")


async def test_kg_line_with_placeholder_conversion_needs_real_one(
    call_tool, api_get, make_product, store
):
    # Purchase unit kg: Grocy creates a 1:1 kg <-> piece conversion by itself.
    melon = make_product("Melon", stock_unit="piece", purchase_unit="kg")
    line = {
        "text": "MELON",
        "price": 3.0,
        "quantity": 1.5,
        "unit": "kg",
        "product_name": melon["name"],
    }
    plan = await call_tool("check_receipt", store=store, total=3.0, lines=[line])
    first = _line(plan, 1)
    assert first["status"] == "needs_conversion", plan
    assert "placeholder" in first["issue"]

    fixed = await call_tool(
        "create_quantity_unit_conversion",
        product_id=melon["id"],
        from_unit_name="kg",
        to_qu_id=melon["qu_id_stock"],
        factor=0.5,
    )
    assert fixed["status"] in ("success", "updated"), fixed
    plan = await call_tool("check_receipt", store=store, total=3.0, lines=[line])
    assert plan["ok"] is True, plan
    assert _line(plan, 1)["amount"] == pytest.approx(0.75)


async def test_piece_line_with_placeholder_pack_conversion_warns(
    call_tool, api_get, make_product, store
):
    # Purchase unit pack: Grocy creates a 1:1 pack <-> piece conversion by itself.
    rolls = make_product("Rolls", stock_unit="piece", purchase_unit="pack")
    line = {"text": "ROLLS", "price": 2.0, "quantity": 2, "product_name": rolls["name"]}
    plan = await call_tool("check_receipt", store=store, total=2.0, lines=[line])
    assert plan["ok"] is True, plan
    first = _line(plan, 1)
    assert first["amount"] == 2 and "placeholder" in first["warning"]

    result = await call_tool("purchase_receipt", store=store, total=2.0, lines=[line])
    assert result["status"] == "booked", result
    [barcode] = _barcodes(api_get, rolls["id"])
    assert barcode["amount"] is None  # a placeholder is no package size to remember


async def test_kg_line_through_chained_placeholder_needs_real_conversion(
    call_tool, api_get, api_post, api_delete, make_product, store
):
    # Purchase unit g: Grocy adds a 1:1 g <-> piece placeholder. With a global
    # kg -> g conversion Grocy resolves kg -> piece = 1000 through it.
    kg, g = _unit_id(api_get, "kg"), _unit_id(api_get, "g")
    figs = make_product("Figs", stock_unit="piece", purchase_unit="g")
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
        line = {
            "text": "FRESH FIGS",
            "price": 2.0,
            "quantity": 0.5,
            "unit": "kg",
            "product_name": figs["name"],
        }
        plan = await call_tool("check_receipt", store=store, total=2.0, lines=[line])
        first = _line(plan, 1)
        assert first["status"] == "needs_conversion", plan
        assert "placeholder" in first["issue"]

        await call_tool(
            "create_quantity_unit_conversion",
            product_id=figs["id"],
            from_unit_name="kg",
            to_qu_id=figs["qu_id_stock"],
            factor=20,
        )
        plan = await call_tool("check_receipt", store=store, total=2.0, lines=[line])
        assert plan["ok"] is True, plan
        assert _line(plan, 1)["amount"] == pytest.approx(10)
    finally:
        if created is not None:
            api_delete(f"/api/objects/quantity_unit_conversions/{created}")


async def test_alias_in_placeholder_unit_needs_conversion(
    call_tool, api_post, make_product, store
):
    # Stocked in g, bought in packs: pack <-> g is Grocy's 1:1 placeholder.
    rice = make_product("Rice", stock_unit="g", purchase_unit="pack")
    api_post(
        "/api/objects/product_barcodes",
        {
            "product_id": rice["id"],
            "barcode": alias_for(store, "BASMATI RICE"),
            "qu_id": rice["qu_id_purchase"],
            "amount": 1,
        },
    )
    plan = await call_tool(
        "check_receipt", store=store, total=1.5, lines=[{"text": "BASMATI RICE", "price": 1.5}]
    )
    first = _line(plan, 1)
    assert first["status"] == "needs_conversion", plan
    assert "placeholder" in first["issue"] and "has no conversion" not in first["issue"]
    assert "create_quantity_unit_conversion" in first["issue"]


async def test_same_text_assigned_to_two_products_blocks_both(
    call_tool, api_get, make_product, store
):
    plums = make_product("Plums")
    kiwis = make_product("Kiwis")
    lines = [
        {"text": "EXOTIC FRUIT", "price": 1.0, "product_name": plums["name"]},
        {"text": "EXOTIC  FRUIT", "price": 2.0, "product_name": kiwis["name"]},
    ]
    plan = await call_tool("check_receipt", store=store, total=3.0, lines=lines)
    assert plan["ok"] is False
    assert "two products" in _line(plan, 1)["issue"]
    assert "two products" in _line(plan, 2)["issue"]

    lines[1]["remember_alias"] = False
    plan = await call_tool("check_receipt", store=store, total=3.0, lines=lines)
    assert plan["ok"] is True, plan


async def test_empty_store_is_rejected(call_tool, api_get, make_product):
    oats = make_product("Oats")
    lines = [{"text": "OAT FLAKES", "price": 1.0, "product_name": oats["name"]}]
    plan = await call_tool("check_receipt", store="  ", total=1.0, lines=lines)
    assert plan["ok"] is False and "store" in plan["error"]
    result = await call_tool("purchase_receipt", store="", total=1.0, lines=lines)
    assert result["status"] == "rejected", result
    assert _stock(api_get, oats["id"]) == []


async def test_tare_weight_product_is_not_supported(
    call_tool, client, make_product, store
):
    flour = make_product("Flour jar", stock_unit="g")
    client.put(
        f"/api/objects/products/{flour['id']}",
        json={"enable_tare_weight_handling": 1, "tare_weight": 300},
    ).raise_for_status()
    plan = await call_tool(
        "check_receipt",
        store=store,
        total=1.0,
        lines=[{"text": "FLOUR", "price": 1.0, "amount": 1000, "product_name": flour["name"]}],
    )
    assert plan["ok"] is False
    assert "tare" in _line(plan, 1)["issue"]


async def test_purchase_receipt_is_marked_destructive(mcp_app):
    tools = {t.name: t for t in await mcp_app.list_tools()}
    assert tools["purchase_receipt"].annotations.destructiveHint is True
