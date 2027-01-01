"""
Receipt import tools for Grocy MCP server.

The agent reads a store receipt and passes its lines; the server resolves each
line to a product (receipt aliases are product barcodes ``<store>:<text>``,
ADR-059), checks the sum against the receipt total and books the purchases.
"""

from __future__ import annotations

import logging
import math
import re
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from .. import document_uploads
from ..utils.annotations import DESTRUCTIVE, READ_ONLY
from ..utils.barcodes import barcode_key
from ..utils.resolve import resolve_by_name, resolve_name_and_id
from ..utils.stores import find_store, resolve_or_create_store
from ..utils.units import convert, resolve_conversions

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

log = logging.getLogger("grocy_mcp")

_KG_NAMES = {"kg", "kilogram", "kilograms", "kilogramm"}
# Stock units in which "1 per piece" is never a real package size.
_MEASURE_NAMES = _KG_NAMES | {
    "g", "gram", "grams", "gramm", "mg", "l", "liter", "liters", "litre", "litres",
    "ml", "milliliter", "milliliters", "millilitre", "millilitres", "cl", "dl",
}
# Stock units in which one article may hold several (10 slices); a can or a jar is one.
_PIECE_NAMES = {"piece", "pieces", "pc", "pcs", "stueck", "stk", "st"}
_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
# Words in Korean, Japanese or Chinese script, where two letters already name a product.
_CJK_WORD = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7a3]{2,}")


class ReceiptLine(BaseModel):
    """One line of the receipt, as printed."""

    text: str = Field(
        description="Article text exactly as printed, e.g. 'BIO FETA 45%'. "
        "Copy it unchanged: it is the key of the receipt alias."
    )
    price: float = Field(
        description="Line total as printed (for '3 x 0.59' lines the total 1.77, "
        "not 0.59). Negative for discount lines."
    )
    quantity: float = Field(
        1,
        description="unit 'piece': number of pieces ('3 Stk x 0,59' -> 3), else 1. "
        "unit 'kg': the weight in kg ('1,230 kg x 2,10 EUR/kg' -> 1.23).",
    )
    unit: Literal["piece", "kg"] = Field(
        "piece", description="'kg' for lines sold by weight, otherwise 'piece'."
    )
    product_name: str = Field(
        "",
        description="Grocy product for a line check_receipt reported as unknown "
        "(exact name, e.g. a candidate's name). Leave empty for alias lines.",
    )
    product_id: int | None = Field(
        None, description="Grocy product ID instead of (or together with) product_name."
    )
    amount: float | None = Field(
        None,
        description="Total stock amount this line adds, in the product's stock unit, "
        "e.g. 12000 for 12 cartons of 1000 ml. Overrides the computed amount. "
        "Usually left empty.",
    )
    note: str = Field(
        "",
        description="Brand or variety of the article, e.g. 'dark, 70 %', as the user "
        "or the printed text names it. Goes on the stock entry and is remembered "
        "with the receipt alias unless that has a note already. Leave empty if "
        "unknown.",
    )
    skip: bool = Field(
        False,
        description="True for lines that are no product: deposit, service fee, "
        "discount. Their price still counts for the sum check.",
    )
    remember_alias: bool = Field(
        True,
        description="False for generic texts that name no specific product "
        "(e.g. 'Versch. Sorten', a bare number): the line is booked but its "
        "text is not remembered.",
    )


def alias_for(store: str, text: str) -> str:
    """The receipt alias of a printed text: ``<store lowercased>:<text>``, whitespace collapsed."""
    return f"{' '.join(store.split()).lower()}:{' '.join(text.split())}"


def _cents(value: float) -> int:
    return round(value * 100)


def _fold(text: str) -> str:
    return text.casefold().translate(_FOLD)


def _words(text: str) -> list[str]:
    """The words of a folded text that are long enough to compare."""
    return [
        w for w in re.split(r"[^\w]+", text) if len(w) >= 4 or _CJK_WORD.fullmatch(w)
    ]


