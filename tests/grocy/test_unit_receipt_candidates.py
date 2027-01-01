"""Unit tests for the candidates of an unknown receipt line (no Grocy instance)."""

from __future__ import annotations

from typing import Any

import pytest

from grocy_mcp.tools.receipts import _candidates


def _products(*names: str) -> list[dict[str, Any]]:
    return [{"id": i, "name": name} for i, name in enumerate(names, start=1)]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Brand 순얼음 (냉동), 1개, 3kg", "얼음"),
        ("깨끗한 생굴 가열조리용 (냉장), 200g, 1개", "생굴"),
        ("北海道 牛乳 1000ml", "牛乳"),
    ],
)
def test_two_letter_cjk_product_is_a_candidate(text: str, name: str) -> None:
    products = _products("Mustard", name, "Flour")

    assert [c["name"] for c in _candidates(products, text)] == [name]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("BIO TEE", "Bio Oil"),  # short Latin words stay ignored
        ("두부, 1개", "달걀 11개"),  # a count is no word
        ("물 2L", "물티슈"),  # a single letter names too much
    ],
)
def test_short_word_without_meaning_gives_no_candidate(text: str, name: str) -> None:
    assert _candidates(_products(name), text) == []
