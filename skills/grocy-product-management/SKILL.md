---
name: grocy-product-management
description: >
  Create and manage products in Grocy's database. Handles creating new products
  with appropriate units, locations, and expiry settings, looking up nutritional
  information from OpenFoodFacts, and managing unit conversions. Use this skill
  whenever the user wants to add a new product to Grocy, look up product
  information by barcode, attach barcodes to products, set up quantity unit
  conversions, or manage product metadata. Also trigger when the user says
  "add goat cheese to my products", "create a new product", "look up
  nutritional info for X", "scan this barcode", sends a photo of a barcode,
  says "look at my scans" / "schau dir meine Scans an" (the scan list),
  wants to change a product's unit or merge or delete a duplicate product,
  or discusses product database management. For tracking stock of existing
  products, use grocy-inventory-management instead.
---

# Product Management

Help the user create and manage products in Grocy's database. This is about the product definition (name, units, location, expiry settings) — not about stock levels (that's grocy-inventory-management).

## Before You Start

Load the **grocy-household-profile** skill for: default locations, quantity units, and product groups. These help you suggest appropriate settings for new products.

## Grocy's Product Model

Each Grocy product has:
- **Name**: The product identifier (e.g., "Whole Milk")
- **Location**: Default storage location (Refrigerator, Freezer, Pantry)
- **Quantity units**: Stock unit, purchase unit, consume unit (can differ)
- **Default best-before days**: How long until expiry (used when purchasing)
- **Product group**: Category (Dairy, Meat, Vegetables, etc.)
- **Barcodes**: Any number per product, each with a package size (`amount` in a unit) and a note (brand or variety)
- **Optional**: Description, calories, min stock level, parent product, where opened stock goes

## Available MCP Tools

### Product Queries

- `get_products(query=...)` — search existing products by name. Returns `{total, items}`, sorted by name; `limit` and `offset` page through the products and `total` counts all matches. To browse the whole catalog, page with `limit=50` instead of listing everything at once. Each product carries names next to its IDs: `location_name`, `product_group_name`, `parent_product_name`, and `qu_stock_name`/`qu_purchase_name`/`qu_consume_name` for the three units. With `details=True` each product also carries its own `unit_conversions`: `from_qu_id`/`from_qu_name`, `to_qu_id`/`to_qu_name` and `factor` (1 from unit = factor to units); the conversions that apply to all products are listed once, as `global_unit_conversions` next to `items`. It also carries `barcodes`: `id`, `barcode`, `amount` (package size), `qu_id`/`qu_name` and `note`, and the settings `move_on_open`, `default_consume_location_id`/`default_consume_location_name`, `default_best_before_days_after_open`, `quick_consume_amount` and `quick_open_amount`, and the default store (`store_id`/`store_name`). Narrow `query` before asking for details.
- `get_products(barcode=...)` — the one product that carries this barcode (matched trimmed, with whitespace collapsed, ignoring case), always with its `barcodes`; no items (`total: 0`) if no product has it.
- `lookup_product_openfoodfacts(query=..., barcode=...)` — search OpenFoodFacts for product info: name, `brands`, package size (`quantity` as printed, e.g. "500 g", and `product_quantity` + `product_quantity_unit`), nutrition, image. A barcode with a wrong GTIN check digit gives `status: "invalid_barcode"` without a lookup.

### Product Operations

