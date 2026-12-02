---
name: grocy-inventory-management
description: >
  Track pantry inventory in Grocy. Handles viewing stock by location, logging
  grocery purchases, consuming products, marking products as opened, moving
  stock between locations, counting a location (inventory), and identifying
  expiring items. Use this skill whenever the user wants to check
  what's in their fridge/freezer/pantry, log groceries, record consumption,
  mark items as opened, or check what's about to expire. Also trigger when the
  user says "I just went shopping", "what's in my fridge", "what's expiring",
  "I used the milk", "I opened the yogurt", "I moved the chicken to the
  fridge", "let's do an inventory of the pantry", "there are only 2 cans
  left", or discusses any stock management. When the user has a receipt
  (eBon, PDF or photo of a receipt), use grocy-receipt-import instead.
  For creating new products, use the grocy-product-management skill instead.
  For recipe-related searches, use the grocy-recipe-discovery skill.
---

# Inventory Management

Help the user track what they have on hand and manage consumption. This skill covers three workflows:

- Pantry visibility — "What's in my fridge?"
- Log purchases — "I just went shopping" (with a receipt — eBon, PDF or photo — use **grocy-receipt-import** instead)
- Consume products — "I used the milk"
- Inventory — "Let's count the pantry"

## Before You Start

Load the **grocy-household-profile** skill for: inventory locations (Refrigerator, Freezer, Pantry) with their typical contents and default expiry days. These defaults help you assign new purchases to the right location and estimate expiry dates when the user doesn't specify them.

## Grocy's Product Data Philosophy

Grocy uses **products**, not brand-specific items. The database should have "Milk" — not "Brand X Whole Milk 3.5%". Use specific product names when they differ meaningfully (e.g., "Whole milk" vs "Skim milk"), but don't split by brand.

When logging purchases:
- **Match existing products first**: Use `get_stock()` to see what's already in the system
- **Ask before creating**: If a product doesn't exist, confirm with the user before creating it
- **Use consistent names**: "Milk" not "milk", "Organic eggs" not "Eggs (organic)"

## Available MCP Tools

All interactions with Grocy go through MCP tools — never call raw API endpoints directly.

### Stock Queries

