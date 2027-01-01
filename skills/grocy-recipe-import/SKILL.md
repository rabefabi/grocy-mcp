---
name: grocy-recipe-import
description: >
  Import, create, and edit recipes in Grocy. Handles creating recipes from URLs,
  free text, or dictated instructions, adding ingredients to recipes, and
  uploading recipe images. Use this skill whenever the user wants to add a new
  recipe (from a website, text, or memory), add ingredients to an existing
  recipe, or upload a recipe image. Also trigger when the user says "import this
  recipe", "add a recipe", "I want to create a recipe", "add ingredients to
  [recipe]", or pastes a URL with recipe intent. For finding existing recipes,
  use grocy-recipe-discovery instead.
---

# Recipe Import & Creation

Help the user add new recipes to Grocy. Grocy doesn't have a built-in URL import endpoint — you'll need to extract recipe data and create it programmatically.

## Before You Start

Load the **grocy-household-profile** skill for: quantity units (to match ingredient amounts) and dietary settings (to flag conflicts).

## Grocy Specifics

1. **No URL import endpoint**: Must fetch and parse recipe pages manually
2. **One call per recipe**: `create_recipe(..., ingredients=[...])` creates the recipe and its ingredients together
3. **Product-based ingredients**: Ingredients reference Grocy products, not free-text food names
4. **No steps**: Grocy recipes have a single description field, not structured steps

## Available MCP Tools

### Recipe Creation

