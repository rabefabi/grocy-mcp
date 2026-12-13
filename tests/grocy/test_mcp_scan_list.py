"""The scan list: scanner HTTP API -> get_scan_list / book_scan_list_as_inventory."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from grocy_mcp import scan_sessions
from grocy_mcp.config import get_settings
from grocy_mcp.tools import openfoodfacts


@pytest.fixture
def scan_api(mcp_app, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))
    transport = httpx.ASGITransport(app=mcp_app.streamable_http_app())
    return httpx.AsyncClient(transport=transport, base_url="http://test/scan/api/")


@pytest.fixture
def two_locations(api_get) -> tuple[dict[str, Any], dict[str, Any]]:
    locations = api_get("/api/objects/locations")
    if len(locations) < 2:
        pytest.skip("Two storage locations required; seed data required")
    return locations[0], locations[1]


@pytest.fixture
def new_location(api_post, api_delete, name_factory):
    """A location of its own: an inventory touches every product stocked there."""
    created: list[int] = []

    def _make() -> dict[str, Any]:
        name = name_factory("shelf")
        loc_id = int(api_post("/api/objects/locations", {"name": name})["created_object_id"])
        created.append(loc_id)
        return {"id": loc_id, "name": name}

    yield _make
    for loc_id in created:
        api_delete(f"/api/objects/locations/{loc_id}")


async def _post(api: httpx.AsyncClient, path: str, body: dict[str, Any]) -> dict[str, Any]:
    res = await api.post(path, json=body)
    assert res.status_code == 200, res.text
    return res.json()


async def _scan(api: httpx.AsyncClient, **line: Any) -> dict[str, Any]:
    return await _post(api, "list/lines", line)


class TestScanList:
    @pytest.mark.asyncio
    async def test_scan_list_collects_resolves_and_clears(
        self, scan_api, call_tool, api_delete, create_product_api, name_factory, two_locations, monkeypatch
    ):
        loc_a, loc_b = two_locations
        known_name = name_factory("list known")
        code, unknown, gone = f"TEST-{time.time_ns()}", f"UNKNOWN-{time.time_ns()}", f"GONE-{time.time_ns()}"
        typed = name_factory("Vanilla Mill")
        # The page looked the unknown barcode up already: its answer is in the cache.
        monkeypatch.setitem(
            openfoodfacts._barcode_cache, unknown,
            ({"status": "found", "product_name": "Cranberries", "brands": "ACME", "quantity": "200 g"}, None),
        )
        product_ids: list[int] = []
        try:
            known = int(create_product_api(known_name)["id"])
            product_ids.append(known)
            added = await call_tool("add_product_barcode", barcode=code, product_id=known)
            assert added.get("status") == "success", added
            for amount, location in ((2.0, loc_a), (3.0, loc_b)):
                purchase = await call_tool(
                    "purchase_product", product_id=known, amount=amount, location_id=int(location["id"])
                )
                assert purchase.get("status") == "success", purchase

            empty = await call_tool("get_scan_list")
            assert empty["products"] == [] and "suggestion" in empty

            page = await _post(scan_api, "list", {})
            assert (page["id"], page["lines"]) == ("list", [])
            for barcode in (code, code, unknown, gone):
                await _scan(scan_api, barcode=barcode, delta=1)
            await _scan(scan_api, name=typed, delta=1)
            await _scan(scan_api, barcode=unknown, label=" cranberries ")
            page = await _scan(scan_api, barcode=gone, remove=True)
            assert {l["key"]: l["count"] for l in page["lines"]} == {
                f"b:{code}": 2, f"b:{unknown}": 1, f"n:{typed.lower()}": 1,
            }
            assert (await scan_api.post("list/lines", json={"delta": 1})).status_code == 400

            result = await call_tool("get_scan_list")
            [product] = result["products"]
            assert (product["product_id"], product["product_name"], product["barcodes"], product["count"]) == (
                known, known_name, [code], 2
            )
            assert product["stock"]["amount"] == 5.0
            assert {(l["location_id"], l["amount"]) for l in product["stock"]["locations"]} == {
                (int(loc_a["id"]), 2.0), (int(loc_b["id"]), 3.0)
            }
            assert result["unknown_barcodes"] == [{
                "barcode": unknown, "count": 1, "label": "cranberries",
                "openfoodfacts": {"status": "found", "product_name": "Cranberries", "brands": "ACME", "quantity": "200 g"},
            }]
            [name] = result["unknown_names"]
            assert (name["name"], name["count"]) == (typed, 1)
            assert "cleared" not in result

            # Nothing on it was booked: clear alone is refused, so the agent asks first.
            refused = await call_tool("get_scan_list", clear=True)
            assert refused["cleared"] is False and "force=True" in refused["not_cleared"]
            assert len((await call_tool("get_scan_list"))["products"]) == 1

            # A typed name resolves on its own once a product carries it.
            product_ids.append(int(create_product_api(typed)["id"]))
            result = await call_tool("get_scan_list")
            assert result["unknown_names"] == [] and {p["product_name"] for p in result["products"]} == {known_name, typed}

            cleared = await call_tool("get_scan_list", clear=True, force=True)
            assert cleared["cleared"] is True and cleared["products"] == result["products"]
            assert (await call_tool("get_scan_list"))["products"] == []
            # An empty list clears without force.
            assert (await call_tool("get_scan_list", clear=True))["cleared"] is True

            # New list on the page empties it as well.
            await _scan(scan_api, barcode=code, delta=1)
            assert (await _post(scan_api, "list", {"restart": True}))["lines"] == []
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_scan_list_consume_open_undo(
        self, scan_api, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations
    ):
        loc, _ = two_locations
        name = name_factory("list book")
        code, unknown = f"TEST-{time.time_ns()}", f"UNKNOWN-{time.time_ns()}"
        product_ids: list[int] = []
        stock = lambda: float(api_get(f"/api/stock/products/{product_ids[0]}")["stock_amount"])  # noqa: E731
        try:
            product_ids.append(int(create_product_api(name)["id"]))
            added = await call_tool("add_product_barcode", barcode=code, product_id=product_ids[0])
            assert added.get("status") == "success", added
            purchase = await call_tool(
                "purchase_product", product_id=product_ids[0], amount=5.0, location_id=int(loc["id"])
            )
            assert purchase.get("status") == "success", purchase

            await _post(scan_api, "list", {"restart": True})
            for barcode in (code, code, unknown):
                await _scan(scan_api, barcode=barcode, delta=1)

            # Consume: two scans, two packages; the line leaves the list, the unknown one is skipped.
            done = await _post(scan_api, "list/book", {"action": "consume", "keys": [f"b:{code}", f"b:{unknown}"]})
            [booked] = done["booked"]
            assert (booked["key"], booked["amount"], bool(booked["transaction_id"])) == (f"b:{code}", 2.0, True)
            assert [s["key"] for s in done["skipped"]] == [f"b:{unknown}"]
            assert [l["key"] for l in done["list"]["lines"]] == [f"b:{unknown}"]
            assert stock() == 3.0

            # Undo puts the stock and the line back.
            undone = await _post(scan_api, "list/undo", {"items": [booked]})
            assert undone["failed"] == []
            assert {l["key"]: l["count"] for l in undone["list"]["lines"]} == {f"b:{unknown}": 1, f"b:{code}": 2}
            assert stock() == 5.0

            # Open marks the packages opened.
            opened = await _post(scan_api, "list/book", {"action": "open", "keys": [f"b:{code}"]})
            assert [b["key"] for b in opened["booked"]] == [f"b:{code}"]
            assert float(api_get(f"/api/stock/products/{product_ids[0]}")["stock_amount_opened"]) == 2.0
            await _post(scan_api, "list/undo", {"items": opened["booked"]})
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_book_takes_the_started_package_first(
        self, scan_api, call_tool, api_get, api_delete, create_product_api, name_factory, two_locations
    ):
        loc_a, _ = two_locations
        code = f"TEST-{time.time_ns()}"
        key = f"b:{code}"
        pid = int(create_product_api(name_factory("list started"))["id"])
        stock = lambda: float(api_get(f"/api/stock/products/{pid}")["stock_amount"])  # noqa: E731
        try:
            added = await call_tool("add_product_barcode", barcode=code, product_id=pid)
            assert added.get("status") == "success", added
            purchase = await call_tool("purchase_product", product_id=pid, amount=2.6, location_id=int(loc_a["id"]))
            assert purchase.get("status") == "success", purchase
            body = {"action": "consume", "keys": [key]}

            [line] = (await _scan(scan_api, barcode=code, delta=2))["lines"]
            assert line["consume"]["amount"] == 1.6
            assert [(s["amount"], s["opened"]) for s in line["stock"]] == [(2.6, 0)]
            preview = await _post(scan_api, "list/book", {**body, "preview": True})
            assert (preview["booked"][0]["amount"], stock()) == (1.6, 2.6)
            done = await _post(scan_api, "list/book", body)
            assert (done["booked"][0]["packages"], stock()) == (1.6, 1.0)

            # Opened counts unopened stock only; once all is open there is none.
            await _scan(scan_api, barcode=code, delta=1)
            await _post(scan_api, "list/book", {"action": "open", "keys": [key]})
            [line] = (await _scan(scan_api, barcode=code, delta=1))["lines"]
            assert line["open"] == {"reason": "already open"}

            # More scanned than there is: what is there; then nothing, and the line stays.
            await _scan(scan_api, barcode=code, count=3)
            done = await _post(scan_api, "list/book", body)
            assert (done["booked"][0]["amount"], stock()) == (1.0, 0.0)
            await _scan(scan_api, barcode=code, delta=1)
            empty = await _post(scan_api, "list/book", body)
            assert empty["skipped"][0]["reason"] == "no stock"
            assert [l["key"] for l in empty["list"]["lines"]] == [key]
        finally:
            api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_book_an_amount_without_package_size(
        self, scan_api, call_tool, api_get, api_post, api_delete, name_factory, two_locations
    ):
        """A spice stocked and bought in g: one scan has no amount, so the page asks for it."""
        units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
        if not {"g", "kg"} <= units.keys():
            pytest.skip("Units g and kg required; seed data required")
        g = units["g"]
        pid = int(api_post("/api/objects/products", {
            "name": name_factory("spice"), "location_id": int(two_locations[0]["id"]),
            "qu_id_stock": g, "qu_id_purchase": g, "qu_id_consume": g,
        })["created_object_id"])
        key = f"p:{pid}"
        # A conversion for all products makes g a measure: 1 g is no package.
        conversion = api_post(
            "/api/objects/quantity_unit_conversions", {"from_qu_id": units["kg"], "to_qu_id": g, "factor": 1000}
        )["created_object_id"]
        try:
            purchase = await call_tool(
                "purchase_product", product_id=pid, amount=20.0, location_id=int(two_locations[0]["id"])
            )
            assert purchase.get("status") == "success", purchase
            [line] = (await _scan(scan_api, product_id=pid, delta=1))["lines"]
            assert (line["per_package"], line["stock_amount"], line["unit_name"]) == (None, None, "g")

            plain = await _post(scan_api, "list/book", {"action": "consume", "keys": [key]})
            assert plain["booked"] == [] and plain["skipped"][0]["reason"] == "package size unknown"
            for bad in ({key: 0}, {key: -1}, {key: "x"}, {key: "nan"}, [1]):
                res = await scan_api.post(
                    "list/book", json={"action": "consume", "keys": [key], "amounts": bad}
                )
                assert res.status_code == 400, bad

            opened = await _post(scan_api, "list/book", {"action": "open", "keys": [key], "amounts": {key: 5}})
            assert (await scan_api.get(f"stock/{pid}")).json() == {"amount": 20, "unopened": 15}
            await _post(scan_api, "list/undo", {"items": opened["booked"]})

            done = await _post(scan_api, "list/book", {"action": "consume", "keys": [key], "amounts": {key: 2.5}})
            assert (done["booked"][0]["amount"], done["list"]["lines"]) == (2.5, [])
            assert (await scan_api.get(f"stock/{pid}")).json()["amount"] == 17.5
            undone = await _post(scan_api, "list/undo", {"items": done["booked"]})
            assert [(l["key"], l["count"]) for l in undone["list"]["lines"]] == [(key, 1)]
            assert (await scan_api.get(f"stock/{pid}")).json()["amount"] == 20
        finally:
            api_delete(f"/api/objects/quantity_unit_conversions/{conversion}")
            api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_stored_inventory_sessions_are_dropped(self, scan_api, call_tool):
        path = Path(get_settings().data_dir) / "scan_sessions.json"
        line = {"barcode": "TEST-KEEP", "count": 1.0, "amount": None}
        path.write_text(json.dumps({
            "list": {"id": "list", "location_id": None, "location_name": None, "created_at": "2026-12-07T10:00:00+00:00",
                     "closed_at": None, "lines": {"b:TEST-KEEP": line}},
            "abc123": {"id": "abc123", "location_id": 1, "location_name": "Fridge", "created_at": "2026-12-07T09:00:00+00:00",
                       "closed_at": "2026-12-07T09:30:00+00:00", "lines": {"b:TEST-OLD": line}},
        }))

        result = await call_tool("get_scan_list")
        assert [u["barcode"] for u in result["unknown_barcodes"]] == ["TEST-KEEP"]
        assert list(json.loads(path.read_text())) == ["list"]
        page = await _scan(scan_api, barcode="TEST-KEEP", delta=1)
        assert [(l["key"], l["count"]) for l in page["lines"]] == [("b:TEST-KEEP", 2.0)]

    @pytest.mark.asyncio
    async def test_product_line_by_id_needs_an_existing_product(
        self, scan_api, create_product_api, api_delete, name_factory
    ):
        """The page sends a scanned Grocycode as a product ID; its label can outlive the product."""
        name = name_factory("labelled jar")
        pid = int(create_product_api(name)["id"])
        try:
            for _ in range(2):
                page = await _scan(scan_api, product_id=pid, delta=1)
            [line] = page["lines"]
            assert (line["key"], line["product_name"], line["count"], line["stock_amount"]) == (
                f"p:{pid}", name, 2, 2
            )
        finally:
            api_delete(f"/api/objects/products/{pid}")
        res = await scan_api.post("list/lines", json={"product_id": pid, "delta": 1})
        assert res.status_code == 404 and str(pid) in res.json()["error"]
        # A line left over from the deleted product can still be removed.
        assert (await _scan(scan_api, product_id=pid, remove=True))["lines"] == []

    @pytest.mark.asyncio
    async def test_off_hint_for_a_misread_barcode(self, scan_api):
        res = await scan_api.get("off/4000000000001")  # wrong check digit: no lookup
        assert res.json()["status"] == "invalid_barcode"

    @pytest.mark.asyncio
    async def test_scanner_page_is_served(self, scan_api, create_product_api, api_delete, name_factory):
        res = await scan_api.get("http://test/scan")
        assert res.status_code == 200
        assert "BarcodeDetector" in res.text
        assert "__VERSION__" not in res.text and "#scanner-page" in res.text
        assert "Inventory…" not in res.text
        # No redirect: behind Home Assistant Ingress it would drop the path prefix.
        assert (await scan_api.get("http://test/scan/")).status_code == 200
        pid = int(create_product_api(name_factory("page product"))["id"])
        try:
            assert pid in {p["id"] for p in (await scan_api.get("products")).json()}
        finally:
            api_delete(f"/api/objects/products/{pid}")


class TestInventoryFromScanList:
    @pytest.mark.asyncio
    async def test_preview_issues_then_booking(
        self, scan_api, call_tool, api_get, api_post, api_delete, create_product_api, name_factory,
        new_location, two_locations,
    ):
        shelf, other = new_location(), two_locations[0]
        units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
        if not {"g", "kg"} <= units.keys():
            pytest.skip("Units g and kg required; seed data required")
        g, kg = units["g"], units["kg"]
        code, flour_code, unknown = f"TEST-{time.time_ns()}", f"FLOUR-{time.time_ns()}", f"UNKNOWN-{time.time_ns()}"
        product_ids: list[int] = []
        here = lambda pid: sum(  # noqa: E731
            float(e["amount"]) for e in api_get(f"/api/stock/locations/{shelf['id']}/entries")
            if int(e["product_id"]) == pid
        )
        try:
            scanned = int(create_product_api(name_factory("scanned"))["id"])
            gone = int(create_product_api(name_factory("gone"))["id"])
            # Flour in g; its barcode says 1 kg: a product conversion makes that 1000 g.
            flour = int(api_post("/api/objects/products", {
                "name": name_factory("flour"), "qu_id_stock": g, "qu_id_purchase": g, "qu_id_consume": g,
                "location_id": shelf["id"],
            })["created_object_id"])
            product_ids += [scanned, gone, flour]
            api_post("/api/objects/quantity_unit_conversions",
                     {"product_id": flour, "from_qu_id": kg, "to_qu_id": g, "factor": 1000})
            api_post("/api/objects/product_barcodes", {"product_id": flour, "barcode": flour_code, "amount": 1, "qu_id": kg})
            assert (await call_tool("add_product_barcode", barcode=code, product_id=scanned)).get("status") == "success"
            for pid, amount, loc in ((scanned, 3.0, shelf), (gone, 2.0, shelf), (scanned, 4.0, other), (flour, 200.0, shelf)):
                purchase = await call_tool("purchase_product", product_id=pid, amount=amount, location_id=int(loc["id"]))
                assert purchase.get("status") == "success", purchase

            await _post(scan_api, "list", {"restart": True})
            empty = await call_tool("book_scan_list_as_inventory", location_id=shelf["id"])
            assert "error" in empty

            for barcode in (code, code, flour_code, unknown):
                await _scan(scan_api, barcode=barcode, delta=1)
            await _scan(scan_api, barcode=flour_code, count=1.5)

            preview = await call_tool("book_scan_list_as_inventory", location_name=shelf["name"])
            assert preview["status"] == "preview"
            assert preview["location"] == {"id": shelf["id"], "name": shelf["name"]}
            lines = {p["product_id"]: p for p in preview["products"]}
            assert (lines[scanned]["counted"], lines[scanned]["current"], lines[scanned]["change"]) == (2.0, 3.0, -1.0)
            assert lines[scanned]["elsewhere"] == [{"location_name": other["name"], "amount": 4.0}]
            assert lines[flour]["scans"] == [{"barcode": flour_code, "count": 1.5, "package_size": 1000.0}]
            assert (lines[flour]["counted"], lines[flour]["opened"], lines[flour]["change"]) == (1500.0, 500.0, 1300.0)
            assert [(m["product_id"], m["current"], m["after"]) for m in preview["not_scanned"]] == [(gone, 2.0, None)]
            assert {i["issue"] for i in preview["issues"]} == {"unknown_barcode", "not_scanned"}

            # Issues left: nothing is booked, nothing leaves the list.
            rejected = await call_tool("book_scan_list_as_inventory", location_id=shelf["id"], confirm=True)
            assert rejected["status"] == "rejected"
            assert here(scanned) == 3.0 and len(scan_sessions.scan_list()["lines"]) == 3

            # A skip that matches nothing is an issue too.
            typo = await call_tool("book_scan_list_as_inventory", location_id=shelf["id"], skip=["NOPE-1"], not_scanned="zero")
            assert {i["issue"] for i in typo["issues"]} == {"unknown_barcode", "skip"}

            booked = await call_tool(
                "book_scan_list_as_inventory", location_id=shelf["id"], skip=[unknown], not_scanned="zero", confirm=True
            )
            assert booked["status"] == "booked", booked
            assert {(i["product_id"], i["after"]) for i in booked["items"]} == {(scanned, 2.0), (flour, 1500.0), (gone, 0.0)}
            assert (here(scanned), here(flour), here(gone)) == (2.0, 1500.0, 0.0)
            flour_entries = [e for e in api_get(f"/api/stock/locations/{shelf['id']}/entries") if int(e["product_id"]) == flour]
            assert sum(float(e["amount"]) for e in flour_entries if int(e["open"])) == 500.0
            # Stock elsewhere stays; booked lines left the list, the skipped one stays.
            assert float(api_get(f"/api/stock/products/{scanned}")["stock_amount"]) == 6.0
            assert (booked["removed_from_list"], booked["left_on_list"]) == (2, 1)
            assert list(scan_sessions.scan_list()["lines"]) == [f"b:{unknown}"]
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_amounts_resolve_package_sizes_and_keep_leaves_not_scanned(
        self, scan_api, call_tool, api_get, api_post, api_delete, create_product_api, name_factory, new_location,
    ):
        """A product bought in g with a barcode without amount: no package size until amounts gives one."""
        shelf = new_location()
        units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
        if not {"g", "kg"} <= units.keys():
            pytest.skip("Units g and kg required; seed data required")
        g, kg = units["g"], units["kg"]
        code = f"TEST-{time.time_ns()}"
        conversion_id = None
        product_ids: list[int] = []
        here = lambda pid: sum(  # noqa: E731
            float(e["amount"]) for e in api_get(f"/api/stock/locations/{shelf['id']}/entries")
            if int(e["product_id"]) == pid
        )
        try:
            # A conversion for all products marks g as a measure unit: 1 g is no package.
            conversion_id = int(api_post(
                "/api/objects/quantity_unit_conversions", {"from_qu_id": kg, "to_qu_id": g, "factor": 1000},
            )["created_object_id"])
            raisins = int(api_post("/api/objects/products", {
                "name": name_factory("raisins"), "qu_id_stock": g, "qu_id_purchase": g,
                "qu_id_consume": g, "location_id": shelf["id"],
            })["created_object_id"])
            kept, forgotten = (int(create_product_api(name_factory(n))["id"]) for n in ("kept", "forgotten"))
            product_ids += [raisins, kept, forgotten]
            api_post("/api/objects/product_barcodes", {"product_id": raisins, "barcode": code})
            purchase = await call_tool("purchase_product", product_id=kept, amount=2.0, location_id=shelf["id"])
            assert purchase.get("status") == "success", purchase

            await _post(scan_api, "list", {"restart": True})
            page = await _scan(scan_api, barcode=code, count=0.5)
            assert (page["lines"][0]["per_package"], page["lines"][0]["stock_amount"]) == (None, None)

            preview = await call_tool("book_scan_list_as_inventory", location_id=shelf["id"], not_scanned="keep")
            [product] = preview["products"]
            assert (product["counted"], product["change"]) == (None, None)
            [issue] = preview["issues"]
            assert (issue["issue"], issue["product_id"], issue["barcodes"]) == ("package_size", raisins, [code])
            assert preview["not_scanned"][0]["after"] == 2.0

            booked = await call_tool(
                "book_scan_list_as_inventory",
                location_id=shelf["id"],
                not_scanned="keep",
                amounts=[
                    {"product_id": raisins, "amount": 0.125, "unit": "kg", "opened": 0.125},
                    {"product_id": forgotten, "amount": 3},
                ],
                confirm=True,
            )
            assert booked["status"] == "booked", booked
            assert (here(raisins), here(kept), here(forgotten)) == (125.0, 2.0, 3.0)
            assert booked["removed_from_list"] == 1 and booked["left_on_list"] == 0

            # Corrections must resolve too.
            await _scan(scan_api, barcode=code, delta=1)
            wrong = await call_tool(
                "book_scan_list_as_inventory", location_id=shelf["id"], not_scanned="keep",
                amounts=[{"product_name": "no-such-product-xyz", "amount": 1}],
            )
            assert "amounts" in {i["issue"] for i in wrong["issues"]}
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")
            if conversion_id is not None:
                api_delete(f"/api/objects/quantity_unit_conversions/{conversion_id}")


class TestUpdateScanList:
    @pytest.mark.asyncio
    async def test_assign_count_remove_and_reject_all(
        self, scan_api, call_tool, api_delete, create_product_api, name_factory
    ):
        code, unknown = f"TEST-{time.time_ns()}", f"UNKNOWN-{time.time_ns()}"
        typed, dropped = name_factory("Breze"), name_factory("Nusskruste")
        product_ids: list[int] = []
        try:
            brezel_name, bread_name = name_factory("Brezel"), name_factory("Bread")
            brezel = int(create_product_api(brezel_name)["id"])
            bread = int(create_product_api(bread_name)["id"])
            product_ids += [brezel, bread]
            assert (await call_tool("add_product_barcode", barcode=code, product_id=bread)).get("status") == "success"

            await _post(scan_api, "list", {"restart": True})
            for line in ({"name": typed}, {"name": typed}, {"product_id": brezel}, {"barcode": code},
                         {"barcode": unknown}, {"name": dropped}):
                await _scan(scan_api, **line, delta=1)
            before = scan_sessions.scan_list()["lines"]

            # One invalid change rejects the whole call.
            rejected = await call_tool("update_scan_list", changes=[
                {"name": typed, "product_name": brezel_name},
                {"barcode": unknown, "product_name": brezel_name},
                {"name": "no-such-line", "remove": True},
                {"barcode": code, "count": 1, "remove": True},
            ])
            assert rejected["status"] == "rejected"
            errors = {r["change"]: r.get("error") for r in rejected["changes"]}
            assert errors[1] is None and "add_product_barcode" in errors[2]
            assert "No line" in errors[3] and "exactly one" in errors[4]
            assert scan_sessions.scan_list()["lines"] == before
            assert {n["name"] for n in rejected["unknown_names"]} == {typed, dropped}

            updated = await call_tool("update_scan_list", changes=[
                {"name": typed.upper(), "product_name": brezel_name},
                {"barcode": code, "count": 0.5},
                {"name": dropped, "remove": True},
            ])
            assert updated["status"] == "updated", updated
            assigned, counted, removed = updated["changes"]
            assert (assigned["result"], assigned["product_id"], assigned["merged"]) == ("assigned", brezel, True)
            assert (counted["result"], counted["count"]) == ("count_set", 0.5)
            assert removed["result"] == "removed"
            assert updated["unknown_names"] == []
            assert {p["product_id"]: p["count"] for p in updated["products"]} == {brezel: 3.0, bread: 0.5}
            # Stored as the page stores a product picked by name, so the page shows it the same way.
            page = await _post(scan_api, "list", {})
            assert {l["key"]: l["count"] for l in page["lines"]} == {
                f"p:{brezel}": 3.0, f"b:{code}": 0.5, f"b:{unknown}": 1.0,
            }

            # A product's line by product_id; count 0 removes it. Unknown products are refused.
            gone = await call_tool("update_scan_list", changes=[{"product_id": brezel, "count": 0}])
            assert gone["status"] == "updated" and gone["changes"][0]["result"] == "removed"
            assert f"p:{brezel}" not in scan_sessions.scan_list()["lines"]
            await _scan(scan_api, name=typed, delta=1)
            missing = await call_tool("update_scan_list", changes=[{"name": typed, "product_id": 999999999}])
            assert missing["status"] == "rejected" and "999999999" in missing["changes"][0]["error"]
            fresh = await call_tool("update_scan_list", changes=[{"name": typed, "product_id": bread}])
            assert fresh["changes"][0]["merged"] is False
            assert {p["product_id"]: p["count"] for p in fresh["products"]} == {bread: 1.5}
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")


class TestPackageSizeWarning:
    @pytest.mark.asyncio
    async def test_count_unit_package_against_openfoodfacts(
        self, scan_api, call_tool, api_get, api_post, api_delete, create_product_api, name_factory,
        new_location, monkeypatch,
    ):
        shelf = new_location()
        units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
        if "g" not in units:
            pytest.skip("Unit g required; seed data required")
        stamp = time.time_ns()
        cod_code, egg_code, multi_code, flour_code = (f"{p}-{stamp}" for p in ("COD", "EGG", "MULTI", "FLOUR"))
        product_ids: list[int] = []
        for code, quantity in ((cod_code, "300g"), (egg_code, "10 Eier"), (multi_code, "4 x 75 g"), (flour_code, "1 kg")):
            monkeypatch.setitem(
                openfoodfacts._barcode_cache, code, ({"status": "found", "product_name": "x", "quantity": quantity}, None)
            )
        try:
            cod, eggs, sticks = (int(create_product_api(name_factory(n))["id"]) for n in ("cod", "eggs", "sticks"))
            flour = int(api_post("/api/objects/products", {
                "name": name_factory("flour"), "qu_id_stock": units["g"], "qu_id_purchase": units["g"],
                "qu_id_consume": units["g"], "location_id": shelf["id"],
            })["created_object_id"])
            product_ids += [cod, eggs, sticks, flour]
            for code, pid, amount, unit in ((cod_code, cod, 1, ""), (egg_code, eggs, 3, ""),
                                            (multi_code, sticks, 4, ""), (flour_code, flour, 1000, "g")):
                added = await call_tool("add_product_barcode", barcode=code, product_id=pid, amount=amount, unit_name=unit)
                assert added.get("status") == "success", added

            await _post(scan_api, "list", {"restart": True})
            for code in (cod_code, egg_code, multi_code, flour_code):
                await _scan(scan_api, barcode=code, count=0.25 if code == cod_code else 1)

            preview = await call_tool("book_scan_list_as_inventory", location_id=shelf["id"], not_scanned="keep")
            assert preview["issues"] == []
            warnings = {w["product_id"]: w for w in preview["warnings"]}
            assert set(warnings) == {cod, eggs}
            assert (warnings[cod]["package_size"].split()[0], warnings[cod]["openfoodfacts_quantity"]) == ("1", "300g")
            assert "add_product_barcode" in warnings[eggs]["message"]

            # A correction in amounts settles the warning; warnings do not block the booking.
            corrected = await call_tool(
                "book_scan_list_as_inventory", location_id=shelf["id"], not_scanned="keep",
                amounts=[{"product_id": cod, "amount": 1}],
            )
            assert {w["product_id"] for w in corrected["warnings"]} == {eggs}
            booked = await call_tool(
                "book_scan_list_as_inventory", location_id=shelf["id"], not_scanned="keep",
                amounts=[{"product_id": cod, "amount": 1}], confirm=True,
            )
            assert booked["status"] == "booked", booked
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")
