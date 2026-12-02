"""Unit tests for the GTIN check digit and barcode helpers (no Grocy instance)."""

from __future__ import annotations

from typing import Any

import pytest

from grocy_mcp.utils.barcodes import barcode_key, find_barcode, invalid_gtin_reason


@pytest.mark.parametrize(
    "code",
    ["96385074", "036000291452", "4006381333931", "10012345678902", " 4006381333931 "],
)
def test_valid_gtins_pass(code: str) -> None:
    assert invalid_gtin_reason(code) is None


@pytest.mark.parametrize(
    "code", ["96385075", "036000291453", "4006381333932", "10012345678903"]
)
def test_wrong_check_digit_is_reported(code: str) -> None:
    reason = invalid_gtin_reason(code)
    assert reason is not None
    assert code in reason and "check digit" in reason


@pytest.mark.parametrize("code", ["rewe:BIO FETA 45%", "12345", "123456789", "abc12345"])
def test_non_gtin_text_is_not_checked(code: str) -> None:
    assert invalid_gtin_reason(code) is None


class _Client:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        assert path == "/api/objects/product_barcodes"
        return self.rows


def test_find_barcode_trims_and_ignores_case() -> None:
    rows = [
        {"id": 7, "product_id": 1, "barcode": "shop:Oat Drink"},
        {"id": 3, "product_id": 2, "barcode": "SHOP:oat drink"},
        {"id": 9, "product_id": 3, "barcode": "4006381333931"},
    ]
    client: Any = _Client(rows)

    assert barcode_key("  Shop:OAT Drink ") == "shop:oat drink"
    assert find_barcode(client, "  shop:OAT DRINK ")["id"] == 3  # oldest wins
    assert find_barcode(client, "4006381333931")["product_id"] == 3
    assert find_barcode(client, "shop:oat") is None


def test_barcode_key_collapses_inner_whitespace() -> None:
    assert barcode_key(" rewe:BIO  FETA\t45% ") == "rewe:bio feta 45%"
