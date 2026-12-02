"""Grocy 5xx and connection errors reach the caller as status "error" without the URL."""

from __future__ import annotations

import httpx
import pytest

from grocy_mcp.app import create_app
from grocy_mcp.client import GrocyClient


def _app(monkeypatch, handler):
    # No Grocy needed: every request goes to the mock transport.
    monkeypatch.setenv("GROCY_URL", "http://grocy.invalid")
    monkeypatch.setenv("GROCY_API_TOKEN", "dummy")
    monkeypatch.setattr("grocy_mcp.config._settings", None)
    monkeypatch.setattr(
        GrocyClient,
        "_make_client",
        lambda self: httpx.Client(
            base_url=self._base_url, transport=httpx.MockTransport(handler)
        ),
    )
    return create_app()


async def _call(app, name, **kwargs):
    _content, meta = await app.call_tool(name, kwargs)
    return meta["result"] if set(meta) == {"result"} else meta


@pytest.mark.asyncio
async def test_bad_gateway_during_name_resolution(monkeypatch):
    app = _app(monkeypatch, lambda request: httpx.Response(502, text="<html>Bad Gateway</html>"))
    result = await _call(
        app,
        "create_quantity_unit_conversion",
        product_name="Tofu",
        from_unit_name="Pack",
        to_unit_name="g",
        factor=400,
    )
    assert result["status"] == "error", result
    assert "502" in result["error"]
    assert "grocy.invalid" not in result["error"]
    assert "suggestion" in result


@pytest.mark.asyncio
async def test_connection_refused(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("Connection refused", request=request)

    app = _app(monkeypatch, refuse)
    result = await _call(app, "get_stock")
    assert result["status"] == "error", result
    assert "not reachable" in result["error"]
    assert "grocy.invalid" not in result["error"]
