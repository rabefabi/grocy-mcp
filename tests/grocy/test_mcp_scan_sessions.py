"""Scan sessions: scanner HTTP API -> get_scan_session -> set_stock_amount."""

from __future__ import annotations

import time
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


async def _post(api: httpx.AsyncClient, path: str, body: dict[str, Any]) -> dict[str, Any]:
    res = await api.post(path, json=body)
    assert res.status_code == 200, res.text
    return res.json()


class TestScanSessions:
    @pytest.mark.asyncio
    async def test_scan_summarize_book_delete(
        self, scan_api, call_tool, api_delete, create_product_api, name_factory, two_locations
    ):
        counted, other = two_locations
        scanned_name, skipped_name = name_factory("scanned"), name_factory("skipped")
        code, unknown = f"TEST-{time.time_ns()}", f"UNKNOWN-{time.time_ns()}"
        product_ids: list[int] = []
        try:
            scanned = int(create_product_api(scanned_name)["id"])
            skipped = int(create_product_api(skipped_name)["id"])
            product_ids += [scanned, skipped]
            added = await call_tool("add_product_barcode", barcode=code, product_id=scanned)
            assert added.get("status") == "success", added
            for pid, amount, location in ((scanned, 3.0, counted), (skipped, 2.0, counted), (scanned, 4.0, other)):
                purchase = await call_tool(
                    "purchase_product", product_id=pid, amount=amount, location_id=int(location["id"])
                )
                assert purchase.get("status") == "success", purchase

            locations = (await scan_api.get("locations")).json()
            assert {"id": int(counted["id"]), "name": counted["name"]} in locations

            session = await _post(scan_api, "sessions", {"location_id": int(counted["id"])})
            sid = session["id"]
            for barcode, delta in ((code, 1), (code, 1), (unknown, 1), (unknown, -1), (unknown, 1)):
                session = await _post(scan_api, f"sessions/{sid}/lines", {"barcode": barcode, "delta": delta})
            assert {(l["barcode"], l["count"], l["product_name"]) for l in session["lines"]} == {
                (code, 2, scanned_name),
                (unknown, 1, None),
            }

            await _post(scan_api, f"sessions/{sid}/lines", {"barcode": unknown, "label": " cranberries "})
            still_open = await call_tool("get_scan_session")
            assert still_open["open_sessions"] == [
                {"session_id": sid, "location_name": counted["name"]}
            ]

            closed = await _post(scan_api, f"sessions/{sid}/close", {})
            assert closed["closed_at"]
            late = await scan_api.post(f"sessions/{sid}/lines", json={"barcode": code, "delta": 1})
            assert late.status_code == 409

            summary = await call_tool("get_scan_session")
            assert summary["session_id"] == sid
            [line] = summary["products"]
            assert (line["product_id"], line["packages"], line["counted"], line["current"], line["change"]) == (
                scanned, 2, 2.0, 3.0, -1.0
            )
            assert summary["unknown_barcodes"] == [{"barcode": unknown, "count": 1, "label": "cranberries"}]
            assert line["elsewhere"] == [{"location_name": other["name"], "amount": 4.0}]
            assert skipped in [p["product_id"] for p in summary["not_scanned"]]

            wrong = await call_tool(
                "set_stock_amount",
                location_id=int(other["id"]),
                items=[{"product_id": scanned, "amount": 2}],
                scan_session_id=sid,
            )
            assert "error" in wrong and scan_sessions.get_session(sid) is not None

            booked = await call_tool(
                "set_stock_amount",
                location_id=int(counted["id"]),
                items=[{"product_id": scanned, "amount": 2}, {"product_id": skipped, "amount": 0}],
                scan_session_id=sid,
            )
            assert booked["status"] == "booked", booked
            assert booked["scan_session_deleted"] is True
            assert scan_sessions.get_session(sid) is None
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_opened_packages_and_products_without_barcode(
        self, scan_api, call_tool, api_get, api_post, api_delete, create_product_api, name_factory, two_locations
    ):
        counted, _ = two_locations
        flour_name, jar_name = name_factory("flour"), name_factory("jar")
        code = f"TEST-{time.time_ns()}"
        product_ids: list[int] = []
        try:
            flour = int(create_product_api(flour_name)["id"])
            jar = int(create_product_api(jar_name)["id"])
            product_ids += [flour, jar]
            # Package size on the barcode: one scan = 1000 stock units (e.g. g).
            qu_id = int(api_get(f"/api/objects/products/{flour}")["qu_id_stock"])
            api_post("/api/objects/product_barcodes", {"product_id": flour, "barcode": code, "amount": 1000, "qu_id": qu_id})

            sid = (await _post(scan_api, "sessions", {"location_id": int(counted["id"])}))["id"]
            await _post(scan_api, f"sessions/{sid}/lines", {"barcode": code, "delta": 1})
            await _post(scan_api, f"sessions/{sid}/lines", {"barcode": code, "count": 1.5})
            page = await _post(scan_api, f"sessions/{sid}/lines", {"product_id": jar, "delta": 1})
            by_key = {l["key"]: l for l in page["lines"]}
            assert (by_key[f"b:{code}"]["count"], by_key[f"b:{code}"]["per_package"], by_key[f"b:{code}"]["stock_amount"]) == (1.5, 1000.0, 1500.0)
            assert by_key[f"p:{jar}"]["product_name"] == jar_name

            await _post(scan_api, f"sessions/{sid}/lines", {"product_id": jar, "amount": 350})
            # A line set to 0 stays on the page but is left out of the summary;
            # remove drops it.
            zero, gone = f"ZERO-{time.time_ns()}", f"GONE-{time.time_ns()}"
            for barcode in (zero, gone):
                await _post(scan_api, f"sessions/{sid}/lines", {"barcode": barcode, "delta": 1})
            await _post(scan_api, f"sessions/{sid}/lines", {"barcode": zero, "delta": -1})
            page = await _post(scan_api, f"sessions/{sid}/lines", {"barcode": gone, "remove": True})
            assert {l["key"]: l["count"] for l in page["lines"]}.get(f"b:{zero}") == 0
            assert f"b:{gone}" not in {l["key"] for l in page["lines"]}
            await _post(scan_api, f"sessions/{sid}/close", {})
            summary = await call_tool("get_scan_session", session_id=sid)
            lines = {p["product_id"]: p for p in summary["products"]}
            assert (lines[flour]["packages"], lines[flour]["counted"], lines[flour]["opened"]) == (1.5, 1500.0, 500.0)
            assert (lines[jar]["counted"], lines[jar].get("entered_amount"), lines[jar]["barcodes"]) == (350.0, True, [])
            assert summary["unknown_barcodes"] == []

            # A typed name without product is reported for the assistant to resolve,
            # and resolves on its own once a product carries that name.
            sid2 = (await _post(scan_api, "sessions", {"location_id": int(counted["id"])}))["id"]
            typed = name_factory("Vanilla Mill")
            page = await _post(scan_api, f"sessions/{sid2}/lines", {"name": f" {typed} ", "delta": 1})
            assert [(l["key"], l["name"], l["product_name"]) for l in page["lines"]] == [(f"n:{typed.lower()}", typed, None)]
            await _post(scan_api, f"sessions/{sid2}/close", {})
            summary = await call_tool("get_scan_session", session_id=sid2)
            assert summary["unknown_names"] == [{"name": typed, "count": 1}]
            product_ids.append(int(create_product_api(typed)["id"]))
            summary = await call_tool("get_scan_session", session_id=sid2)
            assert summary["unknown_names"] == [] and [p["product_name"] for p in summary["products"]] == [typed]

            names = {p["name"] for p in (await scan_api.get("products")).json()}
            assert {flour_name, jar_name} <= names
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")

    @pytest.mark.asyncio
    async def test_new_session_replaces_the_old_one_of_its_location(self, scan_api, two_locations):
        counted, other = two_locations
        first = await _post(scan_api, "sessions", {"location_id": int(counted["id"])})
        elsewhere = await _post(scan_api, "sessions", {"location_id": int(other["id"])})
        second = await _post(scan_api, "sessions", {"location_id": int(counted["id"])})

        assert scan_sessions.get_session(first["id"]) is None
        assert scan_sessions.get_session(second["id"]) is not None
        assert scan_sessions.get_session(elsewhere["id"]) is not None

        # Wrong location picked: the session moves with its scans and replaces
        # the session that was open there.
        await _post(scan_api, f"sessions/{second['id']}/lines", {"barcode": "TEST-MOVE", "delta": 1})
        moved = await _post(scan_api, f"sessions/{second['id']}/location", {"location_id": int(other["id"])})
        assert (moved["location_id"], moved["location_name"]) == (int(other["id"]), other["name"])
        assert [l["barcode"] for l in moved["lines"]] == ["TEST-MOVE"]
        assert scan_sessions.get_session(elsewhere["id"]) is None

    @pytest.mark.asyncio
    async def test_off_hint_for_a_misread_barcode(self, scan_api):
        res = await scan_api.get("off/4000000000001")  # wrong check digit: no lookup
        assert res.json()["status"] == "invalid_barcode"

    @pytest.mark.asyncio
    async def test_scanner_page_is_served(self, scan_api):
        res = await scan_api.get("http://test/scan")
        assert res.status_code == 200
        assert "BarcodeDetector" in res.text
        assert "__VERSION__" not in res.text and "#scanner-page" in res.text
        # No redirect: behind Home Assistant Ingress it would drop the path prefix.
        assert (await scan_api.get("http://test/scan/")).status_code == 200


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
            assert (page["id"], page["location_id"], page["lines"]) == ("list", None, [])
            for barcode in (code, code, unknown, gone):
                await _post(scan_api, "sessions/list/lines", {"barcode": barcode, "delta": 1})
            await _post(scan_api, "sessions/list/lines", {"name": typed, "delta": 1})
            page = await _post(scan_api, "sessions/list/lines", {"barcode": gone, "remove": True})
            assert {l["key"]: l["count"] for l in page["lines"]} == {
                f"b:{code}": 2, f"b:{unknown}": 1, f"n:{typed.lower()}": 1,
            }

            # The list is no inventory session: never closed, never listed as one.
            assert (await scan_api.post("sessions/list/close", json={})).status_code == 404
            still = await call_tool("get_scan_session")
            assert all(s["session_id"] != "list" for s in still.get("open_sessions", []))
            assert "error" in await call_tool("get_scan_session", session_id="list")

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
                "barcode": unknown, "count": 1, "label": None,
                "openfoodfacts": {"status": "found", "product_name": "Cranberries", "brands": "ACME", "quantity": "200 g"},
            }]
            [name] = result["unknown_names"]
            assert (name["name"], name["count"]) == (typed, 1)
            assert "cleared" not in result

            # Reading does not use it up; clear returns it once more and empties it.
            cleared = await call_tool("get_scan_list", clear=True)
            assert cleared["cleared"] is True and cleared["products"] == result["products"]
            assert (await call_tool("get_scan_list"))["products"] == []

            # New list on the page empties it as well.
            await _post(scan_api, "sessions/list/lines", {"barcode": code, "delta": 1})
            assert (await _post(scan_api, "list", {"restart": True}))["lines"] == []
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")


    @pytest.mark.asyncio
    async def test_scan_list_consume_open_undo_and_move_to_inventory(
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
                await _post(scan_api, "sessions/list/lines", {"barcode": barcode, "delta": 1})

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

            # Inventory: the lines move into the location's open session; scans add up there.
            sid = (await _post(scan_api, "sessions", {"location_id": int(loc["id"])}))["id"]
            await _post(scan_api, f"sessions/{sid}/lines", {"barcode": code, "delta": 1})
            moved = await _post(
                scan_api, "list/inventory", {"location_id": int(loc["id"]), "keys": [f"b:{code}", f"b:{unknown}"]}
            )
            assert moved["list"]["lines"] == []
            assert moved["session"] == {"id": sid, "location_name": loc["name"]}
            session = (await scan_api.get(f"sessions/{sid}")).json()
            assert {l["key"]: l["count"] for l in session["lines"]} == {f"b:{code}": 3, f"b:{unknown}": 1}
        finally:
            for pid in product_ids:
                api_delete(f"/api/objects/products/{pid}")


class TestPackageSize:
    @pytest.mark.asyncio
    async def test_no_package_size_for_products_bought_by_measure(
        self, scan_api, call_tool, api_get, api_post, api_delete, name_factory, two_locations
    ):
        """A product bought in g, with a barcode without amount: 1 package is not 1 g."""
        counted, _ = two_locations
        units = {u["name"]: int(u["id"]) for u in api_get("/api/objects/quantity_units")}
        if not {"g", "kg"} <= units.keys():
            pytest.skip("Units g and kg required; seed data required")
        g, kg = units["g"], units["kg"]
        conversion_id = product_id = None
        code = f"TEST-{time.time_ns()}"
        try:
            # A conversion for all products marks g as a measure unit.
            conversion_id = int(api_post(
                "/api/objects/quantity_unit_conversions",
                {"from_qu_id": kg, "to_qu_id": g, "factor": 1000},
            )["created_object_id"])
            product_id = int(api_post("/api/objects/products", {
                "name": name_factory("raisins"), "qu_id_stock": g, "qu_id_purchase": g,
                "qu_id_consume": g, "location_id": int(counted["id"]),
            })["created_object_id"])
            api_post("/api/objects/product_barcodes", {"product_id": product_id, "barcode": code})

            sid = (await _post(scan_api, "sessions", {"location_id": int(counted["id"])}))["id"]
            page = await _post(scan_api, f"sessions/{sid}/lines", {"barcode": code, "count": 0.5})
            [line] = page["lines"]
            assert (line["per_package"], line["stock_amount"]) == (None, None)

            summary = await call_tool("get_scan_session", session_id=sid)
            [product] = summary["products"]
            assert product["counted"] is None and "issue" in product
        finally:
            if product_id is not None:
                api_delete(f"/api/objects/products/{product_id}")
            if conversion_id is not None:
                api_delete(f"/api/objects/quantity_unit_conversions/{conversion_id}")
