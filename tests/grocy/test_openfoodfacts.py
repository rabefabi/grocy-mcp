"""Open Food Facts lookup with the HTTP call replaced (no network, no Grocy instance)."""

from __future__ import annotations

from typing import Any

import pytest
from mcp.server.fastmcp import FastMCP

from grocy_mcp.tools import openfoodfacts


class _Response:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def json(self) -> dict[str, Any]:
        return self.data


@pytest.fixture
def lookup(monkeypatch):
    calls: list[str] = []
    product = {
        "code": "4006381333931",
        "product_name": "Oat drink",
        "brands": "Example Farm",
        "quantity": "1 l",
        "product_quantity": "1000",
        "product_quantity_unit": "ml",
        "nutriments": {"energy-kcal_100g": 46},
    }

    def fake_request(url: str, params: dict | None = None, timeout: int = 10):
        calls.append(url)
        if "search" in url:
            return _Response({"products": [product]}), None
        return _Response({"status": 1, "product": product}), None

    monkeypatch.setattr(openfoodfacts, "_make_request_with_retry", fake_request)
    app = FastMCP(name="test-off")
    openfoodfacts.register(app, None)  # type: ignore[arg-type]  # client unused

    async def _call(**kwargs: Any) -> dict[str, Any]:
        _content, meta = await app.call_tool("lookup_product_openfoodfacts", kwargs)
        return meta.get("result", meta)

    return _call, calls


PACKAGE = {
    "brands": "Example Farm",
    "quantity": "1 l",
    "product_quantity": "1000",
    "product_quantity_unit": "ml",
}


@pytest.mark.asyncio
async def test_barcode_lookup_returns_brand_and_package_size(lookup) -> None:
    call, _ = lookup
    result = await call(barcode="4006381333931")

    assert result["status"] == "found"
    assert {k: result[k] for k in PACKAGE} == PACKAGE
    assert result["calories_per_100g"] == 46


@pytest.mark.asyncio
async def test_search_results_carry_brand_and_package_size(lookup) -> None:
    call, _ = lookup
    result = await call(query="oat drink")

    first = result["products"][0]
    assert {k: first[k] for k in PACKAGE} == PACKAGE


@pytest.mark.asyncio
async def test_wrong_check_digit_is_reported_without_lookup(lookup) -> None:
    call, calls = lookup
    result = await call(barcode="4006381333932")

    assert result["status"] == "invalid_barcode"
    assert "check digit" in result["message"]
    assert calls == []


def test_barcode_lookups_are_cached(monkeypatch):
    """One request per barcode; a failure is not repeated for FAILURE_TTL."""
    from grocy_mcp.tools import openfoodfacts as off

    answers = {"111": {"status": "found"}, "222": {"status": "source_unavailable"}}
    calls: list[str] = []

    def fake(barcode: str):
        calls.append(barcode)
        return answers[barcode]

    monkeypatch.setattr(off, "_lookup_barcode_uncached", fake)
    monkeypatch.setattr(off, "_barcode_cache", {})
    clock = [1000.0]
    monkeypatch.setattr(off.time, "monotonic", lambda: clock[0])

    for _ in range(3):
        assert off.lookup_barcode("111")["status"] == "found"
        assert off.lookup_barcode("222")["status"] == "source_unavailable"
    assert calls == ["111", "222"]

    clock[0] += off.FAILURE_TTL + 1
    off.lookup_barcode("111")
    off.lookup_barcode("222")
    assert calls == ["111", "222", "222"]
