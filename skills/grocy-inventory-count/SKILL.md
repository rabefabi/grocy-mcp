---
name: grocy-inventory-count
description: >
  Count what is in one storage location and set Grocy's stock there to match
  (an inventory), by dictation or with the barcode scanner page (/scan on the
  MCP server). Use this skill whenever the user wants to count a shelf,
  cupboard or fridge, says "let's do an inventory", "I scanned the pantry",
  "done scanning", "fertig gescannt", "Inventur", or corrects an amount in
  passing ("there are only 2 cans of corn left"). For consumption, purchases
  and stock queries, use grocy-inventory-management. For barcodes and new
  products, use grocy-product-management.
---

# Inventory Count

Bring the stock of one location in line with what is really there. The user counts (or scans); you resolve what is unclear, show one summary, and book after they confirm.

## Before You Start

Load the **grocy-household-profile** skill for: locations and typical best-before days, which you need when you propose new products.

## Words

- **Location**: a place where stock is kept (fridge, pantry, a shelf compartment): a Grocy location. An inventory always covers exactly one.
- **Inventory**: counting what is in one location and setting Grocy's stock there to the counted amounts. Stock of the same product in other locations stays.
- **Scan session**: the barcodes scanned at one location on the scanner page, with a count each. Open until the user presses Done; deleted once it is booked. A location has at most one: starting a new one replaces the old one.

## Available MCP Tools

- `get_scan_session(session_id=...)` — without an ID the last finished session. Returns per product `packages`, `counted` (in the stock unit), `opened` (the part of `counted` in an opened package), `current` (Grocy's stock in this location), `change`, `elsewhere` (stock of the product in other locations), and `issue` when `counted` is null; also `unknown_barcodes` (`barcode`, `count`, `label`), `unknown_names` (`name`, `count`: products without barcode the user typed that match no Grocy product) and `not_scanned` (products Grocy lists here that were not scanned). Lines the user set to 0 on the page are left out.
- `set_stock_amount(location_name=... | location_id=..., items=[{product_id | product_name, amount, unit, opened}], scan_session_id=...)` — sets the stock of each item in this location; only this location changes. `opened` sets how much of it Grocy marks as opened. Books **nothing** if any item fails to resolve (`status: "rejected"`). With `scan_session_id` the session is deleted after booking.
- `get_stock(location_name=...)` — current stock of a location, for counting by dictation.
- `lookup_product_openfoodfacts(barcode=...)` — name, brand and package size (`quantity`) of an unknown barcode.
- `get_products(query=...)`, `add_product_barcode(...)`, `create_product(...)`, `update_product(...)` — see grocy-product-management. `add_product_barcode` on a barcode the product already has sets its package size (`amount`, `unit_name`) or note.

## Workflow: Scanner Page

### Step 1: Fetch

When the user says they are done scanning, call `get_scan_session()`. Scanned without a location (the scan list, to talk about products)? That is `get_scan_list()`, see grocy-product-management. An error with `open_sessions` means they have not pressed Done yet. An old `closed_at` (hours or days) means stale counts: ask before using them, because consumption since then would be overwritten.

### Step 2: Resolve, then ask once

Work through everything unclear first, then put all questions into **one** numbered message, each with a proposal:

1. **Misreads.** The camera can turn a barcode into another one with a valid check digit. An unknown barcode that Open Food Facts does not know either, with no `label`, is often such a misread, especially when it shares its first 8 or 9 digits (the manufacturer) with a known product that is missing from the session. Don't create a product for it: ask the user to rescan the package (see Rescans).
2. **Unknown barcodes.** `label` is the name the user typed on the page to recognise the package; it is only a hint, the barcode decides. Look each one up with `lookup_product_openfoodfacts`. Propose an existing product when it fits (`get_products(query=...)` in the household's language); a product in another form (dried vs. fresh, flour vs. whole nuts) is a new product. Not in Open Food Facts and no label: see 1.
3. **Unknown names.** For each of `unknown_names`, search Grocy first (`get_products(query=...)` with the main word), then Open Food Facts once (`lookup_product_openfoodfacts(query=...)`; its text search is rate-limited, so one search per name). Propose an existing product or a new one; a new product named exactly as typed makes the line resolve on its own.
4. **Package sizes.** A product with `counted: null` has a barcode without package size. Take it from Open Food Facts (`quantity`) or ask, and set it on the barcode: `add_product_barcode(barcode=..., product_id=..., amount=250, unit_name="g")`. Never guess one.
5. **Stock elsewhere.** A product with `elsewhere` may have been moved here. Ask whether it is gone there; if so, it is set to 0 there too (Step 3), or the stock counts twice.
6. **Not scanned.** Ask whether the products in `not_scanned` are gone (count 0) or were skipped (leave them).

Call `get_scan_session(session_id=...)` again after assigning barcodes or package sizes: the products now appear with `counted`.

```
Agent: "Shelf 2: 9 products counted. Before booking:
1. 4001234567812 (½): neither Grocy nor Open Food Facts know it, probably a misread. Rescan that pack? (Did you have something like oat flakes in there? Their code starts the same.)
2. 4009876543210 (¼): Open Food Facts says 'Freeze-dried blueberries, 25 g'. You have 'Blueberries' (fresh, fridge): new product 'Blueberries freeze-dried', g, 365 days?
3. Raisins: no package size on the barcode; Open Food Facts says 250 g. Set it?
4. Hemp seeds: 200 g are still in the pantry. Moved here, so 0 there?
5. Not scanned: Walnuts (0.1 pack). Gone or skipped?"
```

### Step 3: Summary and booking

Show what will be booked: per product counted vs. current, in the stock unit ("Chia seeds 150 g, was 0"). After the user confirms:

1. Create products and set package sizes as agreed. A new product that lives closed elsewhere and opened here gets the store and consume locations (see Opened Packages).
2. Book all products of this location in **one** call, passing `counted` as `amount` and `opened` as `opened`: `set_stock_amount(location_id=..., items=[...], scan_session_id=...)`. It deletes the session, so everything confirmed goes into this call.
3. Book moved stock in its old location separately: `set_stock_amount(location_name=<old>, items=[{product_id, amount: 0}])`.

An item with a `note` was booked, but its opened mark was left alone (opening would move it to its consume location, or opening is disabled for the product in Grocy). Mention it only if it matters to the user. `status: "partial"` means Grocy failed mid-way: name the `not_booked` items and book only those again.

## Rescans

A new session for a location replaces the old one, finished or not. Book or discard the old one first, and say so before the user rescans.

To identify a few packages (unknown codes, suspected misreads), the user can rescan just those in a new session and leave everything else as scanned. Book only the products in question from that session, with `scan_session_id` so it is deleted; leave the others alone, they were booked before.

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
| "Done scanning" | `get_scan_session()` → resolve → one message → `set_stock_amount(..., scan_session_id=...)` |
| Unknown code close to a known one, known product missing | suspected misread: ask, don't create |
| `counted: null` | set the package size on the barcode, `get_scan_session` again |
| `elsewhere` and the user moved it | 0 in the old location, separate call |
| User rescans to identify packages | book only those products from the new session |
| "Only 2 cans left" | one-item `set_stock_amount` |

## Integration with Other Skills

- **grocy-product-management**: barcodes, package sizes, new products
- **grocy-inventory-management**: stock queries, consumption, purchases, opening products
- **grocy-household-profile**: locations and defaults for new products