def _candidates(products: list[dict[str, Any]], text: str, limit: int = 3) -> list[dict[str, Any]]:
    """Products whose name resembles the printed text, best first.

    Compares the whole text with the whole name, and every word of the text
    with every word of the name: receipt texts are abbreviated
    (``KAESE GERIEB.``) and compound words hide the product (``VOLLKORNBROT``).
    Words shorter than 4 letters are ignored, in Korean, Japanese and Chinese
    script those shorter than 2.
    """
    words = _words(_fold(text))
    scored = []
    for product in products:
        name = _fold(str(product.get("name") or ""))
        score = SequenceMatcher(None, _fold(text), name).ratio()
        for w in words:
            for n in _words(name):
                ratio = SequenceMatcher(None, w, n).ratio()
                if n.startswith(w) or w.startswith(n) or n in w:
                    ratio = max(ratio, 0.85)
                score = max(score, ratio)
        if score >= 0.7:
            scored.append({"id": product["id"], "name": product.get("name"), "score": round(score, 2)})
    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[:limit]


def _plan(client: GrocyClient, store: str, total: float, lines: list[ReceiptLine]) -> dict[str, Any]:
    """Resolve every line and check the sum; writes nothing.

    Returns {ok, sum, lines} and error for an empty store; each line also
    carries private fields (starting with ``_``) that purchase_receipt needs
    for booking.
    """
    products = {p["id"]: p for p in client.get("/api/objects/products")}
    units = {u["id"]: u for u in client.get("/api/objects/quantity_units")}
    kg_ids = {
        uid
        for uid, u in units.items()
        if {_fold(str(u.get("name") or "")), _fold(str(u.get("name_plural") or ""))} & _KG_NAMES
    }
    aliases: dict[str, dict[str, Any]] = {}
    for row in sorted(client.get("/api/objects/product_barcodes"), key=lambda r: int(r["id"])):
        aliases.setdefault(barcode_key(str(row.get("barcode") or "")), row)
    # Without Grocy's 1:1 placeholders; placeholders lists the pairs they hide.
    factors, placeholders = resolve_conversions(client)

    def unit_name(qu_id: Any) -> str | None:
        return (units.get(qu_id) or {}).get("name")

    def folded_names(qu_id: Any) -> set[str]:
        unit = units.get(qu_id) or {}
        return {_fold(str(unit.get("name") or "")), _fold(str(unit.get("name_plural") or ""))}

    def is_measure(qu_id: Any) -> bool:
        return bool(folded_names(qu_id) & _MEASURE_NAMES)

    def factor(pid: int, from_qu: int, to_qu: int) -> float | None:
        """Stock units per from unit; None if missing or a 1:1 placeholder."""
        return convert(factors, pid, 1.0, from_qu, to_qu)

    def fix_hint(pid: int, from_qu: Any, to_qu: Any) -> str:
        return (
            f"create_quantity_unit_conversion(product_id={pid}, "
            f"from_unit_name='{unit_name(from_qu)}', to_qu_id={to_qu}, factor=...)"
        )

    def resolve_name(query: str) -> dict[str, Any]:
        resolved = resolve_by_name(list(products.values()), query, entity_label="product")
        if resolved["ok"] and resolved.get("confidence") != "high":
            return {
                **resolved,
                "ok": False,
                "error": f"No product named '{query}'; closest is '{resolved['name']}'",
            }
        return resolved

    planned = []
    for number, line in enumerate(lines, start=1):
        entry: dict[str, Any] = {"line": number, "text": line.text}
        planned.append(entry)
        if line.skip:
            entry["status"] = "skipped"
            continue
        alias = alias_for(store, line.text)
        alias_row = aliases.get(barcode_key(alias))
        if not line.text.strip():
            entry.update(status="unknown", issue="Line text is empty")
            continue

        product = None
        if line.product_name or line.product_id is not None:
            resolved = resolve_name_and_id(
                line.product_name, line.product_id, resolve_name, entity_label="product"
            )
            product = products.get(resolved["id"]) if resolved["ok"] else None
            if product is None:
                entry.update(
                    status="unknown",
                    issue=resolved["error"] or f"No product with ID {line.product_id}",
                    candidates=[
                        {"id": m["id"], "name": m["name"]} for m in resolved.get("matches", [])[:3]
                    ]
                    or _candidates(list(products.values()), line.text),
                )
                continue
            entry["status"] = "assigned"
            if alias_row is None:
                if line.remember_alias and re.search(r"[^\W\d_]", line.text):
                    entry["_learn"] = alias
            elif alias_row["product_id"] != product["id"] and line.remember_alias:
                other = products.get(alias_row["product_id"], {}).get("name")
                entry["issue"] = (
                    f"Alias '{alias_row['barcode']}' belongs to product '{other}' "
                    f"(ID {alias_row['product_id']}). Set remember_alias false to book "
                    "this line without changing it, or move the alias with "
                    "remove_product_barcode first."
                )
        elif alias_row is not None and alias_row["product_id"] in products:
            product = products[alias_row["product_id"]]
            entry["status"] = "alias"
        else:
            entry.update(
                status="unknown",
                issue="No product for this text yet: set product_name, or skip true",
                candidates=_candidates(list(products.values()), line.text),
            )
            continue

        pid, stock_qu = product["id"], product["qu_id_stock"]
        entry.update(product_id=pid, product_name=product["name"], unit_name=unit_name(stock_qu))
        own_alias = alias_row if alias_row is not None and alias_row["product_id"] == pid else None
        line_note = line.note.strip()
        entry["note"] = line_note or str((own_alias or {}).get("note") or "").strip() or None
        if line_note and line.remember_alias:
            entry["_alias_note"] = line_note
        if line.quantity <= 0 or (line.amount is not None and line.amount <= 0):
            entry["issue"] = "quantity and amount must be positive"
            continue
        if line.price < 0:
            entry["issue"] = "A negative price is a discount: set skip true"
            continue
        if int(product.get("enable_tare_weight_handling") or 0):
            entry["issue"] = (
                f"{product['name']} uses tare weight handling, which receipt import "
                "does not support: set skip true and book it by hand"
            )
            continue
        if not int(product.get("active") or 0):
            entry["issue"] = (
                f"{product['name']} is inactive: assign another product, or ask the user "
                "to activate it in Grocy"
            )
            continue
        if int(product.get("no_own_stock") or 0):
            issue = (
                f"{product['name']} is a parent product without own stock: assign one of "
                "its children or a new one"
            )
            if own_alias is not None:
                issue += (
                    " and first remove this text's alias from the parent with "
                    f"remove_product_barcode(barcode={own_alias['barcode']!r})"
                )
                size = float(own_alias.get("amount") or 0)
                if size and line.unit == "piece":
                    issue += (
                        f"; it remembered {size:g} {unit_name(own_alias.get('qu_id') or stock_qu)}"
                        " per article: pass amount = quantity x that, and its note"
                    )
            entry.update(
                issue=issue,
                candidates=[
                    {"id": p["id"], "name": p["name"]}
                    for p in products.values()
                    if p.get("parent_product_id") == pid and int(p.get("active") or 0)
                ],
            )
            continue

        bought_in_pieces = product["qu_id_purchase"] == stock_qu and bool(
            folded_names(stock_qu) & _PIECE_NAMES
        )
        amount: float | None = line.amount
        if amount is None and line.unit == "kg":
            per_kg = next(
                (f for k in kg_ids if (f := factor(pid, k, stock_qu)) is not None), None
            )
            if per_kg is None:
                unit = unit_name(stock_qu)
                placeholder = any((pid, k, stock_qu) in placeholders for k in kg_ids)
                problem = (
                    f"The kg -> {unit} conversion of {product['name']} is (or runs "
                    "through) Grocy's automatic 1:1 placeholder"
                    if placeholder
                    else f"{product['name']} has no kg -> {unit} conversion"
                )
                entry.update(
                    status="needs_conversion",
                    issue=(
                        f"{problem}: ask how many {unit} make 1 kg, then "
                        f"create_quantity_unit_conversion(product_id={pid}, "
                        f"from_unit_name='kg', to_qu_id={stock_qu}, factor=...)"
                    ),
                )
                continue
            amount = line.quantity * per_kg
            if not is_measure(stock_qu):
                # Half up (round() takes 6.5 to 6), at 4 decimals against float noise.
                exact = round(amount, 4)
                amount = max(1, math.floor(exact + 0.5))
                if amount != exact:
                    entry["rounded_from"] = exact
        elif amount is None:
            alias_amount = float(alias_row.get("amount") or 0) if alias_row else 0
            if alias_amount and alias_row and alias_row["product_id"] == pid:
                alias_qu = alias_row.get("qu_id") or stock_qu
                package = factor(pid, alias_qu, stock_qu)
                if package is None:
                    problem = (
                        "whose conversion to {} is Grocy's automatic 1:1 placeholder"
                        if (pid, alias_qu, stock_qu) in placeholders
                        else "which has no conversion to {}"
                    ).format(unit_name(stock_qu))
                    entry.update(
                        status="needs_conversion",
                        issue=(
                            f"Alias amount is in {unit_name(alias_qu)}, {problem} for "
                            f"{product['name']}: ask the real factor, then "
                            f"{fix_hint(pid, alias_qu, stock_qu)}"
                        ),
                    )
                    continue
                amount = line.quantity * alias_amount * package
            else:
                purchase_qu = product["qu_id_purchase"]
                package = factor(pid, purchase_qu, stock_qu)
                unit = unit_name(stock_qu)
                if is_measure(stock_qu) and package in (None, 1.0):
                    remembered = "_learn" in entry or (own_alias and line.remember_alias)
                    entry["issue"] = (
                        f"{product['name']} is stocked in {unit} and its package size "
                        f"is unknown: pass amount = quantity x package size in {unit} "
                        f"(e.g. 150 for one pack of 150 {unit})."
                        + (" It is remembered with the alias." if remembered else "")
                    )
                    continue
                if bought_in_pieces:
                    # Keep an alias conflict found above, so both are asked at once.
                    conflict = f"{entry['issue']} " if "issue" in entry else ""
                    entry.update(
                        status="needs_amount",
                        issue=(
                            f"{conflict}{product['name']} is bought and stocked in {unit}: "
                            f"ask how many {unit} one pack holds (1 if sold singly), then "
                            "pass amount = quantity x that number."
                        ),
                    )
                    continue
                if package is None:
                    package = 1.0
                    entry["_no_package"] = True
                    state = (
                        "is Grocy's automatic 1:1 placeholder"
                        if (pid, purchase_qu, stock_qu) in placeholders
                        else "is missing"
                    )
                    entry["warning"] = (
                        f"Booked 1 {unit} per piece: the {unit_name(purchase_qu)} -> "
                        f"{unit} conversion of {product['name']} {state}. If one holds "
                        f"more, pass amount or set the real factor with "
                        f"{fix_hint(pid, purchase_qu, stock_qu)}."
                    )
                amount = line.quantity * package
        entry["amount"] = round(amount, 4)
        entry["_qu"] = stock_qu
        entry["_price"] = line.price / amount
        if own_alias is not None:
            entry["_matched_alias"] = own_alias
            entry["_receipt_alias"] = own_alias["barcode"]
        elif "_learn" in entry:
            entry["_receipt_alias"] = entry["_learn"]
        if "_receipt_alias" in entry:
            entry["_purchase_unit_price"] = line.price / line.quantity
        if line.unit == "piece" and "_no_package" not in entry and (
            "_learn" in entry or (line.amount is not None and line.remember_alias)
        ):
            entry["_alias_amount"] = amount / line.quantity
        if "_learn" in entry:
            entry["learns_alias"] = entry["_learn"]

    learners: dict[str, list[dict[str, Any]]] = {}
    for entry in planned:
        if "_learn" in entry:
            learners.setdefault(barcode_key(entry["_learn"]), []).append(entry)
    for group in learners.values():
        if len({e["product_id"] for e in group}) > 1:
            for e in group:
                e.setdefault(
                    "issue",
                    "Same text assigned to two products: set remember_alias false on one",
                )

    line_sum = sum(_cents(line.price) for line in lines)
    difference = _cents(total) - line_sum
    sum_check = {
        "lines": line_sum / 100,
        "total": _cents(total) / 100,
        "difference": difference / 100,
        "ok": difference == 0,
    }
    ok = bool(lines) and sum_check["ok"] and not any("issue" in e for e in planned)
    result = {"ok": ok, "sum": sum_check, "lines": planned}
    if not store.strip():
        result.update(ok=False, error="store is empty: pass the store name, e.g. 'REWE'")
    return result


