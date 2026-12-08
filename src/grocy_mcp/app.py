"""
Build and configure the FastMCP application.

Provides create_app() which wires up config, client, tools, and health —
the single place where everything is assembled.
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import ConfigDict, model_validator

from . import __version__, document_uploads, health, scan_sessions
from .client import GrocyClient
from .config import get_settings, setup_logging
from .tools import guard_tools, register_all

_INSTRUCTIONS = (
    "This server exposes a self-hosted Grocy instance as MCP tools. "
    "Use it to manage recipes, plan meals, generate shopping lists, "
    "track stock inventory, and manage pantry storage.\n\n"
    "GROCY DATA MODEL: Products are the base unit. Recipes contain ingredients "
    "(recipes_pos) linked to products. Stock entries track quantities by location "
    "and expiry date. Shopping lists aggregate missing ingredients.\n\n"
    "AUTHENTICATION: Uses GROCY-API-KEY header (not Bearer token). "
    "Ensure GROCY_URL and GROCY_API_TOKEN are configured.\n\n"
    "FULFILLMENT: get_recipes_fulfillment() shows which recipes can be cooked "
    "with current stock; pass a recipe name or ID to check one recipe.\n\n"
    "NAME RESOLUTION: Tools accept human-readable names (e.g., 'goat cheese', 'Fridge') "
    "and resolve to IDs internally. If ambiguous, tools return suggestions.\n\n"
    "ERROR HANDLING: Grocy errors are surfaced transparently with suggestions "
    "for how downstream AIs can fix them. No automatic rollback — the AI decides "
    "how to proceed."
)


def forbid_unknown_arguments(mcp: FastMCP) -> None:
    """Reject tool calls with arguments a tool does not take, naming the valid ones.

    FastMCP's argument models ignore unknown keys, so a misspelt or invented
    argument (get_stock(query=...)) silently did nothing.
    """
    for tool in mcp._tool_manager.list_tools():
        base = tool.fn_metadata.arg_model
        valid = {field.alias or name for name, field in base.model_fields.items()}
        tool_name = tool.name

        class StrictArguments(base):  # type: ignore[misc, valid-type]
            model_config = ConfigDict(hide_input_in_errors=True, title=base.__name__)

            @model_validator(mode="before")
            @classmethod
            def _reject_unknown(
                cls, data: Any, _valid: set[str] = valid, _tool: str = tool_name
            ) -> Any:
                if isinstance(data, dict):
                    unknown = sorted(set(data) - _valid)
                    if unknown:
                        raise ValueError(
                            f"{_tool} has no parameter {', '.join(unknown)}. "
                            f"Valid parameters: {', '.join(sorted(_valid)) or 'none'}"
                        )
                return data

        tool.fn_metadata.arg_model = StrictArguments
        tool.parameters["additionalProperties"] = False


def create_app() -> FastMCP:
    """Create a fully configured FastMCP server instance."""
    settings = get_settings()
    setup_logging(settings.log_level)

    mcp = FastMCP(
        name="Grocy",
        instructions=_INSTRUCTIONS,
        host="0.0.0.0",
        port=settings.mcp_port,
    )

    # FastMCP has no version parameter; without this serverInfo reports the mcp SDK version.
    mcp._mcp_server.version = __version__

    client = GrocyClient()
    register_all(mcp, client)
    health.register(mcp, client)
    scan_sessions.register(mcp, client)
    document_uploads.register(mcp)
    guard_tools(mcp)
    forbid_unknown_arguments(mcp)

    return mcp
