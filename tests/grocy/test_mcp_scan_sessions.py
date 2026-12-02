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
            for pid, amount in ((scanned, 3.0), (skipped, 2.0)):
                purchase = await call_tool(
                    "purchase_product", product_id=pid, amount=amount, location_id=int(counted["id"])
                )
                assert purchase.get("status") == "success", purchase

            locations = (await scan_api.get("locations")).json()
            assert {"id": int(counted["id"]), "name": counted["name"]} in locations

            session = await _post(scan_api, "sessions", {"location_id": int(counted["id"])})
            sid = session["id"]
            for barcode, delta in ((code, 1), (code, 1), (unknown, 1), (unknown, -1), (unknown, 1)):
                session = await _post(scan_api, f"sessions/{sid}/scans", {"barcode": barcode, "delta": delta})
            assert {(l["barcode"], l["count"], l["product_name"]) for l in session["lines"]} == {
                (code, 2, scanned_name),
                (unknown, 1, None),
            }

            still_open = await call_tool("get_scan_session")
            assert still_open["open_sessions"] == [
                {"session_id": sid, "location_name": counted["name"]}
            ]

            closed = await _post(scan_api, f"sessions/{sid}/close", {})
            assert closed["closed_at"]
            late = await scan_api.post(f"sessions/{sid}/scans", json={"barcode": code})
            assert late.status_code == 409

            summary = await call_tool("get_scan_session")
            assert summary["session_id"] == sid
            [line] = summary["products"]
            assert (line["product_id"], line["scans"], line["counted"], line["current"], line["change"]) == (
                scanned, 2, 2.0, 3.0, -1.0
            )
            assert summary["unknown_barcodes"] == [{"barcode": unknown, "scans": 1}]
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
    async def test_new_session_replaces_the_old_one_of_its_location(self, scan_api, two_locations):
        counted, other = two_locations
        first = await _post(scan_api, "sessions", {"location_id": int(counted["id"])})
        elsewhere = await _post(scan_api, "sessions", {"location_id": int(other["id"])})
        second = await _post(scan_api, "sessions", {"location_id": int(counted["id"])})

        assert scan_sessions.get_session(first["id"]) is None
        assert scan_sessions.get_session(second["id"]) is not None
        assert scan_sessions.get_session(elsewhere["id"]) is not None

    @pytest.mark.asyncio
    async def test_scanner_page_is_served(self, scan_api):
        res = await scan_api.get("http://test/scan")
        assert res.status_code == 200
        assert "BarcodeDetector" in res.text
