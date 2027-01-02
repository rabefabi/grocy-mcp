---
name: grocy-shopping-list
description: >
  Manage shopping lists in Grocy. Handles viewing the current shopping list,
  adding items (products or free text), removing items, and generating shopping lists from
  recipes. Use this skill whenever the user wants to see their shopping list,
  add items to buy, remove items, or generate a list from recipes they want
  to cook. Also trigger when the user says "what do I need to buy", "add milk
  to the list", "remove eggs from the list", "I bought everything", or wants
  to prepare for shopping. For recipe discovery, use grocy-recipe-discovery.
  For logging actual purchases after shopping, use grocy-inventory-management;
  with a receipt (eBon, PDF or photo), use grocy-receipt-import.
---

# Shopping List Management

Help the user manage their shopping list — what they need to buy before they go shopping.

## Before You Start

Load the **grocy-household-profile** skill for: quantity units (to format amounts consistently).

## Grocy Specifics: Products and Free Text

An item on the list is either a Grocy product or **free text**: a one-off such as "Wrapping paper" that needs no product. Free text has only a name (in `note`, with `product_id` null) and an amount without a unit. It has no stock, minimum or recipe, and a receipt import does not touch it.

Use a product whenever one exists. Create a new one only when the household wants stock, a minimum stock or recipes for it.

The user ticks items off in a Grocy app or the web interface: `done` is 1. A ticked item is in the cart or bought, but not booked into stock.

## Available MCP Tools

### Shopping List Queries

- `get_shopping_list()` — get all items on all shopping lists. Returns product names, unit names, amounts, notes and `done`. `amount` is in `unit_name`, usually the purchase unit (2 pack); when that differs from the stock unit, `stock_amount` and `stock_unit_name` give the same amount in the stock unit (1000 g).

### Shopping List Operations

- `add_to_shopping_list(product_name=..., product_id=..., amount=..., unit_name=..., note=...)` — add a product to the shopping list. `amount` is in the product's purchase unit unless you pass `unit_name` (e.g. `amount=250, unit_name="g"`); a unit without a conversion to the stock unit returns an error with `valid_units`. An open item of the product grows by `amount`; a ticked one is opened again with the new amount and note.
- `add_to_shopping_list(free_text=..., amount=...)` — add a one-off item without a product. No other parameter is allowed. Returns the `item_id`; `status: "exists"` means the same text is already open on the list and nothing changed.
- `remove_from_shopping_list(product_name=..., product_id=..., amount=..., unit_name=...)` — remove a product from the list. Without `amount`, removes the product from every shopping list. `amount` and `unit_name` work as in `add_to_shopping_list`.
- `remove_from_shopping_list(item_id=...)` — remove one item by its `id` from `get_shopping_list()`. The way to remove free text.
- `remove_from_shopping_list(done_only=True)` — remove all ticked items on every list. Open items stay.

Product names must match exactly or nearly. "oat" does not become "Oat milk": the tool returns the candidate `matches` instead, and you ask the user or pass the exact name or `product_id`.
- `add_recipe_missing_to_shopping_list(recipe_id=..., recipe_name=...)` — add missing ingredients from a recipe to the shopping list. **Grocy calculates what's missing automatically.**

## Workflow: View Shopping List

```
User: "What do I need to buy?"
Agent: get_shopping_list()
```

### Response Format

```
📝 Shopping List (5 items):

| Product | Amount | Note |
|---------|--------|------|
| Milk | 2 liters | - |
| Eggs | 1 dozen | free-range |
| Bread | 1 loaf | whole wheat |
| Butter | 250g | - |
| Cheese | 200g | for pasta |
```

Show free text by its `note` in the Product column. Leave ticked items out, or list them separately as done.

If nothing is open:
"Your shopping list is empty. Would you like to add items, or generate a list from recipes you want to cook?"

## Workflow: Add Items

### Single Item

```
User: "Add milk to the list"
Agent: add_to_shopping_list(product_name="Milk", amount=1)
```