def _public(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if not k.startswith("_")}


def _counts(planned: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in planned:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    return counts


def _record_aliases(
    client: GrocyClient, booked: list[dict[str, Any]], store_id: int
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Record alias prices, missing notes and pack counts for the lines that made it into stock."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for entry in booked:
        if alias := entry.get("_receipt_alias"):
            groups.setdefault(barcode_key(alias), []).append(entry)

    learned, errors = [], []
    for entries in groups.values():
        # Keep the first package size, the first note and the last booked line's price.
        first = entries[0]
        alias = first["_receipt_alias"]
        last_price = entries[-1]["_purchase_unit_price"]
        note = next((e["_alias_note"] for e in entries if "_alias_note" in e), None)
        amount = next((e["_alias_amount"] for e in entries if "_alias_amount" in e), None)
        try:
            if matched := first.get("_matched_alias"):
                changes = {"last_price": last_price}
                if note and not str(matched.get("note") or "").strip():
                    changes["note"] = note
                if amount and not float(matched.get("amount") or 0):
                    changes.update(amount=round(amount, 4), qu_id=first["_qu"])
                client.put(f"/api/objects/product_barcodes/{matched['id']}", changes)
                continue
            body = {
                "product_id": first["product_id"],
                "barcode": alias,
                "qu_id": first["_qu"],
                "shopping_location_id": store_id,
                "last_price": last_price,
            }
            if amount:
                body["amount"] = round(amount, 4)
            if note:
                body["note"] = note
            client.post("/api/objects/product_barcodes", body)
            learned.append({"alias": alias, "product_name": first["product_name"]})
        except Exception as e:
            errors.append({"alias": alias, "error": str(e)})
    return learned, errors


def _reduce_shopping_list(
    client: GrocyClient,
    bought: dict[Any, float],
    products: dict[Any, dict[str, Any]],
    unit_names: dict[Any, Any],
) -> list[dict[str, Any]]:
    """Subtract bought stock amounts from the shopping list (amounts are in the stock unit).

    A product's own items come first, then the items of its parent product if
    both share the stock unit. Items that reach 0 are deleted.
    """
    rows: dict[Any, list[dict[str, Any]]] = {}
    for row in client.get("/api/objects/shopping_list"):
        if row.get("product_id") is not None:
            rows.setdefault(row["product_id"], []).append(row)
    changes = []
    for pid, remaining in bought.items():
        product = products[pid]
        targets = list(rows.get(pid, []))
        parent = products.get(product.get("parent_product_id"))
        if parent and parent["qu_id_stock"] == product["qu_id_stock"]:
            targets += rows.get(parent["id"], [])
        for row in targets:
            if remaining <= 0:
                break
            have = float(row.get("amount") or 0)
            if have <= 0:
                continue
            left = max(have - remaining, 0.0)
            if left <= 1e-9:
                client.delete(f"/api/objects/shopping_list/{row['id']}")
                left = 0.0
            else:
                client.put(f"/api/objects/shopping_list/{row['id']}", {"amount": left})
            remaining -= have - left
            row["amount"] = left
            changes.append(
                {
                    "product_id": row["product_id"],
                    "product_name": products.get(row["product_id"], {}).get("name"),
                    "removed": round(have - left, 4),
                    "left": round(left, 4),
                    "unit_name": unit_names.get(product["qu_id_stock"]),
                }
            )
    return changes


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register receipt import tools."""

    @mcp.tool(annotations=READ_ONLY)
    def check_receipt(store: str, total: float, lines: list[ReceiptLine]) -> dict[str, Any]:
        """
        Check a store receipt before booking it; changes nothing in Grocy.

        Resolves every receipt line to a Grocy product: a product_name or
        product_id on the line wins, otherwise the line's receipt alias (its
        printed text remembered from an earlier receipt of this store).
        Computes the stock amount each line adds and checks that the line
        prices add up to the receipt total. Call it first, then
        purchase_receipt with the same lines once ok is true.

        Stock amount of a line: amount if given. Weight lines: kg times the
        product's kg -> stock unit conversion, in whole units (half up, at
        least 1) unless the stock unit is g, kg, ml or l. Piece lines: pieces
        times the package size remembered with the alias, else times the
        purchase -> stock unit conversion, else 1. A product-specific 1:1
        conversion between two different units is Grocy's placeholder and
        never used, nor is a chain of conversions through it: a weight line
        then needs a conversion, a piece line of a product stocked in g, ml,
        l or kg needs amount, any other piece line books 1 per piece with a
        warning. A piece line of a product bought and stocked in pieces needs
        amount until its alias knows how many one pack holds.

        Args:
            store: Store name as the household calls it, e.g. "REWE"
            total: Receipt total as printed (e.g. the SUMME line)
            lines: Every article, deposit, fee and discount line of the
                   receipt, in printed order

        Returns:
            ok: true if purchase_receipt would book these lines as they are.
            sum: {lines, total, difference, ok}; difference = total minus the
            sum of all line prices (skipped lines included), so a positive
            difference means a line or price is missing.
            counts: number of lines per status.
            lines: per line (numbered from 1): line, text, status and, for
            product lines, product_id, product_name, note (brand or variety
            from the line or its alias, null if neither has one), amount and
            unit_name (stock amount and unit to be booked). rounded_from is
            the exact amount of a weight line rounded to whole units, no
            reason to ask. status is "alias" (known text), "assigned"
            (product given on the line; learns_alias names the alias
            purchase_receipt will remember), "unknown" (candidates: up to 3
            similar products), "needs_conversion" (weight line
            without a real kg conversion, or an alias whose package size is
            in a unit without a real conversion to the stock unit),
            "needs_amount" (product bought and stocked in pieces: ask once
            how many one pack holds and pass amount) or "skipped". issue
            explains every line that blocks booking; for a parent product
            without own stock, candidates lists its children. warning flags a
            line that books but may need a package size.
            store_exists: whether Grocy already has this store
            (purchase_receipt creates it otherwise). error: set when the store
            is empty.
        """
        planned = _plan(client, store, total, lines)
        result = {
            "ok": planned["ok"],
            "store": store.strip(),
            "store_exists": find_store(client, store) is not None,
            "sum": planned["sum"],
            "counts": _counts(planned["lines"]),
            "lines": [_public(e) for e in planned["lines"]],
        }
        if "error" in planned:
            result["error"] = planned["error"]
        return result

    @mcp.tool(annotations=DESTRUCTIVE)
    def purchase_receipt(
        store: str,
        total: float,
        lines: list[ReceiptLine],
        note: str = "",
        document_id: str = "",
    ) -> dict[str, Any]:
        """
        Book a store receipt: every product line becomes a purchase in stock.

        Books nothing unless every line that is not skipped resolves to a
        product and the line prices add up to total to the cent; then returns
        status "rejected" with the same per-line result as check_receipt.
        Otherwise each line is booked with its price, the store (created if
        needed), and the product's default best-before date and location.
        Weight lines of products stocked in a countable unit book whole units
        (half up, at least 1).
        Each stock entry combines the line's note (or, without one, the note
        of its receipt alias) and the receipt note, in that order, separated
        by " · " when both are present. Assigned lines learn a receipt alias
        with the line's note (unless remember_alias is false). A known alias
        without a note gets the line's note; an existing alias note is never
        overwritten (add_product_barcode changes it). The package size from
        a piece line's amount is remembered the same way.
        After booking, matched and newly learned receipt aliases store
        last_price per purchase unit (line price divided by receipt
        quantity). Bought amounts are
        subtracted from the shopping list, including items of a parent
        product; items that reach 0 are deleted.

        Args:
            store: Store name as the household calls it, e.g. "REWE"
            total: Receipt total as printed (e.g. the SUMME line)
            lines: The same lines as for check_receipt
            note: Receipt note to append to a stock entry, e.g. "REWE 2026-01-15"
            document_id: The document upload the lines were read from
                (get_document_upload). It is deleted once the receipt is
                booked, so it is not booked twice; with "rejected" or
                "partial" it stays. An unknown id does not stop the booking.

        Returns:
            status: "booked", "rejected" (nothing booked; see sum and lines)
            or "partial" (Grocy failed mid-way: error names the failure,
            not_booked the line numbers left; booked lines can be undone in
            Grocy's stock journal).
            store {id, name}, store_created, booked (line, text, product_id,
            product_name, amount, unit_name, price per stock unit, and
            rounded_from as in check_receipt), skipped (line numbers),
            aliases_learned ({alias, product_name}),
            alias_errors ({alias, error}) when alias metadata could not be saved,
            shopping_list ({product_id, product_name, removed, left,
            unit_name}; amounts in the product's stock unit), sum,
            document_upload ({id, deleted}; error "not found" for an unknown
            id; only with document_id and status "booked").
        """
        planned = _plan(client, store, total, lines)
        if not planned["ok"]:
            return {
                "status": "rejected",
                "error": planned.get("error")
                or "Nothing booked: fix the lines with an issue or the sum first",
                "sum": planned["sum"],
                "counts": _counts(planned["lines"]),
                "lines": [_public(e) for e in planned["lines"]],
            }

        result: dict[str, Any] = {"status": "booked"}
        bookable = [e for e in planned["lines"] if e["status"] != "skipped"]
        booked: list[dict[str, Any]] = []
        try:
            shop = resolve_or_create_store(client, store)
            result["store"] = {"id": shop["id"], "name": shop["name"]}
            result["store_created"] = shop["created"]
            for entry in bookable:
                body: dict[str, Any] = {
                    "amount": entry["amount"],
                    "price": entry["_price"],
                    "shopping_location_id": shop["id"],
                }
                stock_note = " · ".join(part for part in (entry["note"], note) if part)
                if stock_note:
                    body["note"] = stock_note
                client.post(f"/api/stock/products/{entry['product_id']}/add", body)
                booked.append(entry)
        except Exception as e:
            log.error("Receipt import failed: %s", e)
            result.update(
                status="partial",
                error=str(e),
                not_booked=[x["line"] for x in bookable if x not in booked],
            )

        if document_id and result["status"] == "booked":
            deleted = document_uploads.delete_upload(document_id)
            result["document_upload"] = {"id": document_id, "deleted": deleted}
            if not deleted:
                result["document_upload"]["error"] = "not found (deleted or older than 3 days)"

        result["booked"] = [
            {
                "line": e["line"],
                "text": e["text"],
                "product_id": e["product_id"],
                "product_name": e["product_name"],
                "amount": e["amount"],
                "unit_name": e["unit_name"],
                "price": round(e["_price"], 6),
                **({"rounded_from": e["rounded_from"]} if "rounded_from" in e else {}),
            }
            for e in booked
        ]
        result["skipped"] = [e["line"] for e in planned["lines"] if e["status"] == "skipped"]
        if "store" not in result:
            return result

        learned, alias_errors = _record_aliases(client, booked, result["store"]["id"])
        result["aliases_learned"] = learned
        if alias_errors:
            result["alias_errors"] = alias_errors

        bought: dict[Any, float] = {}
        for entry in booked:
            bought[entry["product_id"]] = bought.get(entry["product_id"], 0.0) + entry["amount"]
        try:
            products = {p["id"]: p for p in client.get("/api/objects/products")}
            unit_names = {u["id"]: u.get("name") for u in client.get("/api/objects/quantity_units")}
            result["shopping_list"] = _reduce_shopping_list(client, bought, products, unit_names)
        except Exception as e:
            log.error("Shopping list update after receipt failed: %s", e)
            result["shopping_list_error"] = str(e)
        result["sum"] = planned["sum"]
        return result