- `create_product(name=..., location_name=..., location_id=..., qu_id_stock=..., qu_id_purchase=..., qu_id_consume=..., qu_stock_name=..., qu_purchase_name=..., qu_consume_name=..., default_best_before_days=..., calories=..., product_group_id=..., parent_product_name=..., parent_product_id=..., description=..., min_stock_amount=..., purchase_to_stock_factor=..., store_name=...)` — create a new product. `store_name` is the default store, where the household usually buys it (an existing store). Most parameters are optional with sensible defaults. When the purchase unit differs from the stock unit, pass `purchase_to_stock_factor` (stock units per purchase unit, e.g. 750 for a 750 g pack stocked in g): without it Grocy sets 1 purchase unit = 1 stock unit, and the result lists that in `warnings`. Same for a differing consume unit: correct the 1:1 conversion named in `warnings` with `create_quantity_unit_conversion`.
- `update_product(product_id=..., name=..., description=..., location_id=..., location_name=..., parent_product_name=..., parent_product_id=..., default_best_before_days=..., calories=..., product_group_id=..., min_stock_amount=..., treat_opened_as_out_of_stock=..., move_on_open=..., default_consume_location_name=..., default_consume_location_id=..., default_best_before_days_after_open=..., quick_consume_amount=..., quick_open_amount=..., store_name=...)` — update an existing product. Only provided fields are sent to Grocy. `treat_opened_as_out_of_stock=False` lets an opened package count towards the minimum stock (Grocy's default `True`: it does not). `move_on_open=True` with a default consume location moves opened stock there (e.g. pantry → fridge). The quick amounts are what the buttons in Grocy's stock overview book, in the stock unit. `store_name` sets the default store, `""` clears it.
- `update_product(product_id=..., qu_stock_name=..., qu_purchase_name=..., qu_consume_name=..., qu_id_stock=..., qu_id_purchase=..., qu_id_consume=..., purchase_to_stock_factor=...)` — change the units, by name or ID, as in `create_product`. The stock unit changes only while the product has no stock: otherwise the error says how much is where; book it to 0, change the unit, book it again in the new unit. Purchase and consume units that were the old stock unit follow the new one. A product that was ever in stock also needs a conversion between the old and the new stock unit first (the error says so): ask the size, e.g. `create_quantity_unit_conversion(product_name="Pickled radish", from_unit_name="jar", to_unit_name="g", factor=300)`, then change the unit. With the stock unit, the minimum stock is converted and the quick amounts are set to 1; `adjusted` in the result has the old and new values: tell the user. Without a real conversion the minimum stock keeps its number and a warning says so: ask for the right one.
- `merge_products(keep_product_name=..., keep_product_id=..., remove_product_name=..., remove_product_id=...)` — merge a duplicate into the product to keep and delete the duplicate; see "Merging a Duplicate".
- `delete_product(product_name=..., product_id=..., force=...)` — delete a product nobody needs, e.g. one created by mistake (a duplicate: `merge_products`). Refused while it has stock (the error says how much and where). Refused while recipes, shopping list or meal plan entries or child products use it (`references`); ask the user, then `force=True` deletes it anyway and Grocy removes those entries with it. Grocy cannot restore a deleted product.

### Barcode Operations

- `add_product_barcode(barcode=..., product_name=..., product_id=..., amount=..., unit_name=..., note=..., store_name=...)` — attach a barcode to a product. `amount` is the package size in `unit_name` (default: the product's stock unit); `note` is the brand or variety and lands on stock entries booked with the barcode. All-digit barcodes of 8, 12, 13 or 14 digits must pass the GTIN check digit. `store_name` sets the store the barcode belongs to (an existing one), `""` clears it. On a barcode the product already has, `amount`, `note` and `store_name` update it (`status: "updated"`), e.g. to add the package size later; otherwise it returns `status: "unchanged"`. It returns an error naming `existing_product` if another product has it.
- `remove_product_barcode(barcode=...)` — remove a barcode from the product that carries it.
- `get_scan_list(clear=...)` — the **scan list**: products the user scanned or typed on the scanner page without a location, to talk about. `products` (with `count` = packages: times scanned, or a fraction such as 1.5 the user entered for an opened one, `barcodes`, and `stock`: total and per location), `unknown_barcodes` (with the cached `openfoodfacts` hint, or null), `unknown_names` (with `candidates`). Reading does not empty it; `clear=True` empties an empty or booked list, `clear=True, force=True` drops products still on it (only after the user agreed).
- `update_scan_list(changes=[...])` — change scan list lines: `{name, product_name | product_id}` assigns a typed name to an existing product (counts merge with that product's line), `{barcode | name | product_id, count}` sets the packages (0 removes), `{..., remove: true}` drops a line. An unknown barcode is assigned with `add_product_barcode` instead; its line then resolves on its own.

### Unit Operations

- `create_quantity_unit_conversion(factor=..., from_unit_name=..., from_qu_id=..., to_unit_name=..., to_qu_id=..., product_name=..., product_id=..., overwrite=...)` — create a unit conversion (1 from unit = factor to units), units and product by name or ID; without a product it applies to all products. Grocy adds the inverse conversion itself. The 1:1 conversion Grocy creates for a new product is replaced (`status: "updated"`, `previous_factor`). Any other existing factor stays: `status: "exists"` returns the current one. Ask the user which factor is right, and only then pass `overwrite=True`; recipes and stock bookings calculate with it.
- `delete_quantity_unit_conversion(from_unit_name=..., from_qu_id=..., to_unit_name=..., to_qu_id=..., product_name=..., product_id=...)` — delete a conversion and its inverse, e.g. a contradicting second one (jar → ml next to jar → g). Without a product only a global conversion is deleted; when none matches, the error lists `existing_conversions`.

Tools that change data accept a product name (also a parent product) only when it matches exactly or nearly: "oat" does not become "Oat milk". Otherwise they return the candidate `matches`; ask the user, or pass the exact name or the ID.

### Lookups

- `get_master_data()` — list storage locations, quantity units and product groups with their IDs, in one call
- `create_location(name=..., description=..., is_freezer=...)`, `create_product_group(name=..., description=...)` — add a location or product group the user agreed on; an existing one with the same name (ignoring case) is returned as `status: "exists"` instead of a duplicate

## Workflow: Create a New Product

**Create New Products**

### Step 1: Check if Product Exists, Then Look for Similar Ones

```
User: "Add goat cheese to my products"
Agent: get_products(query="goat cheese")
```

If found: "Goat cheese already exists in your product list. Did you want to add it to your stock instead?"

If not found, search for **similar** products before creating anything: singular and plural, synonyms and other names in the user's language (Möhren ↔ Karotten, Gouda ↔ Käsescheiben), the generic form (Gouda → Käse), other languages, a shorter name ("cheese"), fresh ↔ dried (thyme ↔ dried thyme), puree ↔ the raw product, other syrups or nuts that do the same job. Run a few `get_products(query=...)` calls with the main word. If no search finds anything, list the products of the target location (`get_stock(location_name=...)`, or page `get_products(limit=50)` and look at `location_name`) and check them for the same thing under another name. If something fits, propose it: "You have Dried thyme — use that instead (about 1/3 of the fresh amount)?" Create a new product only when the user wants it or nothing fits. Duplicate products split stock and barcodes.

### Step 2: Gather Information

If not found, collect:
1. **Name**: Confirm or refine (e.g., "Goat Cheese" vs "Soft Goat Cheese")
2. **Location**: Where is it typically stored?
3. **Units**: How is it bought? Container and its size, or loose by weight (see "How Detailed to Track")
4. **Expiry**: How long does it typically last?
5. **Group**: What category?

### Step 3: Optional - Lookup Nutritional Info

```
Agent: lookup_product_openfoodfacts(query="goat cheese")
```

If found, offer to use the nutritional data (calories, etc.).

Never take a package size from OpenFoodFacts for multi-packs (eggs, yoghurt, cans in a tray) without asking: its `quantity` is often one item or something else entirely (a pack of 10 eggs listed as "3"). Ask how many are in the pack.

### Step 4: Create the Product

```
Agent: create_product(
  name="Goat Cheese",
  location_name="Refrigerator",
  qu_stock_name="pack",
  default_best_before_days=14,
  calories=364  # from OpenFoodFacts
)
Agent: create_quantity_unit_conversion(product_name="Goat Cheese", from_unit_name="pack", to_unit_name="g", factor=150)
```

Ask the package size if you don't know it. If the purchase unit differs from the stock unit, pass `purchase_to_stock_factor` too: without it Grocy counts one purchase unit as one stock unit.

### Example Conversation

```
User: "Add goat cheese to my products"

Agent: "I'll create Goat Cheese. Let me check if it already exists..."
[calls get_products(query="goat cheese")]

Agent: "No existing product found. I'll set it up:
- Name: Goat Cheese
- Location: Refrigerator (typical for cheese)
- Stock unit: pack (150 g)
- Expiry: 14 days (typical for soft cheese)
- Category: Dairy

Should I look up nutritional information from OpenFoodFacts?"

User: "Yes"

Agent: [calls lookup_product_openfoodfacts(query="goat cheese")]
"Found: 364 calories per 100g. I'll add that.

Creating the product now..."
[calls create_product(...)]

Agent: "Done! Goat Cheese is now in your product list. Would you like to add some to your stock?"
```

## Workflow: Barcode Conversation

The user sends a photo of a barcode (or types the digits) and says what it is, or asks what it is.

1. **Read the digits.** Read the number printed under the bars, all of it (EAN-13 has 13 digits, EAN-8 has 8). The tools check the GTIN check digit: an error or `status: "invalid_barcode"` mentioning the check digit means a digit is misread. Read again, or ask the user to type the digits. Never guess a digit.
2. **Known barcode?** `get_products(barcode="...")`. If a product carries it, say which one, with its package size and note.
3. **Unknown barcode:** `lookup_product_openfoodfacts(barcode="...")` for name, brand and package size, then search similar Grocy products (`get_products(query=...)` with the main word, see "Check if Product Exists" above).
4. **Propose, by "How Detailed to Track" below:** by default attach the barcode to an existing product (`add_product_barcode` with `amount` = package size and `note` = brand or variety). Create a new product only if nothing fits; then propose name, location, units and best-before days in one message and attach the barcode after `create_product`.
5. **Master data only.** A barcode conversation changes products and barcodes, not stock or the shopping list. Book stock (`purchase_product`, `consume_product`) or change the list only if the user says what happened ("just bought it", "this one is empty", "put it on the list").

```
User: [photo of a barcode] "We have this now"
Agent: [reads 4006381333931; get_products(barcode="4006381333931") → no items]
Agent: [lookup_product_openfoodfacts(barcode="4006381333931") → "Smoky BBQ Sauce", brand "Example Farm", 300 ml]
Agent: [get_products(query="BBQ", details=True) → "BBQ sauce", stock unit bottle, 1 bottle = 250 ml, barcodes for two other varieties]
Agent: "That's Example Farm Smoky BBQ Sauce, 300 ml. I'll add it to your BBQ sauce as another variety (300 ml, note "Example Farm Smoky"). OK?"
User: "Yes"
Agent: add_product_barcode(product_name="BBQ sauce", barcode="4006381333931", amount=300, unit_name="ml", note="Example Farm Smoky")
Agent: "Done. Scanning it now books 1.2 bottles of BBQ sauce. Did you just buy it, or is it already in stock?"
```

## Workflow: Scan List

The user scanned products on the scanner page (*Scan list*, its start screen; no location) and wants to talk about them: "look at my scans", "put these together", "what are these".

1. **Fetch.** `get_scan_list()`. Empty: ask them to scan on the page first.
2. **Talk about them.** Name each product with its stock (`stock.locations`) and work through unknown barcodes and names as in the Barcode Conversation above (`openfoodfacts` set: no new lookup needed; `candidates` for typed names). A typed name that means an existing product ("Breze" is the Brezel), a wrong count or a line the user wants gone: `update_scan_list`. "Put these together" usually means one product for several barcodes (see Merging a Duplicate) or moving stock into one location (`transfer_product`).
3. **Nothing is booked by default.** The list is no purchase, and it becomes an inventory only when the user says so ("that is the fridge"): then use grocy-inventory-count (`book_scan_list_as_inventory`). The user consumes and opens products on the page itself (they then leave the list), so what is still on it was not booked there. Change products and barcodes as agreed; book stock only on an explicit request ("I just bought these", "move them to the pantry").
4. **Clear when done.** Ask whether to empty the list; on yes, `get_scan_list(clear=True, force=True)`: it also removes leftover lines after a booking. Otherwise it stays for the next conversation.

## How Detailed to Track

This section is the rule for units and product cuts; other skills refer to it.

**As coarse as possible, as fine as needed.** Track at the level the household buys and decides at: the pack, not the slice. Every extra unit or conversion is one more fact someone has to keep true.

### Units

- **Packaged goods** (can, jar, bottle, pack): stock unit = the container unit. When its size is known, add one product-specific conversion to g or ml, so recipes and other package sizes still compute: `create_quantity_unit_conversion(product_name="Tomato sauce", from_unit_name="jar", to_unit_name="g", factor=400)`.
- **Loose produce sold by weight** (bananas, apples, onions): stock unit = piece, with a product-specific kg → piece conversion (see "Setting Up Conversions").
- **Finer only where recipes count single items.** Eggs are stocked in pieces, with a pack → piece conversion (10), because recipes ask for them one by one.
- **No smaller unit for detail.** A recipe that needs two slices of cheese from a pack of ten takes 0.2 pack; don't introduce a "slice" unit.
- **No second unit "for information".** One conversion to the unit recipes use is enough: a jar of sauce gets g, not g and ml.
- **Don't guess.** If a package size is unknown, ask the user, or settle it with the first receipt (all such questions in one message, see grocy-receipt-import). Never leave Grocy's 1:1 placeholder or an invented factor in place.

If an existing product is tracked in the wrong unit (mustard in ml instead of g, home-made pickles in g instead of jars), change it with `update_product(qu_stock_name=...)` instead of creating a second product; see `update_product` above for the stock condition.

### One Product, a Parent with Children, or Separate Products

Ask in this order:

1. **Used the same way, in the same amounts?** No → **separate products** (chili powder ↔ chili flakes, dried ↔ fresh mince).
2. **Does any recipe ask for one specific variety?**
   - **No → one product** (the normal case). Each brand, package size and flavour is another barcode or receipt alias on it, with its package size as `amount` and the brand or variety as `note`.
   - **Yes → a parent product with one child per variety** ("Onion" with "Red onion"; "Flour" with "Rye flour"). Recipes point to the parent unless they need the variety.
3. **Before creating anything**, search existing products (singular and plural, synonyms, the household's language; see "Check if Product Exists"). A duplicate splits stock, barcodes and aliases.

When unsure, start with one product: making a variety a child later is cheap.

**One product, many barcodes**, for example BBQ sauces of different brands and flavours:

1. Stock unit by the rules above (bottle, with a conversion to ml).
2. One barcode per variety: `amount` = package size, in `unit_name` if it is not the stock unit (`amount=300, unit_name="ml"`); `note` = brand or variety. The note is copied onto stock entries, so the variety stays visible in stock.
3. Minimum stock > 0 in the stock unit (`min_stock_amount=1` means "buy again when the last package is opened"; with `treat_opened_as_out_of_stock=False`, "when empty").
4. Default location for closed packages; `move_on_open=True` with `default_consume_location_name` (e.g. "Fridge") for opened ones, and `default_best_before_days_after_open` if it keeps less long once opened.
5. Before attaching a barcode, `add_product_barcode` checks whether another product has it and names that product. That product is often a duplicate: ask the user which one to keep.

**Parent and children:**

- Children are varieties, not brands; brands stay barcodes on the child.
- Children have the parent's stock unit, or a real conversion to it: without one, Grocy counts one child unit as one parent unit.
- Barcodes and receipt aliases go on children only; the minimum stock goes on the parent.
- The parent has no stock of its own, unless it is itself the standard variety ("Onion" for the yellow ones). Grocy's "disable own stock" and "accumulate sub-products' min. stock" settings can't be set with these tools: ask the user to set them in Grocy.
- Children don't inherit units, location, conversions or best-before days: set them on each child. The parent carries no price, and consuming for a recipe uses any child.

### Merging a Duplicate

`merge_products` moves everything that hangs on the duplicate (stock with dates and prices, journal, barcodes, conversions, recipe ingredients, shopping list, meal plan) to the product you keep, then deletes the duplicate. Grocy cannot undo it.

1. `get_products(query=..., details=True)` for both: units, conversions, barcodes, minimum stock, parent.
2. Ask the user: which one stays, and that the other one will be deleted. The kept product's name, location and other settings stay as they are.
3. `merge_products(keep_product_name="Oat flakes", remove_product_name="Rolled oats")`.
4. The duplicate's minimum stock and parent are not carried over: ask, then set them with `update_product`.

If it refuses, nothing has changed, and the `suggestion` says what to do first. Different stock units: change one of them with `update_product(qu_stock_name=...)`, which needs that product to have no stock. If the duplicate has stock, note amount, best-before date and location (`get_stock`), book it to 0, change its unit, merge, then book the stock on the kept product in its unit.

## Quantity Unit Handling

Grocy distinguishes three unit types:
- **Stock unit**: How it's counted in inventory (e.g., packs)
- **Purchase unit**: How it's bought (usually the same)
- **Consume unit**: How it's used in recipes (e.g., grams)

### Example: Butter

- Stock, purchase unit: pack — "I have 2 packs of butter"
- Conversion pack → g — "Recipe needs 125 g butter" (0.5 pack)

### Setting Up Conversions

First check what exists with `get_products(query="Butter", details=True)`, then create the missing conversion (the same call corrects the 1:1 conversion Grocy creates on its own when a product's purchase or consume unit differs from its stock unit; any other factor changes only with `overwrite=True`, after asking the user):

```
Agent: create_quantity_unit_conversion(
  product_name="Butter",
  from_unit_name="pack",
  to_unit_name="g",
  factor=250       # 1 pack = 250g
)
```

A product stocked in pieces but sold by weight (bananas, loose apples) needs a kg → piece conversion before a weight can be booked: ask the user once how many pieces make a kilogram, then `create_quantity_unit_conversion(product_name="Bananas", from_unit_name="kg", to_unit_name="piece", factor=6)`.

## Product Defaults from Household Profile

Use the household profile to suggest defaults:

| Product Type | Location | Expiry | Units |
|--------------|----------|--------|-------|
| Dairy | Refrigerator | 7-14 days | pack, bottle (→ g, ml) |
| Meat | Refrigerator/Freezer | 3 days / 90 days | pack (→ g) |
| Vegetables | Refrigerator | 7 days | piece (kg → piece) |
| Pantry items | Pantry | 365+ days | pack, can, jar (→ g) |
| Frozen | Freezer | 90 days | pack (→ g) |

## Common Query Patterns

| User request | Tool sequence |
|--------------|---------------|
| "Add [product] to products" | Check exists → gather info → `create_product()` |
| "Create a new product" | Interactive workflow |
| "Look up [product]" | `lookup_product_openfoodfacts(query="...")` |
| "Scan barcode 123..." / photo of a barcode | `get_products(barcode="...")` → if unknown `lookup_product_openfoodfacts(barcode="...")` + similar products → `add_product_barcode()` |
| "What is this barcode?" | `get_products(barcode="...")` |
| "Remove this barcode" | `remove_product_barcode(barcode="...")` |
| "Count X in jars, not grams" | `update_product(product_id=..., qu_stock_name="jar")` (no stock, see above) |
| "Delete the duplicate X" | ask which one stays → `merge_products(keep_product_name="...", remove_product_name="...")` |
| "Look at my scans" | `get_scan_list()` → talk, book nothing unasked → ask, then `get_scan_list(clear=True, force=True)` |
| "What units are available?" | `get_master_data()` → `quantity_units` |
| "What locations exist?" | `get_master_data()` → `locations` |

## Error Handling

### Product Already Exists

```json
{
  "status": "error",
  "error": "Product 'Goat Cheese' already exists",
  "existing_product": {"id": 42, "name": "Goat Cheese"},
  "suggestion": "Use the existing product or choose a different name"
}
```

Options:
1. Use existing product (for stock operations)
2. Create with different name (e.g., "Aged Goat Cheese")

### Unit Not Found

If the specified unit doesn't exist:

```json
{
  "error": "Unit not found",
  "matches": ["gram", "grams", "g"],
  "suggestion": "Did you mean 'g'?"
}
```

Use `get_master_data()` to discover available units.

### Location Not Found

If the location doesn't exist:

```json
{
  "error": "Location not found",
  "matches": ["Refrigerator", "Fridge"],
  "suggestion": "Did you mean 'Refrigerator'?"
}
```

Use `get_master_data()` to discover available locations.

### Barcode Belongs to Another Product

```json
{
  "status": "error",
  "error": "Barcode '4006381333931' already belongs to product 'Steak sauce' (ID 17)",
  "existing_product": {"id": 17, "name": "Steak sauce"}
}
```

Tell the user. If the two products are duplicates, ask which to keep and merge them (see "Merging a Duplicate"). If only the barcode is on the wrong product, move it with `remove_product_barcode` and `add_product_barcode`.

### Barcode Fails the Check Digit

The digits were misread. Read the photo again or ask the user to type the number.

### OpenFoodFacts No Results

If barcode or query returns no results:
"I couldn't find that product in OpenFoodFacts. You can still create it manually — just tell me the details."

## Best Practices

1. **Generic names**: Use "Milk" not "Brand X Milk"; brands and varieties go into barcode notes
2. **Consistent capitalization**: "Goat Cheese" not "goat cheese"
3. **Appropriate specificity**: "Milk" unless a recipe asks for a kind; then a parent with children (see "How Detailed to Track")
4. **Set expiry wisely**: Use profile defaults, adjust for specific products
5. **Use product groups**: Helps with organization and reporting

## Integration with Other Skills

- **grocy-inventory-management**: After creating product, add stock there
- **grocy-inventory-count**: The scan list booked as the inventory of one location
- **grocy-recipe-import**: May need to create products for recipe ingredients
- **grocy-shopping-list**: Products must exist before adding to shopping list
- **grocy-household-profile**: Provides default locations, units, groups
