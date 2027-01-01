"""Unit tests for Grocy errors that escape a tool (no Grocy instance)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from grocy_mcp.client import GrocyAPIError, GrocyUnavailableError
from grocy_mcp.tools import guard_tools, register_all


def _unauthorized() -> Exception:
    request = httpx.Request("GET", "http://grocy/api/objects/products")
    return GrocyAPIError(
        "Grocy error 401: Unauthorized",
        request=request,
        response=httpx.Response(401, request=request),
    )


def _unreachable() -> Exception:
    return GrocyUnavailableError("Grocy is not reachable (ConnectError)")


class _FailingClient:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        raise self.error


@pytest.mark.parametrize("error", [_unauthorized(), _unreachable()], ids=["401", "down"])
@pytest.mark.parametrize(
    "tool", ["get_master_data", "get_products", "get_recipes", "get_shopping_list", "get_meal_plan"]
)
async def test_grocy_error_is_returned_as_status_error(tool: str, error: Exception) -> None:
    mcp = FastMCP("test")
    client: Any = _FailingClient(error)
    register_all(mcp, client)
    guard_tools(mcp)

    _content, result = await mcp.call_tool(tool, {})  # type: ignore[misc]
    result = result.get("result", result)

    assert result["status"] == "error"
    assert result["error"] == str(error)
