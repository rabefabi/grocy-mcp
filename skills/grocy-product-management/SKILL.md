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

- `get_products(query=...)` — search existing products by name. Returns `{total, items}`, sorted by name; `limit` and `offset` page through the products and `total` counts all matches. To browse the whole catalog, page with `limit=50` instead of listing everything at once. Each product carries names next to its IDs: `location_name`, `product_group_name`, `parent_product_name`, and `qu_stock_name`/`qu_purchase_name`/`qu_consume_name` for the three units. With `details=True` each product also carries `unit_conversions`: `from_qu_id`/`from_qu_name`, `to_qu_id`/`to_qu_name` and `factor` (1 from unit = factor to units); `product_id: null` marks a conversion that applies to all products. It also carries `barcodes`: `id`, `barcode`, `amount` (package size), `qu_id`/`qu_name` and `note`. Narrow `query` before asking for details.
- `get_products(barcode=...)` — the one product that carries this barcode (matched trimmed, with whitespace collapsed, ignoring case), always with its `barcodes`; no items (`total: 0`) if no product has it.
- `lookup_product_openfoodfacts(query=..., barcode=...)` — search OpenFoodFacts for product info: name, `brands`, package size (`quantity` as printed, e.g. "500 g", and `product_quantity` + `product_quantity_unit`), nutrition, image. A barcode with a wrong GTIN check digit gives `status: "invalid_barcode"` without a lookup.

### Product Operations

- `create_product(name=..., location_name=..., location_id=..., qu_id_stock=..., qu_id_purchase=..., qu_id_consume=..., qu_stock_name=..., qu_purchase_name=..., qu_consume_name=..., default_best_before_days=..., calories=..., product_group_id=..., parent_product_name=..., parent_product_id=..., description=..., min_stock_amount=..., purchase_to_stock_factor=...)` — create a new product. Most parameters are optional with sensible defaults. When the purchase unit differs from the stock unit, pass `purchase_to_stock_factor` (stock units per purchase unit, e.g. 750 for a 750 g pack stocked in g): without it Grocy sets 1 purchase unit = 1 stock unit, and the result lists that in `warnings`. Same for a differing consume unit: correct the 1:1 conversion named in `warnings` with `create_quantity_unit_conversion`.
- `update_product(product_id=..., name=..., description=..., location_id=..., location_name=..., parent_product_name=..., parent_product_id=..., default_best_before_days=..., calories=..., product_group_id=..., min_stock_amount=..., move_on_open=..., default_consume_location_name=..., default_consume_location_id=..., default_best_before_days_after_open=...)` — update an existing product. Only provided fields are sent to Grocy. `move_on_open=True` with a default consume location moves opened stock there (e.g. pantry → fridge).

### Barcode Operations