- `get_stock(location_name=..., product_name=..., product_group_name=...)` — list what is in stock, optionally filtered by location, product and product group (each by name or `*_id`; the filters combine). Use the product filter for "how much milk do I have?" and the product group filter for "what dairy do I have?". Returns `{total, items}`, sorted by product name; `limit` and `offset` page through the rows, and `total` counts all matching rows, so `total` larger than `len(items)` means there are more pages. Each item is one flat row per product and location: `product_id`, `product_name`, `location_id`, `location_name`, `amount` (summed over the stock entries), `amount_opened`, `best_before_date` (the earliest), `qu_id` and `unit_name`. With a location filter that is one row per product; without it, a product stored in two locations appears twice.
- `get_stock(status="expiring")` / `get_stock(status="expired")` — the same rows, limited to the stock due soon (from today to today plus Grocy's due-soon days, 5 by default) or past its best-before or expiration date. Only the stock entries with that status count: a product with an expired pack in the fridge and a fresh one in the pantry lists only the fridge row, with the expired amount. **Use this for "what's about to expire?" queries.**

### Stock Operations

- `purchase_product(product_name=..., product_id=..., amount=..., best_before_date=..., location_name=..., location_id=..., price=..., note=..., store_name=...)` — log a purchase. Creates a stock entry with expiry date; without `best_before_date` and location the product's defaults apply. `amount` and `price` (per unit) are in the product's stock unit. `note` lands on the stock entry (e.g. the variety). `store_name` is where it was bought: matched exactly ignoring case, created if new (`store_created: true` in the result), so use one consistent name per store.
- `consume_product(product_name=..., product_id=..., amount=..., spoiled=...)` — log consumption or waste. If `spoiled=True`, records as waste rather than regular consumption.
- `open_product(product_name=..., product_id=..., amount=...)` — mark a product as opened. Triggers the "days after open" countdown if configured on the product.
- `transfer_product(product_name=..., product_id=..., amount=..., from_location=..., to_location=...)` — move stock from one location to another (locations by name or ID). Use it when the user moves food, e.g. from the freezer to the fridge to thaw; don't consume and re-purchase, which would lose the original dates.

- `set_stock_amount(items=[{product_name, amount, unit}], location_name=...)` — set the stock of products in one location to the counted amounts (an inventory). Only that location changes; the same product elsewhere stays. `amount` is in the product's stock unit unless `unit` is given (e.g. `unit="can"` for a product stocked in g); `amount=0` removes the product from the location. Books nothing unless every item resolves (`status: "rejected"` lists the items with an error). The result shows `before`, `after` and `change` per item. A lower count is booked as consumption from that location, a higher one as an inventory correction; both can be undone in Grocy's stock journal.

### Lookups

- `get_master_data()` — list storage locations, quantity units and product groups with their IDs, in one call

## Workflow: Check Pantry ("What's in my fridge?")

**Pantry Visibility**

1. Determine which location the user is asking about (fridge, freezer, pantry, all)
2. Call `get_stock(location_name=...)` with the appropriate filter
3. Present results in a readable format:
   - Group by product category if many items
   - Highlight items expiring soon
   - Show amounts with units

Example response format:
```
🥛 Dairy (Refrigerator):
  - Milk: 1 liter (expires Apr 18)
  - Yogurt: 2 cups (expires Apr 20)
  - Cheese: 200g (expires Apr 25)

🥬 Vegetables (Refrigerator):
  - Carrots: 500g (expires Apr 15 ⚠️ soon!)
  - Broccoli: 1 head (expires Apr 16)
```

For "what's expiring soon?" queries, use `get_stock(status="expiring")` (and `status="expired"` for what is already past its date).

## Workflow: Log a Grocery Haul

With a receipt (eBon, PDF or photo of the receipt), use **grocy-receipt-import**: it books every line with price and store and reduces the shopping list. The steps below are for a haul the user tells you about without a receipt.

**Log Purchases**

1. For each item the user mentions:
   a. Determine the product name (normalize to existing product if possible)
   b. Determine the storage location from the household profile
   c. Estimate expiry from the profile's `default_expiry_days` for that location
   d. Call `purchase_product(product_name=..., amount=..., best_before_date=..., location_name=...)`

2. Present a summary table: item, amount, location, expiry date
3. Ask the user to review — they often have corrections

### Example Conversation

User: "I just bought milk, eggs, and bread"

Agent:
1. Checks household profile for default locations and expiry
2. Logs each item:
   - `purchase_product(product_name="Milk", amount=1, best_before_date="2024-04-25", location_name="Refrigerator")`
   - `purchase_product(product_name="Eggs", amount=12, best_before_date="2024-05-01", location_name="Refrigerator")`
   - `purchase_product(product_name="Bread", amount=1, best_before_date="2024-04-20", location_name="Pantry")`

3. Responds:
   "I've logged your groceries:
   | Item | Amount | Location | Expires |
   |------|--------|----------|---------|
   | Milk | 1 liter | Refrigerator | Apr 25 |
   | Eggs | 12 | Refrigerator | May 1 |
   | Bread | 1 loaf | Pantry | Apr 20 |
   
   Does this look right? Any corrections?"

### Handling Unknown Products

If `purchase_product()` returns an error because the product doesn't exist:

1. Tell the user: "I don't have '[product name]' in your product list yet."
2. Offer options:
   - "Should I create it?" → Switch to grocy-product-management skill
   - "Did you mean [similar product]?" → If suggestions available
3. After product is created, continue with the purchase

## Workflow: Consume Products

**Log Consumption**

1. Identify what the user consumed and how much
2. Call `consume_product(product_name=..., amount=..., spoiled=False)`
3. Confirm the update

### Consumption Patterns

| User says | Tool call |
|-----------|-----------|
| "I used the milk" | `consume_product(product_name="Milk", amount=1)` |
| "I drank half the milk" | `consume_product(product_name="Milk", amount=0.5)` |
| "The yogurt went bad" | `consume_product(product_name="Yogurt", amount=1, spoiled=True)` |
| "I used 200g of cheese" | `consume_product(product_name="Cheese", amount=200)` |

### Opening Products

When the user mentions opening something (but not finishing it):

```
User: "I opened the yogurt"
Agent: open_product(product_name="Yogurt", amount=1)
```

This is important because Grocy can track "days after open" expiry separately from the original best-before date.

### Moving Stock

When the user moves food between locations:

```
User: "I took the chicken out of the freezer to thaw"
Agent: transfer_product(product_name="Chicken breast", amount=1, from_location="Freezer", to_location="Refrigerator")
```

Check the amount in the source location first with `get_stock(product_name=..., location_name=...)` if the user doesn't say how much.

## Workflow: Inventory ("Let's count the pantry")

Use `set_stock_amount`, not `consume_product`/`purchase_product`, when the user tells you what *is there* rather than what they used or bought.

1. Fix the location first ("Which location are we counting?").
2. Read the current stock there: `get_stock(location_name=...)`.
3. Collect the counts as the user goes. Products without a barcode or name match: resolve them as in **grocy-product-management** before booking.
4. Before booking, show a summary: per product the current and the counted amount, and the products Grocy lists in that location that the user did not mention. Ask whether those are gone (count 0) or were just skipped.
5. After the user confirms, book all counts in one `set_stock_amount(...)` call, including the confirmed zeros.

### With the scanner page

The user can scan a location on the scanner page (`/scan` on the MCP server) instead of dictating. There they can also add products without a barcode by name and enter opened packages as fractions or as an amount in the stock unit. When they say they finished scanning:

1. `get_scan_session()` returns the last finished session: `products` (`packages` and entered amounts converted to `counted` in the stock unit, next to `current` and `change`), `unknown_barcodes` and `not_scanned`. An old `closed_at` means stale counts: ask before using them.
2. A product with `elsewhere` has stock in other locations too. Ask whether the user moved it here; if so, set it to 0 there as well (a separate `set_stock_amount` for that location), or the stock counts twice.
3. Resolve `unknown_barcodes` together, after the scanning, not one by one during it. `label` is the name the user typed on the page to recognise the package; it is only a hint, the barcode decides. Then: `lookup_product_openfoodfacts`, then `add_product_barcode` to an existing or a new product (see **grocy-product-management**). Call `get_scan_session(session_id=...)` again; they now appear under `products`.
4. A product with `counted: null` has a barcode without package size: ask how much is there, or set the package size on the barcode.
5. Show the summary (step 4 above), ask about `not_scanned`, then book everything in one `set_stock_amount(location_id=..., items=..., scan_session_id=...)`, passing each product's `opened` along with its `counted` amount. That deletes the session, so book all confirmed counts in this one call.

### Opened packages and where they live

Many households keep closed packages in a store room and the opened one where they cook. Grocy models this per product: the default location (`location_id`) receives purchases, the default consume location is where opened stock goes and where consumption takes from first, and `move_on_open` moves a package there when `open_product` marks it opened. When an inventory shows a product counted in one location with stock in another (`elsewhere`), and the user says "closed ones are there, opened ones here", offer `update_product(product_id=..., location_name=<store>, default_consume_location_name=<here>, move_on_open=True)`.

A count of one product in passing ("there are only 2 cans of corn left in the pantry") is a one-item `set_stock_amount`; no summary needed.

## Known Limitations

### No Stock Entry Updates

**The Grocy MCP server does not currently support updating existing stock entries** (e.g., correcting an expiry date after purchase). A wrong amount is fixed with `set_stock_amount` for its location.

If the user needs to correct a stock entry:
1. Acknowledge the limitation
2. Direct them to the Grocy web UI: "To correct the expiry date, please edit the stock entry directly in Grocy's web interface."
3. Offer alternatives:
   - Consume the wrong entry and re-purchase with correct data
   - Wait for a future MCP tool update

### No Sub-location Support

The Grocy MCP tools don't currently support sub-locations (e.g., "top shelf" within "Refrigerator"). All items are tracked at the main location level.

## Verifying Responses

After any stock operation, verify by re-querying:

```
# After purchase
get_stock(location_name="Refrigerator")  # Confirm item appears

# After consumption
get_stock()  # Confirm amount decreased or item removed

# Check expiring items
get_stock(status="expiring")  # Confirm expiring items flagged correctly
```

## Common Query Patterns

| User request | Tool sequence |
|--------------|---------------|
| "What's in my fridge?" | `get_stock(location_name="Refrigerator")` |
| "What's in my freezer?" | `get_stock(location_name="Freezer")` |
| "Show me everything" | `get_stock()` (no filter) |
| "What's about to expire?" | `get_stock(status="expiring")` |
| "What has gone off?" | `get_stock(status="expired")` |
| "I bought groceries" | With a receipt: grocy-receipt-import. Otherwise multiple `purchase_product()` calls |
| "I used [item]" | `consume_product(product_name="[item]")` |
| "I threw out [item]" | `consume_product(product_name="[item]", spoiled=True)` |
| "Only 2 [item] left in the pantry" | `set_stock_amount(location_name="Pantry", items=[{"product_name": "[item]", "amount": 2}])` |
| "Let's count the fridge" | Inventory workflow above |
| "I opened [item]" | `open_product(product_name="[item]")` |
| "I moved [item] to the fridge" | `transfer_product(product_name="[item]", from_location=..., to_location="Refrigerator")` |

## Error Handling

### Product Not Found

The stock operations accept a product name only when it matches exactly or nearly: "oat" does not become "Oat milk". If `purchase_product()`, `consume_product()`, `open_product()` or `transfer_product()` returns an error with `matches`:

```json
{
  "error": "Product not found",
  "matches": ["Milk (whole)", "Milk (skim)"],
  "suggestion": "Did you mean one of these?"
}
```

Present the matches to the user and let them choose, or create a new product.

### Insufficient Stock

If `consume_product()` returns an "insufficient stock" error:

```json
{
  "error": "Not enough stock",
  "available": 0.5,
  "requested": 1.0
}
```

Tell the user: "You only have 0.5 units of [product] in stock. Did you mean to consume that much?"

### Location Not Found

If `purchase_product()` can't find the location:

```json
{
  "error": "Location not found",
  "matches": ["Refrigerator", "Fridge"],
  "suggestion": "Did you mean 'Refrigerator'?"
}
```

Grocy location names are case-sensitive. Use `get_master_data()` to discover exact names.