- `create_recipe(name=..., description=..., servings=..., ingredients=[...])` — create a new recipe with its ingredients in one call. Each ingredient is an object with `amount`, `product_name` or `product_id`, and optionally `unit_name` or `qu_id` (default: the product's stock unit), `ingredient_group`, `note` and `optional` (`true` for garnishes and extras that must not count as missing). Returns `recipe_id`, `status` (`"partial_success"` if an ingredient failed), `succeeded`, `failed` and one entry per ingredient in `results`: your input as `ingredient`, plus `ingredient_id` and `stock_amount`/`stock_unit_name` on success. The recipe is created even when ingredients fail.
- `update_recipe(recipe_id=..., recipe_name=..., name=..., description=..., servings=...)` — update recipe metadata without changing ingredients or recipe ID.
- `add_recipe_ingredients(recipe_id=..., ingredients=[...])` — add ingredients to an existing recipe later, or retry the ones that failed. Takes a list, also for a single ingredient, with the same fields as `create_recipe`.
- `update_recipe_ingredient(ingredient_id=..., product_name=..., amount=..., unit_name=..., note=..., ingredient_group=..., optional=...)` — change one ingredient; fields left out stay. `product_name` (or `product_id`) swaps the product: 200 g butter becomes 200 g margarine. Get the `ingredient_id` from `get_recipes(query=..., details=True)`.
- `remove_recipe_ingredient(ingredient_id=...)` — remove one ingredient from its recipe.
- `upload_recipe_image(recipe_id=..., image_url=..., image_data=...)` — add a picture to a recipe. Accepts URL or base64 data.

### Product Lookups

- `get_products(query=...)` — find existing products for ingredient matching
- `create_product(...)` — create new product if ingredient doesn't exist

### Unit Lookups

- `get_master_data()` — its `quantity_units` list the available units for ingredient amounts

### Document Uploads

- `list_document_uploads()` — the PDFs and photos the user uploaded on the scanner page (`id`, `file_name`, `uploaded_at`, `read_at`: null until read, `first_line`; a photo has `photo: true` instead), newest first.
- `get_document_upload(id=...)` — the text of one upload, pages under `--- page N ---` separators, and marks it read. A photo comes as an image.

## Workflow: Import from a PDF or Photos

Read a recipe PDF or photo the user shares yourself if you can. If it does not reach you (some chat clients do not pass attachments on), or the user says "I uploaded the recipe": call `list_document_uploads()`, take the newest unread upload (with several, ask which one by `file_name` and `first_line`), read it with `get_document_upload(id=...)` and continue as for a recipe text (see "Create from Text/Dictation"). Nothing to read yet: ask the user to upload the PDF or photos on the scanner page (*Upload*). The upload expires after 3 days; there is nothing to delete.

Each photo is its own upload. Photos uploaded within a few minutes usually show one recipe, its first page uploaded first: read them all before you create it. If their content shows several recipes, create each one.

When every ingredient is clear, create the recipe right away and then sum it up; it can still be changed in Grocy. If you have to ask something first, open the photos again before you create the recipe: you may no longer see them, and amounts must come from the page, not from memory.

## Workflow: Import from URL

**Web Import**

1. **Fetch the recipe page** (via browser tools or web fetch)
2. **Extract recipe data**:
   - Title → `name`
   - Instructions → `description`
   - Servings → `servings`
   - Image → `image_url`
   - Ingredients → list of (amount, unit, item)
3. **Create recipe and ingredients in one call**: `create_recipe(name=..., description=..., servings=..., ingredients=[...])`
4. **Handle failed ingredients**: for each entry in `results` with `status: "error"`, show the user the `matches`, then retry with `add_recipe_ingredients(recipe_id=..., ingredients=[...])` using the chosen `product_id`, or create the product first
5. **Upload image**: `upload_recipe_image(recipe_id=..., image_url=...)`

### Example: Import from URL

```
User: "Import this recipe: https://example.com/pasta-carbonara"

Agent: "I'll fetch that recipe..."
[fetches page, extracts data]

Agent: "Found: Pasta Carbonara (4 servings)

Ingredients:
- 400g spaghetti
- 200g guanciale
- 4 egg yolks
- 100g pecorino romano
- Black pepper

Instructions: [extracted text]

Should I create this recipe?"

User: "Yes"

Agent:
1. create_recipe(
     name="Pasta Carbonara",
     description="[instructions]",
     servings=4,
     ingredients=[
       {"amount": 400, "product_name": "Spaghetti", "unit_name": "g"},
       {"amount": 200, "product_name": "Guanciale", "unit_name": "g"},
       {"amount": 4, "product_name": "Egg Yolks", "unit_name": "Piece"},
       {"amount": 100, "product_name": "Pecorino Romano", "unit_name": "g"},
       {"amount": 1, "product_name": "Black Pepper", "unit_name": "g", "optional": true, "note": "to taste"},
     ],
   )
   → returns recipe_id=42 and one result per ingredient

3. upload_recipe_image(recipe_id=42, image_url="https://example.com/image.jpg")

Agent: "Done! Pasta Carbonara is now in your recipe collection."
```

## Workflow: Create from Text/Dictation

**Dictation Import**

When the user provides a recipe verbally or as free text:

1. **Parse the input** to extract:
   - Recipe name
   - Servings (ask if not provided)
   - Ingredients with amounts
   - Instructions

2. **Normalize ingredients** to Grocy products

3. **Create recipe and ingredients in one call**: `create_recipe(name=..., description=..., servings=..., ingredients=[...])`

### Example: Dictated Recipe

```
User: "Add a recipe: Quick Pasta. It's 2 servings. You need 200g pasta, a can of tomatoes, garlic, and basil. Cook the pasta, make the sauce, combine."

Agent: "I'll create Quick Pasta (2 servings).

Ingredients I parsed:
- 200g pasta → matches 'Pasta'
- 1 can tomatoes → matches 'Canned Tomatoes' (need to confirm amount)
- garlic → matches 'Garlic' (how much?)
- basil → matches 'Basil' (how much?)

A few questions:
1. How many cans of tomatoes? (I'll assume 1)
2. How much garlic? (cloves?)
3. How much basil? (leaves, bunch?)
"

User: "1 can, 2 cloves garlic, a handful of basil"

Agent:
create_recipe(
     name="Quick Pasta",
     description="Cook the pasta, make the sauce, combine.",
     servings=2,
     ingredients=[
       {"amount": 200, "product_name": "Pasta", "unit_name": "g"},
       {"amount": 1, "product_name": "Canned Tomatoes", "unit_name": "can"},
       {"amount": 2, "product_name": "Garlic", "unit_name": "clove"},
       {"amount": 1, "product_name": "Basil", "unit_name": "handful", "note": "fresh"},
     ],
   )

Agent: "Quick Pasta is ready! Want to add an image?"
```

## Ingredient Matching

### Step 1: Parse Ingredient String

Common patterns:
- "200g pasta" → amount=200, unit="g", item="pasta"
- "2 eggs" → amount=2, unit="Piece", item="eggs"
- "1 can tomatoes" → amount=1, unit="can", item="tomatoes"
- "salt to taste" → amount=1, unit="g", item="salt", optional=true, note="to taste" (keep the amount small: cooking the recipe books it out of stock)

### Step 2: Match to Product

```
Agent: get_products(query="pasta")
```

If found: use its exact name or product ID in the ingredient
If not found: Offer to create it (→ grocy-product-management)

`create_recipe` only accepts a product name that matches an existing product exactly or nearly. A partial match, such as "chicken" for "Chicken stock", is not added: its result has `status: "error"` and lists the candidate `matches`. Ask the user which one they meant instead of picking one yourself.

### Step 3: Match Unit

```
Agent: get_master_data()  # read quantity_units
```

Find the matching unit. Common mappings:
- "g", "grams" → gram unit
- "ml", "milliliters" → milliliter unit
- "piece", "pieces", "pcs" → piece unit
- "can", "cans" → may need to create or use generic

Grocy stores ingredient amounts in the product's stock unit; the tools convert the amount you pass. A unit with no conversion to the stock unit fails with `valid_units`: use one of them, or create the conversion first with `create_quantity_unit_conversion` (→ grocy-product-management). Check `stock_amount` and `stock_unit_name` in the result: "250 g" of beans stocked in cans of 240 g reads `stock_amount: 1.04`, `stock_unit_name: "can"`.

Don't create a unit or conversion just for one recipe: "2 slices of cheese" from a pack of about ten is `amount: 0.2` of the pack, "1 tbsp tomato paste" is 15 g when the tube converts to g. Units and product cuts follow "How Detailed to Track" in grocy-product-management.

### Handling Unknown Products

When an ingredient doesn't match an existing product, search again with the singular or plural, synonyms and the household's language before offering to create one. If the recipe asks for a specific variety of a product the household has ("red onion" next to "Onion"), propose a child of that product (grocy-product-management):

```
Agent: "I don't have 'Guanciale' in your product list. Options:
1. Create 'Guanciale' as a new product
2. Use a similar product: 'Pancetta' or 'Bacon'
3. Skip this ingredient (add manually later)

Which would you prefer?"
```

## Ingredient Groups

Use `ingredient_group` to organize ingredients:

```
create_recipe(..., ingredients=[
  {..., "ingredient_group": "For the sauce"},
  {..., "ingredient_group": "For the pasta"},
  {..., "ingredient_group": "To serve"},
])
```

## Image Upload

Two options for images:

### From URL
```
upload_recipe_image(recipe_id=42, image_url="https://example.com/image.jpg")
```

### From Base64
```
upload_recipe_image(recipe_id=42, image_data="base64-encoded-image-data...")
```

The tool compresses the image to JPEG automatically.

## Common Query Patterns

| User request | Tool sequence |
|--------------|---------------|
| "Import [URL]" | Fetch → parse → `create_recipe(..., ingredients=[...])` |
| "Add a recipe called X" | `create_recipe(..., ingredients=[...])` |
| "Add [ingredient] to [recipe]" | Find recipe → `add_recipe_ingredients(recipe_id=..., ingredients=[{...}])` |
| "Fix recipe metadata after import" | Find recipe → `update_recipe()` |
| "Upload image for [recipe]" | Find recipe → `upload_recipe_image()` |

## Error Handling

### Recipe Already Exists

Before creating, check if a recipe with the same name exists:
```
Agent: get_recipes(query="Pasta Carbonara")
```

If found: "A recipe called 'Pasta Carbonara' already exists. Create anyway with a different name, or update the existing one?"

### Product Not Found

```json
{
  "status": "error",
  "error": "Product not found",
  "matches": ["Spaghetti", "Linguine", "Penne"],
  "suggestion": "Did you mean one of these?"
}
```

### Unit Not Found

```json
{
  "status": "error",
  "error": "Unit not found",
  "matches": ["g", "gram", "grams"],
  "suggestion": "Did you mean 'g'?"
}
```

### Image Upload Failed

If image URL is inaccessible or data is invalid:
"I couldn't upload the image. You can add one later through Grocy's web interface, or try a different image URL."

## Recipe Description as Instructions

Since Grocy uses a single `description` field (not structured steps):

1. **Combine steps** into a single text block
2. **Number steps** for readability:
   ```
   1. Cook pasta according to package directions.
   2. Meanwhile, fry guanciale until crispy.
   3. Beat egg yolks with pecorino.
   4. Combine hot pasta with guanciale, remove from heat.
   5. Add egg mixture, toss quickly to coat.
   6. Season with black pepper and serve.
   ```
3. **Use blank lines** between major sections

## Integration with Other Skills

- **grocy-product-management**: Create products for unknown ingredients
- **grocy-recipe-discovery**: Check if recipe already exists before importing
- **grocy-household-profile**: Get units and dietary preferences
- **grocy-inventory-management**: Check if ingredients are in stock after import
