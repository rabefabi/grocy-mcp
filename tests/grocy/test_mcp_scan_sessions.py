"""Scan sessions: scanner HTTP API -> get_scan_session -> set_stock_amount."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from grocy_mcp import scan_sessions
from grocy_mcp.config import get_settings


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
