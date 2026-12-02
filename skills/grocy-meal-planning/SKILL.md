---
name: grocy-meal-planning
description: >
  Plan meals in Grocy. Handles creating meal plan entries for specific dates,
  viewing weekly meal plans, and removing planned meals. Use this skill whenever
  the user wants to plan meals for a day or week, asks "what's for dinner this
  week", wants to add a recipe to a specific day, or needs to modify an existing
  meal plan, or says a planned recipe was cooked. Also trigger when the user
  says "plan dinner for Monday", "show me this week's plan", "remove Tuesday's
  lunch", "we cooked the curry", or discusses meal prep. For
  finding recipes to add to the plan, use grocy-recipe-discovery. For shopping
  list generation from the plan, use grocy-shopping-list.
---

# Meal Planning

Help the user plan what to cook and when. Grocy's meal planning is manual — each recipe must be selected individually.

## Before You Start

Load the **grocy-household-profile** skill for: dietary settings and any custom meal planning rules.

## Grocy Specifics

1. **No auto-plan**: Grocy doesn't have automatic meal planning. The user must select each recipe manually.
2. **Servings per entry**: each entry has its own servings (`servings` when creating, `recipe_servings` when reading); without `servings` the recipe's base servings are used.
3. **Meal types are sections**: breakfast, lunch, dinner etc. are meal plan sections the user configures in Grocy. `meal_type` takes a section name; an entry without one has no section. The entry's `type` is something else: whether it plans a recipe, a product or a note.

## Available MCP Tools

### Meal Plan Queries

- `get_meal_plan(from_date=..., to_date=...)` — get meal plan entries for a date range. Each entry carries `day`, `type` (`recipe`, `product` or `note`), `recipe_id` with `recipe_name`, `recipe_servings`, `product_id` with `product_name`, and `section_id` with `section_name` (the meal type), so one call tells you what is planned.

### Meal Plan Operations

- `create_meal_plan_entry(recipe_id=..., recipe_name=..., date=..., meal_type=..., servings=...)` — add a recipe to the meal plan. Date format: "YYYY-MM-DD". `meal_type` is optional and must name a section configured in Grocy; an unknown name returns an error with `available_sections`. `servings` defaults to the recipe's base servings.
- `delete_meal_plan_entry(meal_plan_id=...)` — remove a meal plan entry. **Get the ID from the `get_meal_plan()` response.**

### After Cooking

- `consume_recipe(recipe_name=..., recipe_id=..., servings=...)` — book a cooked recipe out of stock: Grocy deducts every ingredient, scaled to `servings`. Use it when the user says they cooked a recipe; don't call `consume_product` per ingredient.

## Workflow: View Meal Plan

```
User: "What's for dinner this week?"
Agent: get_meal_plan(from_date="2024-04-15", to_date="2024-04-21")
```

### Response Format

```
📅 Meal Plan: April 15-21

Monday (Apr 15):
  🍳 Breakfast: -
  🥗 Lunch: Caesar Salad
  🍝 Dinner: Pasta Carbonara

Tuesday (Apr 16):
  🍳 Breakfast: -
  🥗 Lunch: Leftover pasta
  🍝 Dinner: Chicken Stir Fry

Wednesday (Apr 17):
  [empty - no meals planned]
  
...
```

For empty days, offer suggestions: "Wednesday has no meals planned. Want me to suggest something based on your current stock?"

## Workflow: Plan a Meal

### Single Meal

```
User: "Plan Pasta Carbonara for Monday dinner"
Agent: create_meal_plan_entry(recipe_name="Pasta Carbonara", date="2024-04-15", meal_type="Dinner")
```

### Multiple Meals

```
User: "Plan dinner for the whole week"
Agent: 
  1. Get suggestions from grocy-recipe-discovery (check fulfillment)
  2. Present options for each day
  3. Create entries as user confirms
```

### Without Specifying Meal Type

```
User: "Add Pasta Carbonara to Monday"
Agent: "Which meal? Breakfast, lunch, or dinner?"   (offer the section names Grocy has)
User: "Dinner"
Agent: create_meal_plan_entry(recipe_name="Pasta Carbonara", date="2024-04-15", meal_type="Dinner")
```

## Workflow: Recipe Was Cooked

```
User: "We had the curry tonight, all 4 servings"
Agent: consume_recipe(recipe_name="Chicken Curry", servings=4)
```

Ask for the servings if the user doesn't say; the meal plan entry's servings are a good default. Grocy books out only what is in stock and does not report missing ingredients, so if the recipe might not have been fully in stock, check `get_recipes_fulfillment(recipe_name=...)` first and tell the user what was missing.

## Workflow: Modify Plan

### Remove a Meal

