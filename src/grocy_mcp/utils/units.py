"""Unit conversion through Grocy's resolved quantity unit conversions.

Grocy resolves product-specific and global conversions, including chains,
per product. A missing pair means Grocy cannot convert between the units.

Grocy also creates a product-specific 1:1 conversion (and its inverse) for
every purchase or consume unit that differs from the stock unit. Such a
factor is a placeholder, never a real package size or weight (ADR-057), so
it is dropped here, together with every resolved chain that runs through it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..client import GrocyClient

Factors = dict[tuple[int, int, int], float]
Pairs = set[tuple[int, int, int]]


def resolve_conversions(
    client: GrocyClient, product_id: int | None = None
) -> tuple[Factors, Pairs]:
    """Real factors, and the (product_id, from_qu_id, to_qu_id) pairs that
    Grocy converts only through a 1:1 placeholder."""
    params = {"query[]": f"product_id={product_id}"} if product_id is not None else None
    placeholders = {
        (int(c["product_id"]), int(c["from_qu_id"]), int(c["to_qu_id"]))
        for c in client.get("/api/objects/quantity_unit_conversions", params=params)
        if c.get("product_id") is not None
        and c["from_qu_id"] != c["to_qu_id"]
        and float(c["factor"]) == 1
    }
    factors: Factors = {}
    hidden: Pairs = set()
    for r in client.get("/api/objects/quantity_unit_conversions_resolved", params=params):
        key = (int(r["product_id"]), int(r["from_qu_id"]), int(r["to_qu_id"]))
        # path lists the unit IDs of the chain, e.g. "/7/6/4/" for kg -> g -> piece.
        path = [int(u) for u in str(r.get("path") or "").split("/") if u] or [key[1], key[2]]
        if any((key[0], a, b) in placeholders for a, b in zip(path, path[1:])):
            hidden.add(key)
        else:
            factors[key] = float(r["factor"])
    return factors, hidden - factors.keys()


def conversion_factors(client: GrocyClient, product_id: int | None = None) -> Factors:
    """Factors keyed by (product_id, from_qu_id, to_qu_id), for one or all products.

    1:1 placeholders and chains through them are left out.
    """
    return resolve_conversions(client, product_id)[0]


def convert(
    factors: Factors, product_id: int, amount: float, from_qu_id: int, to_qu_id: int
) -> float | None:
    """Convert an amount of a product between units; None without a conversion."""
    if from_qu_id == to_qu_id:
        return amount
    factor = factors.get((product_id, from_qu_id, to_qu_id))
    return None if factor is None else amount * factor


def convertible_unit_ids(factors: Factors, product_id: int, qu_id: int) -> set[int]:
    """Units the product's amounts can be converted to from qu_id (qu_id included)."""
    return {qu_id} | {
        to for (pid, frm, to) in factors if pid == product_id and frm == qu_id
    }


def to_stock_unit(
    client: GrocyClient, product: dict[str, Any], amount: float, qu_id: int
) -> dict[str, Any]:
    """Convert an amount in qu_id to the product's stock unit.

    Returns {ok, stock_amount, stock_qu_id}, or {ok: False, error, valid_units}
    when Grocy has no conversion from qu_id to the stock unit.
    """
    product_id = int(product["id"])
    stock_qu_id = int(product["qu_id_stock"])
    factors, placeholders = resolve_conversions(client, product_id)
    stock_amount = convert(factors, product_id, amount, qu_id, stock_qu_id)
    if stock_amount is not None:
        return {"ok": True, "stock_amount": stock_amount, "stock_qu_id": stock_qu_id}

    names = {int(u["id"]): u.get("name") for u in client.get("/api/objects/quantity_units")}
    valid = convertible_unit_ids(factors, product_id, stock_qu_id)
    unit, stock_unit = names.get(qu_id, qu_id), names.get(stock_qu_id, stock_qu_id)
    if (product_id, qu_id, stock_qu_id) in placeholders:
        error = (
            f"Product '{product.get('name')}' converts '{unit}' to its stock unit "
            f"'{stock_unit}' only through Grocy's automatic 1:1 placeholder"
        )
        suggestion = (
            "Use one of valid_units, or set the real factor with "
            f"create_quantity_unit_conversion(product_id={product_id}, "
            f"from_qu_id={qu_id}, to_qu_id={stock_qu_id}, factor=...)"
        )
    else:
        error = (
            f"Product '{product.get('name')}' has no unit conversion from "
            f"'{unit}' to its stock unit '{stock_unit}'"
        )
        suggestion = "Use one of valid_units, or create a unit conversion for the product first"
    return {
        "ok": False,
        "error": error,
        "valid_units": [{"qu_id": i, "name": names.get(i)} for i in sorted(valid)],
        "suggestion": suggestion,
    }