### Multiple Items

```
User: "Add milk, eggs, and bread"
Agent:
  add_to_shopping_list(product_name="Milk", amount=1)
  add_to_shopping_list(product_name="Eggs", amount=1)
  add_to_shopping_list(product_name="Bread", amount=1)
```

### With Notes

```
User: "Add eggs, make sure they're free-range"
Agent: add_to_shopping_list(product_name="Eggs", amount=1, note="free-range")
```

### Product or Free Text

Always try `product_name` first. It is never turned into free text by itself, so a typo does not end up on the list. If it returns an error:

1. **`No product found`**: nothing is similar. The `matches` are only the nearest names with a low `score`; ignore them. Add it as free text without asking.
2. **`No confident product match` or `Ambiguous product name`**: read the `matches`. If one could be what the user means, ask one short question: "I know Whole Milk, Skim Milk and Oat Milk. Which one?" The comparison looks at letters, not meaning, so many matches are wrong: if none can be meant (baking paper for wrapping paper), add it as free text without asking.

```
User: "Add wrapping paper"
Agent: add_to_shopping_list(product_name="Wrapping paper")   # No product found
Agent: add_to_shopping_list(free_text="Wrapping paper")
Agent: "Wrapping paper is on the list."
```

Do not offer to create a product for a one-off. When the user wants to track it, switch to grocy-product-management.

`'...' is a product, not free text`: add it with `product_name`. To change the amount or text of a free text item, remove it by `item_id` and add it again.

## Workflow: Remove Items

### Remove All of a Product

```
User: "Remove milk from the list"
Agent: remove_from_shopping_list(product_name="Milk")
```

### Remove Specific Amount

```
User: "Remove one carton of milk (I bought some)"
Agent: remove_from_shopping_list(product_name="Milk", amount=1)   # 1 purchase unit
User: "Take 500 ml of milk off the list"
Agent: remove_from_shopping_list(product_name="Milk", amount=500, unit_name="ml")
```

### Remove Free Text

```
User: "We don't need the wrapping paper any more"
Agent: get_shopping_list()                       # note "Wrapping paper", id 42
Agent: remove_from_shopping_list(item_id=42)
```

### Remove Ticked Items

`remove_from_shopping_list(done_only=True)` needs no confirmation when the user asks for it, but book the purchases first (see "Shopping Complete").

### Clear Entire List

```
User: "Clear my shopping list"
Agent: get_shopping_list()
Agent: "Are you sure you want to remove all 5 items from your shopping list?"
User: "Yes"
Agent: remove_from_shopping_list(item_id=...) for each item on the list
```

There is no bulk delete for open items: read the list, confirm with the user, then remove each item.

## Workflow: Generate from Recipes

**Let Grocy do the math.** Don't manually calculate missing ingredients — use the built-in tool.

```
User: "Add ingredients for Pasta Carbonara to my shopping list"
Agent: add_recipe_missing_to_shopping_list(recipe_name="Pasta Carbonara")
```

This automatically:
1. Checks current stock for each ingredient
2. Calculates what's missing
3. Adds only the missing amounts to the shopping list

### Multiple Recipes

```
User: "I want to cook Pasta Carbonara and Vegetable Stir Fry this week"
Agent:
  add_recipe_missing_to_shopping_list(recipe_name="Pasta Carbonara")
  add_recipe_missing_to_shopping_list(recipe_name="Vegetable Stir Fry")
```

Grocy handles aggregation — if both recipes need onions, the amounts are combined.

### Ticked Ingredients

Grocy counts ticked items as still on the list: an ingredient that is ticked grows by the missing amount but stays ticked, so it gets overlooked in the shop. If `get_shopping_list()` shows ticked items, finish "Shopping Complete" before you add a recipe.

### Response After Adding Recipe

```
"I've added missing ingredients for Pasta Carbonara to your shopping list:
- 200g Pasta (had 0g, need 200g)
- 100g Parmesan (had 50g, need 50g more)

You already have: Eggs (6), Bacon (8 slices)"
```

