---
name: grocy-inventory-count
description: >
  Count what is in one storage location and set Grocy's stock there to match
  (an inventory), from the scan list of the scanner page (/scan on the MCP
  server) or by dictation. Use this skill whenever the user wants to count a
  shelf, cupboard or fridge, says "let's do an inventory", "the scan list is
  the fridge", "I scanned the pantry", "Inventur", or corrects an amount in
  passing ("there are only 2 cans of corn left"). For consumption, purchases
  and stock queries, use grocy-inventory-management. For barcodes and new
  products, use grocy-product-management.
---

# Inventory Count

Bring the stock of one location in line with what is really there. The user scans (or counts); the server computes the amounts; you resolve what is unclear, show one summary, and book after they confirm.

## Before You Start

Load the **grocy-household-profile** skill for: locations and typical best-before days, which you need when you propose new products.

## Words

- **Location**: a place where stock is kept (fridge, pantry, a shelf compartment): a Grocy location. An inventory always covers exactly one.
- **Inventory**: counting what is in one location and setting Grocy's stock there to the counted amounts. Stock of the same product in other locations stays.
- **Scan list**: the one list of the scanner page. The user scans every package of the location onto it (an opened one as ¼, ½ or ¾) and tells you which location it is. There is no other list and no inventory mode on the page. Everything on the list is in the counted location: never ask whether some lines should go in anyway.

## Available MCP Tools

