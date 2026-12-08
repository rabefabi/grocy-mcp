"""Tools reject arguments they do not take, naming the valid ones."""

from __future__ import annotations

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from grocy_mcp.app import create_app


async def test_every_tool_schema_forbids_additional_properties(monkeypatch):
    # Only tool metadata is read, so a dummy Grocy URL is enough (no instance needed).
    monkeypatch.setenv("GROCY_URL", "http://grocy.invalid")
    monkeypatch.setenv("GROCY_API_TOKEN", "dummy")
    monkeypatch.setattr("grocy_mcp.config._settings", None)
    tools = await create_app().list_tools()

    assert tools
    assert [t.name for t in tools if t.inputSchema.get("additionalProperties") is not False] == []


@pytest.mark.asyncio
async def test_get_stock_rejects_unknown_argument(call_tool):
    with pytest.raises(ToolError) as exc:
        await call_tool("get_stock", query="Kaffee")

    message = str(exc.value)
    assert "query" in message
    assert "Valid parameters:" in message
    assert "product_name" in message
    assert "Kaffee" not in message  # the input is not echoed


@pytest.mark.asyncio
async def test_products_tool_rejects_unknown_argument(call_tool):
    with pytest.raises(ToolError, match="update_product has no parameter stock_unit"):
        await call_tool("update_product", product_id=1, stock_unit="g")


@pytest.mark.asyncio
async def test_known_arguments_still_work(call_tool):
    result = await call_tool("get_stock", limit=1)
    assert "error" not in result, result
    result = await call_tool("get_products")  # no arguments at all
    assert "error" not in result, result
