"""Helpers for Grocy product barcodes: GTIN check digits and barcode lookup.

A Grocy barcode is free text, so it holds EANs as well as receipt aliases
such as ``rewe:BIO FETA 45%`` (ADR-059). Barcodes are stored with
whitespace collapsed and compare that way and case-insensitively: Grocy's own
by-barcode lookup ignores case, while its UNIQUE constraint does not, so two
spellings of one barcode would otherwise end up on different products.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..client import GrocyClient

GTIN_LENGTHS = (8, 12, 13, 14)


def clean_barcode(barcode: str) -> str:
    """A barcode as stored: trimmed, inner whitespace collapsed to one space."""
    return " ".join(barcode.split())


def barcode_key(barcode: str) -> str:
    """The form two barcodes are compared in: cleaned and case-folded."""
    return clean_barcode(barcode).casefold()


def gtin_check_digit_ok(digits: str) -> bool:
    """True if the last digit of a GTIN-8/12/13/14 is its correct check digit."""
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def invalid_gtin_reason(barcode: str) -> str | None:
    """An error message if ``barcode`` looks like a GTIN but its check digit is wrong.

    Only all-digit barcodes of 8, 12, 13 or 14 digits are checked; any other
    text (receipt aliases, store-internal codes) gives None.
    """
    code = barcode.strip()
    if not (code.isdigit() and len(code) in GTIN_LENGTHS) or gtin_check_digit_ok(code):
        return None
    return (
        f"Barcode {code} fails the GTIN check digit, so at least one digit is "
        "misread. Read the digits under the barcode again, or ask the user to "
        "type them."
    )


def find_barcode(client: GrocyClient, barcode: str) -> dict[str, Any] | None:
    """The Grocy ``product_barcodes`` row matching ``barcode`` (see barcode_key), or None.

    Several rows can match when they differ only by case; the oldest wins.
    """
    key = barcode_key(barcode)
    hits = [
        row
        for row in client.get("/api/objects/product_barcodes")
        if barcode_key(str(row.get("barcode") or "")) == key
    ]
    return min(hits, key=lambda row: int(row["id"])) if hits else None


def shape_barcode(
    row: dict[str, Any],
    unit_names: dict[Any, str | None],
    store_names: dict[Any, str | None] | None = None,
) -> dict[str, Any]:
    """A barcode row as tools return it: id, barcode, amount, qu_id, qu_name, note.

    With store_names also store_id and store_name (the barcode's shopping location).
    """
    shaped = {
        "id": row.get("id"),
        "barcode": row.get("barcode"),
        "amount": row.get("amount"),
        "qu_id": row.get("qu_id"),
        "qu_name": unit_names.get(row.get("qu_id")),
        "note": row.get("note"),
    }
    if store_names is not None:
        shaped["store_id"] = row.get("shopping_location_id")
        shaped["store_name"] = store_names.get(row.get("shopping_location_id"))
    return shaped