- `book_scan_list_as_inventory(location_name=... | location_id=..., not_scanned="zero"|"keep", amounts=[...], skip=[...], confirm=False)` — books the scan list as the inventory of one location. `confirm=False` is the preview: per product `scans` (barcode, `count` in packages, `package_size` in the stock unit), `counted`, `opened`, `current`, `change`, `elsewhere`; `not_scanned` (products Grocy has here that are not on the list, with `after`); `issues`; `warnings` (they do not block the booking); `skipped`. `confirm=True` books, but nothing while any issue is left, and removes the booked lines from the list. `amounts` items are `{product_id | product_name, amount, unit, opened}` like `set_stock_amount`'s.
- `set_stock_amount(location_name=... | location_id=..., items=[{product_id | product_name, amount, unit, opened}])` — sets the stock of each item in this location, for counting by dictation and for moved stock in other locations. Books **nothing** if any item fails to resolve (`status: "rejected"`).
- `update_scan_list(changes=[...])` — changes lines of the scan list: `{name, product_name | product_id}` assigns a typed name to an existing product (merging with that product's line), `{barcode | name | product_id, count}` sets the packages (0 removes), `{..., remove: true}` drops a line. Nothing changes if any change is invalid.
- `get_scan_list()` — the scan list to talk about (see grocy-product-management). Do not clear it to finish an inventory: booking removes the booked lines.
- `get_stock(location_name=...)` — current stock of a location, for counting by dictation.
- `lookup_product_openfoodfacts(barcode=... | query=...)` — name, brand and package size (`quantity`).
- `get_products(query=...)`, `add_product_barcode(...)`, `create_product(...)`, `update_product(...)` — see grocy-product-management. `add_product_barcode` on a barcode the product already has sets its package size (`amount`, `unit_name`).

## Workflow: Scan List

The user scans the location onto the scan list and says so ("the scan list is the fridge").

### Step 1: Preview

Call `book_scan_list_as_inventory(location_name=..., confirm=False)`. Never compute amounts yourself: the server multiplies scans by package size and converts units. An empty list: ask the user to scan first.

### Step 2: Resolve the issues, then ask once

Work through every issue, then put all questions into **one** numbered message, each with a proposal:

1. **`unknown_barcode`: misreads.** The camera can turn a barcode into another one with a valid check digit. An unknown barcode that Open Food Facts does not know either, with no `label`, is often such a misread, especially when it shares its first 8 or 9 digits (the manufacturer) with a known product that is missing from the list. Don't create a product for it: propose to `skip` it, or ask the user to rescan the package (it adds to the list).
2. **`unknown_barcode`: new products.** `label` is the name the user typed on the page; only a hint, the barcode decides. Use `openfoodfacts` from the issue or `lookup_product_openfoodfacts`. Propose an existing product when it fits (`get_products(query=...)` in the household's language, including synonyms); a product in another form (dried vs. fresh) is a new product. Then `add_product_barcode` (with the package size) or `create_product`.
3. **`unknown_name`.** A typed name that matches no product; `candidates` are close ones. Propose a candidate or a new product; a new product named exactly as typed makes the line resolve on its own. If the user means an existing product ("Breze" is the Brezel, "Nusskruste" counts as bread), assign it: `update_scan_list(changes=[{name: "Breze", product_name: "Brezel"}])`. A line the user wants gone: `{name | barcode, remove: true}`. Don't work around these with `skip` and `amounts`.
4. **`package_size`.** The product's barcode has no package size. Take it from Open Food Facts (`quantity`) or ask, and set it: `add_product_barcode(barcode=..., product_id=..., amount=250, unit_name="g")`. Never guess one. For a single weighed amount, pass the product in `amounts` instead.
5. **`not_scanned`.** Ask whether the products in `not_scanned` are gone (`not_scanned="zero"`) or were skipped (`"keep"`). Exceptions go in `amounts` ("all gone except the butter, 1 pack").
6. **`elsewhere`.** A product with stock in other locations may have been moved here. Ask whether it is gone there; if so, set it to 0 there too (Step 3), or the stock counts twice.

Then the **`warnings`**: a `package_size` warning means the barcode's package size looks wrong (a 300 g pack of 4 fillets counted as 1 piece, a pack of 10 eggs as 3). Ask about each one in the same message; a wrong size on the barcode gives wrong amounts. Fix it with `add_product_barcode`. Also check `package_size` values that look wrong without a warning.

```
Agent: "Fridge: 9 products. Before booking:
1. 4001234567812: neither Grocy nor Open Food Facts know it, probably a misread. Leave it out? (Did you scan oat milk? Its code starts the same.)
2. Raisins: no package size on the barcode; Open Food Facts says 250 g. Set it?
3. Butter: 250 g are still in the pantry. Moved here, so 0 there?
4. Not scanned: Yoghurt (2 cups), Ketchup (1 bottle). Gone or skipped?"
```

Call the preview again after changing barcodes, products, package sizes or lines, until `issues` is empty. The preview shows the new state; don't re-read the list with `get_scan_list`.

### Step 3: Summary and booking

Show the final preview: per product counted vs. current in the stock unit with the package size ("Milk 2 × 1 l = 2 l, was 3 l"), the `not_scanned` products with `after`, and the products left out. After the user confirms:

1. `book_scan_list_as_inventory(...)` with the same arguments as the last preview and `confirm=True`. It books through `set_stock_amount` and removes the booked lines from the scan list; skipped lines stay on it.
2. Book moved stock in its old location separately: `set_stock_amount(location_name=<old>, items=[{product_id, amount: 0}])`.

`status: "rejected"` means an issue is left: nothing was booked. An item with a `note` was booked, but its opened mark was left alone; mention it only if it matters. `status: "partial"` means Grocy failed mid-way: only the booked products left the list, so name the error and preview again.

## Workflow: By Dictation

1. Fix the location ("Which location are we counting?") and read its stock: `get_stock(location_name=...)`.
2. Collect the counts as the user goes; resolve products as in grocy-product-management.
3. Show the summary, including the products of the location the user did not mention (gone or skipped?), then book in one `set_stock_amount` call, including the confirmed zeros. For an opened package pass `opened`.

A count of one product in passing ("only 2 cans of corn left in the pantry") is a one-item `set_stock_amount`; no summary needed.

## Opened Packages

Many households keep closed packages in a store room and the opened one where they cook. Grocy models this per product: the default location receives purchases, the default consume location is where opened stock goes and where consumption takes from first, and `move_on_open` moves a package there when `open_product` marks it opened. When an inventory shows that pattern (counted opened here, closed stock elsewhere), offer `update_product(product_id=..., location_name=<store>, default_consume_location_name=<here>, move_on_open=True)`. Which products and locations follow it is the household's convention: remember it, don't ask every time.

## Common Patterns

| Situation | Action |
|---|---|
| "The scan list is the fridge" | `book_scan_list_as_inventory(location_name="Fridge")` → resolve issues → one message → same call with `confirm=True` |
| Unknown code close to a known one, known product missing | suspected misread: `skip` it or rescan, don't create |
| `package_size` issue or warning | ask, set the size on the barcode, preview again |
| "Breze is the Brezel", "drop that line" | `update_scan_list`, preview again |
| "All gone except the butter" | `not_scanned="zero"`, `amounts=[{butter, amount}]` |
| `elsewhere` and the user moved it | 0 in the old location, separate `set_stock_amount` |
| "Only 2 cans left" | one-item `set_stock_amount` |

## Integration with Other Skills

- **grocy-product-management**: barcodes, package sizes, new products, the scan list
- **grocy-inventory-management**: stock queries, consumption, purchases, opening products
- **grocy-household-profile**: locations and defaults for new products