```
User: "Remove Tuesday's dinner"
Agent:
  1. get_meal_plan(from_date="2024-04-16", to_date="2024-04-16")
  2. Find the entry with section_name "Dinner", take its id
  3. "I found 'Chicken Stir Fry' planned for Tuesday dinner. Remove it?"
  4. User confirms
  5. delete_meal_plan_entry(meal_plan_id=123)
```

### Swap Meals

```
User: "Move Monday's dinner to Wednesday"
Agent:
  1. Get Monday's dinner entry
  2. Delete it: delete_meal_plan_entry(meal_plan_id=...)
  3. Create new entry: create_meal_plan_entry(..., date="Wednesday")
```

### Reschedule

Grocy doesn't have an "update" endpoint for meal plans. To reschedule:
1. Delete the old entry
2. Create a new entry with the new date

## Servings

Pass the servings the user wants: "2 portions of the curry on Friday" → `create_meal_plan_entry(recipe_name="Chicken Curry", date="...", servings=2)`. Grocy scales the ingredients of that entry (and the shopping list built from the plan) to these servings. Without `servings` the recipe's base servings are used.

## Suggested Workflow: Weekly Planning

A typical weekly planning session:

1. **Start**: "Let's plan meals for next week (April 15-21)"
2. **Check calendar**: Ask about any special days (guests, events)
3. **Check inventory**: Use grocy-recipe-discovery to find recipes with ingredients in stock
4. **Day by day**:
   - "For Monday dinner, I suggest Pasta Carbonara (all ingredients in stock). Or would you prefer something else?"
   - User confirms or picks alternative
   - `create_meal_plan_entry(...)`
5. **Review**: Show the complete week's plan
6. **Shopping list**: "Want me to add missing ingredients to your shopping list?"

## Common Query Patterns

| User request | Tool sequence |
|--------------|---------------|
| "What's for dinner?" | `get_meal_plan(from_date=today, to_date=today)` |
| "Show this week's plan" | `get_meal_plan(from_date=..., to_date=...)` |
| "Plan dinner for Monday" | `create_meal_plan_entry(date="2024-04-15", meal_type="Dinner", ...)` |
| "Remove Tuesday lunch" | Find entry → `delete_meal_plan_entry(meal_plan_id=...)` |
| "Plan meals for the week" | Interactive workflow: suggest → confirm → create |
| "We cooked [recipe]" | `consume_recipe(recipe_name="...", servings=...)` |

## Date Handling

- Accept natural language: "Monday", "tomorrow", "next week"
- Convert to YYYY-MM-DD format for API calls
- Always confirm dates with user: "Planning for Monday, April 15th. Correct?"

### Week Boundaries

When user says "this week" or "next week":
- Assume Monday-Sunday week (or localized)
- Confirm the date range before proceeding

## Error Handling

### Recipe Not Found

```json
{
  "error": "Recipe not found",
  "matches": ["Pasta Carbonara", "Pasta Primavera"],
  "suggestion": "Did you mean one of these?"
}
```

Present options and let user choose.

### Invalid Date

If the date can't be parsed, ask for clarification:
"I couldn't understand the date. Could you specify it as 'April 15' or 'next Monday'?"

### Entry Not Found for Deletion

If `delete_meal_plan_entry()` fails:
"I couldn't find that meal plan entry. Let me check what's planned..." → `get_meal_plan()`

## Integration with Other Skills

- **grocy-recipe-discovery**: Find recipes to add to the plan
- **grocy-shopping-list**: Generate shopping list from planned recipes
- **grocy-inventory-management**: Check what's in stock for planning decisions
- **grocy-household-profile**: Consider dietary preferences when suggesting

## Example: Full Week Planning

```
User: "Help me plan dinner for next week"

Agent: "Let's plan dinners for April 15-21. I'll check what you have in stock..."

[calls get_recipes_fulfillment(include_unfulfillable=True)]

Agent: "Here are some recipes you can make with current ingredients:
1. Pasta Carbonara (4 servings) ✅
2. Vegetable Stir Fry (2 servings) ✅
3. Cheese Omelette (1 serving) ✅

And some that need 1-2 items:
4. Chicken Curry (need: coconut milk)
5. Fish Tacos (need: tortillas, lime)

For Monday, how about Pasta Carbonara?"

User: "Sure"

Agent: [creates entry] "Done! Pasta Carbonara for Monday dinner.

For Tuesday?"

[continues through the week...]

Agent: "Here's your week:
- Mon: Pasta Carbonara
- Tue: Vegetable Stir Fry
- Wed: Chicken Curry
- Thu: Fish Tacos
- Fri: Cheese Omelette (quick Friday!)
- Sat: [user's choice]
- Sun: [user's choice]

Should I add the missing ingredients (coconut milk, tortillas, lime) to your shopping list?"
```