- `add_product_barcode(barcode=..., product_name=..., product_id=..., amount=..., unit_name=..., note=...)` — attach a barcode to a product. `amount` is the package size in `unit_name` (default: the product's stock unit); `note` is the brand or variety and lands on stock entries booked with the barcode. All-digit barcodes of 8, 12, 13 or 14 digits must pass the GTIN check digit. Returns `status: "unchanged"` if the product already has the barcode, and an error naming `existing_product` if another product has it.
- `remove_product_barcode(barcode=...)` — remove a barcode from the product that carries it.

### Unit Operations

- `create_quantity_unit_conversion(factor=..., from_unit_name=..., from_qu_id=..., to_unit_name=..., to_qu_id=..., product_name=..., product_id=...)` — create a unit conversion (1 from unit = factor to units), units and product by name or ID; without a product it applies to all products. Grocy adds the inverse conversion itself. If the conversion between these units already exists, its factor is replaced (`status: "updated"`, `previous_factor`); use this to correct a wrong factor, such as the 1:1 conversion Grocy creates for a new product.

Tools that change data accept a product name (also a parent product) only when it matches exactly or nearly: "oat" does not become "Oat milk". Otherwise they return the candidate `matches`; ask the user, or pass the exact name or the ID.

### Lookups

- `get_master_data()` — list storage locations, quantity units and product groups with their IDs, in one call

## Workflow: Create a New Product

**Create New Products**

### Step 1: Check if Product Exists, Then Look for Similar Ones

```
User: "Add goat cheese to my products"
Agent: get_products(query="goat cheese")
```

If found: "Goat cheese already exists in your product list. Did you want to add it to your stock instead?"

If not found, search for **similar** products before creating anything: synonyms and other languages, a shorter name ("cheese"), fresh ↔ dried (thyme ↔ dried thyme), puree ↔ the raw product, other syrups or nuts that do the same job. Run a few `get_products(query=...)` calls with the main word. If something fits, propose it: "You have Dried thyme — use that instead (about 1/3 of the fresh amount)?" Create a new product only when the user wants it or nothing fits. Duplicate products split stock and barcodes and are hard to merge later.

### Step 2: Gather Information

If not found, collect:
1. **Name**: Confirm or refine (e.g., "Goat Cheese" vs "Soft Goat Cheese")
2. **Location**: Where is it typically stored?
3. **Units**: What unit for stock/purchase/consume?
4. **Expiry**: How long does it typically last?
5. **Group**: What category?

### Step 3: Optional - Lookup Nutritional Info

```
Agent: lookup_product_openfoodfacts(query="goat cheese")
```

If found, offer to use the nutritional data (calories, etc.).

### Step 4: Create the Product

```
Agent: create_product(
  name="Goat Cheese",
  location_name="Refrigerator",
  qu_stock_name="g",
  default_best_before_days=14,
  calories=364  # from OpenFoodFacts
)
```

If it is bought in another unit than it is stocked in, ask how much one purchase unit holds and pass it: `qu_purchase_name="pack", purchase_to_stock_factor=150` for a 150 g pack. Never leave the factor out: Grocy would count one pack as 1 g.

### Example Conversation

```
User: "Add goat cheese to my products"

Agent: "I'll create Goat Cheese. Let me check if it already exists..."
[calls get_products(query="goat cheese")]

Agent: "No existing product found. I'll set it up:
- Name: Goat Cheese
- Location: Refrigerator (typical for cheese)
- Stock unit: grams (g)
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
4. **Propose, by the playbook below:** by default attach the barcode to an existing product (`add_product_barcode` with `amount` = package size in the product's stock unit and `note` = brand or variety). Create a new product only if nothing fits; then propose name, location, units and best-before days in one message and attach the barcode after `create_product`.
5. **Master data only.** A barcode conversation changes products and barcodes, not stock or the shopping list. Book stock (`purchase_product`, `consume_product`) or change the list only if the user says what happened ("just bought it", "this one is empty", "put it on the list").

```
User: [photo of a barcode] "We have this now"
Agent: [reads 4006381333931; get_products(barcode="4006381333931") → no items]
Agent: [lookup_product_openfoodfacts(barcode="4006381333931") → "Smoky BBQ Sauce", brand "Example Farm", 300 ml]
Agent: [get_products(query="BBQ") → "BBQ sauce", stock unit ml, barcodes for two other varieties]
Agent: "That's Example Farm Smoky BBQ Sauce, 300 ml. I'll add it to your BBQ sauce as another variety (300 ml, note "Example Farm Smoky"). OK?"
User: "Yes"
Agent: add_product_barcode(product_name="BBQ sauce", barcode="4006381333931", amount=300, note="Example Farm Smoky")
Agent: "Done. Scanning it now books 300 ml of BBQ sauce. Did you just buy it, or is it already in stock?"
```

## Playbook: Interchangeable Varieties (One Product, Many Barcodes)

When the household doesn't care which variety or brand it has (cooking, shopping and stock treat them alike), for example BBQ sauces of different brands and flavours:

1. **One product**, stock unit fine-grained (ml or g), so recipes compute exact amounts.
2. **One barcode per variety**, `amount` = package size in the stock unit (different sizes are no problem), `note` = brand or variety. The note is copied onto stock entries, so the variety stays visible in stock.
3. **Minimum stock** > 0 in the stock unit (`min_stock_amount=1` means "buy again when empty").
4. **Default location** for closed packages; `move_on_open=True` with `default_consume_location_name` (e.g. "Fridge") for opened ones, and `default_best_before_days_after_open` if it keeps less long once opened.
5. **Parent and child products only** when stock or price per variety matters, or the varieties already exist as separate products. Costs: children don't inherit units, location or conversions, the parent carries no price, and consuming for a recipe can't choose the child.
6. **Before attaching a barcode**, `add_product_barcode` checks whether another product has it and names that product. That product is often a duplicate: ask the user which one to keep.

## Quantity Unit Handling

Grocy distinguishes three unit types:
- **Stock unit**: How it's counted in inventory (e.g., grams)
- **Purchase unit**: How it's bought (e.g., packages)
- **Consume unit**: How it's used in recipes (e.g., tablespoons)

### Example: Butter

- Stock unit: grams (g) — "I have 500g of butter"
- Purchase unit: pack — "I bought 2 packs of butter"
- Consume unit: tablespoons — "Recipe needs 2 tbsp butter"

### Setting Up Conversions

If purchase and consume units differ from stock, first check what exists with `get_products(query="Butter", details=True)`, then create the missing conversions or correct wrong ones (the same call replaces an existing factor; Grocy creates 1 pack = 1 g on its own when a product's purchase unit is pack and its stock unit g):

```
Agent: create_quantity_unit_conversion(
  product_name="Butter",
  from_unit_name="pack",
  to_unit_name="g",
  factor=250       # 1 pack = 250g
)

Agent: create_quantity_unit_conversion(
  product_name="Butter",
  from_unit_name="tbsp",
  to_unit_name="g",
  factor=14        # 1 tbsp = 14g
)
```

A product stocked in pieces but sold by weight (bananas, loose apples) needs a kg → piece conversion before a weight can be booked: ask the user once how many pieces make a kilogram, then `create_quantity_unit_conversion(product_name="Bananas", from_unit_name="kg", to_unit_name="piece", factor=6)`.

## Product Defaults from Household Profile

Use the household profile to suggest defaults:

| Product Type | Location | Expiry | Units |
|--------------|----------|--------|-------|
| Dairy | Refrigerator | 7-14 days | g, ml |
| Meat | Refrigerator/Freezer | 3 days / 90 days | g |
| Vegetables | Refrigerator | 7 days | g, Piece |
| Pantry items | Pantry | 365+ days | g, Piece |
| Frozen | Freezer | 90 days | g, Piece |

## Common Query Patterns

| User request | Tool sequence |
|--------------|---------------|
| "Add [product] to products" | Check exists → gather info → `create_product()` |
| "Create a new product" | Interactive workflow |
| "Look up [product]" | `lookup_product_openfoodfacts(query="...")` |
| "Scan barcode 123..." / photo of a barcode | `get_products(barcode="...")` → if unknown `lookup_product_openfoodfacts(barcode="...")` + similar products → `add_product_barcode()` |
| "What is this barcode?" | `get_products(barcode="...")` |
| "Remove this barcode" | `remove_product_barcode(barcode="...")` |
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

Tell the user. If the two products are duplicates, ask which to keep; move the barcode with `remove_product_barcode` and `add_product_barcode`.

### Barcode Fails the Check Digit

The digits were misread. Read the photo again or ask the user to type the number.

### OpenFoodFacts No Results

If barcode or query returns no results:
"I couldn't find that product in OpenFoodFacts. You can still create it manually — just tell me the details."

## Best Practices

1. **Generic names**: Use "Milk" not "Brand X Milk"; brands and varieties go into barcode notes
2. **Consistent capitalization**: "Goat Cheese" not "goat cheese"
3. **Appropriate specificity**: "Whole Milk" if you track different milk types, "Milk" if you don't
4. **Set expiry wisely**: Use profile defaults, adjust for specific products
5. **Use product groups**: Helps with organization and reporting

## Integration with Other Skills

- **grocy-inventory-management**: After creating product, add stock there
- **grocy-recipe-import**: May need to create products for recipe ingredients
- **grocy-shopping-list**: Products must exist before adding to shopping list
- **grocy-household-profile**: Provides default locations, units, groups
