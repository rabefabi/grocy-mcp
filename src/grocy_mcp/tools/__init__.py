"""MCP tools for Grocy."""

from __future__ import annotations

import functools
import logging
from typing import TYPE_CHECKING, Any, Callable

from ..client import GrocyAPIError, GrocyUnavailableError

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")

from . import (
    documents,
    inventory,
    lookups,
    meal_plans,
    openfoodfacts,
    products,
    receipts,
    recipes,
    scan,
    shopping,
)


def register_all(mcp: FastMCP, client: GrocyClient) -> None:
    """Register all Grocy MCP tools."""
    lookups.register(mcp, client)
    products.register(mcp, client)
    openfoodfacts.register(mcp, client)
    inventory.register(mcp, client)
    shopping.register(mcp, client)
    recipes.register(mcp, client)
    meal_plans.register(mcp, client)
    receipts.register(mcp, client)
    scan.register(mcp, client)
    documents.register(mcp, client)


def grocy_error_result(exc: Exception) -> dict[str, Any]:
    """A tool result for a Grocy error no tool handled itself."""
    unavailable = isinstance(exc, GrocyUnavailableError) or (
        isinstance(exc, GrocyAPIError) and exc.response.status_code >= 500
    )
    result: dict[str, Any] = {"status": "error", "error": str(exc)}
    if unavailable:
        result["suggestion"] = "Grocy is not reachable or failed; try again in a moment"
    return result


def _guard(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (GrocyAPIError, GrocyUnavailableError) as exc:
            log.error("%s failed: %s", fn.__name__, exc)
            return grocy_error_result(exc)

    return wrapper


def guard_tools(mcp: FastMCP) -> None:
    """Return Grocy errors that escape a tool as status "error", not an MCP error."""
    for tool in mcp._tool_manager.list_tools():
        if not tool.is_async:
            tool.fn = _guard(tool.fn)