## Workflow: Shopping Complete

With a receipt (eBon, PDF or photo of the receipt), use **grocy-receipt-import**: it books the purchases and reduces the shopping list in one go.

**Book first, then remove.** The ticked items are the record of what was bought. Besides, Grocy can put products below their minimum stock back on the list as long as the purchase is not booked.

Without a receipt, after the user has ticked items off:

```
User: "I'm done shopping"
Agent:
  1. Get current list: get_shopping_list()
  2. Log each ticked product: purchase_product(...) (→ grocy-inventory-management). Free text is not booked.
  3. Remove what is ticked: remove_from_shopping_list(done_only=True)
```

If the user bought everything but ticked nothing, log all products and remove each item with `item_id`.

Or handle item-by-item:

```
User: "I bought the milk and eggs"
Agent:
  1. Log purchases (grocy-inventory-management skill)
  2. remove_from_shopping_list(product_name="Milk")
  3. remove_from_shopping_list(product_name="Eggs")
```

## No Aisle Ordering

Grocy doesn't support supermarket aisle ordering. The shopping list is returned in whatever order items were added.

If the user wants organized shopping:
1. Group by product category (if product groups are set up)
2. Group by storage location (fridge items, pantry items, frozen)
3. Let the user manually reorder based on their store layout

## Common Query Patterns

| User request | Tool sequence |
|--------------|---------------|
| "What do I need to buy?" | `get_shopping_list()` |
| "Add milk" | `add_to_shopping_list(product_name="Milk")` |
| "Add 2 liters of milk" | `add_to_shopping_list(product_name="Milk", amount=2, unit_name="l")` |
| "Add wrapping paper" (no such product) | `add_to_shopping_list(product_name=...)` → not found → `add_to_shopping_list(free_text="Wrapping paper")` |
| "Remove eggs" | `remove_from_shopping_list(product_name="Eggs")` |
| "Clear the list" | `get_shopping_list()` → confirm → `remove_from_shopping_list(item_id=...)` per item |
| "Remove what is ticked" | purchases booked? → `remove_from_shopping_list(done_only=True)` |
| "Add ingredients for [recipe]" | `add_recipe_missing_to_shopping_list(recipe_name="...")` |
| "I bought everything" | With a receipt: grocy-receipt-import. Otherwise log purchases → `remove_from_shopping_list(done_only=True)`, or per `item_id` if nothing is ticked |

## Error Handling

### Product Ambiguity

```json
{
  "error": "Multiple products match 'milk'",
  "matches": [
    {"id": 1, "name": "Whole Milk"},
    {"id": 2, "name": "Skim Milk"},
    {"id": 3, "name": "Oat Milk"}
  ]
}
```

Ask the user to clarify: "Which milk did you mean? Whole Milk, Skim Milk, or Oat Milk?"

### Recipe Not Found

If `add_recipe_missing_to_shopping_list()` returns recipe not found:

```json
{
  "error": "Recipe not found",
  "matches": ["Pasta Carbonara", "Pasta Primavera"],
  "suggestion": "Did you mean one of these?"
}
```

### Insufficient Information

If the user says "add milk" but doesn't specify amount:
- Use default amount of 1 (in the product's purchase unit)
- Confirm: "I've added 1 carton of milk. Want to change the amount?"

### Unit Without Conversion

`add_to_shopping_list(..., unit_name="kg")` for a product stocked in pieces without a kg conversion returns an error with `valid_units`. Use one of them, or set up the conversion with `create_quantity_unit_conversion` (grocy-product-management).

## Integration with Other Skills

- **grocy-recipe-discovery**: Find recipes, then add their ingredients here
- **grocy-inventory-management**: After shopping, log purchases there
- **grocy-receipt-import**: After shopping with a receipt, book it there
- **grocy-product-management**: If the household wants to track something new, create the product there
- **grocy-meal-planning**: Plan meals, then generate shopping list from the plan
