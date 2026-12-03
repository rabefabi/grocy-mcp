# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Until 1.0.0 versions
read `0.X.Y`: a change in `Y` contains bug fixes only and is safe to install;
a change in `X` adds features or contains breaking changes, so read it first.

## Unreleased

### Added

- Home Assistant add-on: the scanner page is a sidebar panel (*Grocy Scanner*, through Ingress, also in the Companion app; turn on *Show in sidebar*). Scan sessions and the scan list are kept in the add-on's `/data` and survive restarts and updates. In a frame the page links to *Open in new tab*, also in the message when the camera is unavailable. `/scan/` serves the page instead of redirecting to `/scan`, which lost a proxy's path prefix.
- `grocy-product-management` skill: "Scan list" playbook ("look at my scans"): read the list with `get_scan_list`, book nothing unasked, ask before clearing it. `grocy-inventory-count` points to it.
- Scan list on the scanner page: *Open scan list* collects scanned barcodes and typed product names without a location, to talk about them with the assistant; nothing is counted or booked. Scanning a code again counts it up, ✕ removes a line, *New list* empties it. `get_scan_list` returns it resolved to products (times scanned, barcodes, total stock and stock per location), unknown barcodes with the Open Food Facts hint the page already looked up, and typed names without product with candidates; it stays until the page starts a new list or `get_scan_list(clear=True)` empties it.
- `add_product_barcode` takes `store_name`: sets the store of a new or existing barcode, `""` clears it. Barcodes in `get_products` and `add_product_barcode` results carry `store_id` and `store_name`.
- `create_location` and `create_product_group` add a storage location or product group; a name that exists already (trimmed, ignoring case) returns the existing entry as `status: "exists"`.
- `delete_quantity_unit_conversion` deletes a unit conversion and its inverse, units and product by name or ID; when none matches, the error lists the existing conversions.
- New skill `grocy-inventory-count`: counting a location by dictation or with the scanner page, including misread barcodes, rescans, package sizes, moved stock and opened packages. `grocy-inventory-management` points to it.
- `add_product_barcode` on a barcode the product already has sets its package size (`amount`, `unit_name`) or `note` and returns `status: "updated"`. Before, it changed nothing.
- Scanner page at `/scan` for inventories: pick a location, scan packages with the phone camera (or type codes), add products without a barcode by name (also names Grocy does not know yet, reported as `unknown_names`), enter opened packages as fractions (the opened one ¼, ½ or ¾ full) or as an amount in the stock unit, set a line to 0 to leave it out, press Done; Change next to the location moves a session started at the wrong one, scans included, and the page shows a short how-to, the version and a link to the docs. The camera accepts a code only when two reads in a row agree. Each recognised code flashes the screen and shows the product name; unknown codes show the Open Food Facts name and can get a name hint. `get_scan_session` compares the counts to the stock in that location (packages, counted, current and change per product, stock of the product in other locations, unknown barcodes with the user's name hint, products not scanned); `set_stock_amount(scan_session_id=...)` books them and deletes the session. Sessions are kept in `DATA_DIR`; a new session replaces the old one of its location.
- `set_stock_amount` takes `opened` per item and marks that much of the stock in the location as opened (opening only what is missing, so best-before dates are not shortened twice). It leaves the marks alone, with a note, when opening would move the product to its consume location, when opening is disabled for the product, or when marking fails; the amount is booked either way. `get_scan_session` reports `opened` per product: the fraction of the opened package, or an entered amount that is no whole number of packages.
- `set_stock_amount` sets the stock of products in one location to the counted amounts (an inventory). Only that location changes; amounts can be given in another unit and are converted to the stock unit. Nothing is booked unless every item resolves.
- `get_meal_plan` returns the recipe name and product name next to their IDs.
- `get_products` returns the location, product group, parent product and unit names next to their IDs.
- `get_stock` filters by product and by product group, by name or ID, alone or combined with the location filter.
- `create_recipe` takes `ingredients` and creates the recipe with its ingredients in one call, reporting the result of each ingredient.
- `get_products(details=True)` returns each product's unit conversions, with unit names next to their IDs.
- `get_recipes_fulfillment` takes a recipe by name or ID and then returns that recipe, also when it cannot be cooked. Every entry carries `recipe_name` next to `recipe_id`.
- `get_recipes(details=True)` returns each recipe with its ingredients, with product and unit names next to their IDs.
- `get_master_data` lists locations, quantity units and product groups in one call.
- `get_stock(status="expiring")` and `get_stock(status="expired")` list the stock due soon (within Grocy's due-soon days), or past its best-before or expiration date, in the same rows as every other `get_stock` call. Only the stock entries with that status count, so a fresh pack of the same product in another location is not listed.
- `create_meal_plan_entry` takes `servings` per entry (default: the recipe's base servings). Before, every entry was planned for 1 serving.
- `get_meal_plan` returns `section_id` and `section_name`, the meal type of each entry.
- `get_recipes_fulfillment` returns `ingredient_count` per recipe, counting the ingredients of nested recipes too.
- `get_products(barcode=...)` finds the product carrying a barcode (trimmed, whitespace collapsed, ignoring case) and returns its `barcodes`; `get_products(details=True)` returns the barcodes of each product too.
- `add_product_barcode` attaches a barcode to a product, with package size, unit and note, and stores it with whitespace collapsed. It names the product that already carries the barcode, and rejects all-digit barcodes with a wrong GTIN check digit. `remove_product_barcode` removes one.
- `lookup_product_openfoodfacts` returns `brands` and the package size (`quantity`, `product_quantity`, `product_quantity_unit`), and reports a barcode with a wrong GTIN check digit as `invalid_barcode`.
- `purchase_product` takes a `note` for the stock entry and a `store_name`; a store (Grocy shopping location) that does not exist yet is created and reported as `store_created`.
- `create_quantity_unit_conversion` takes units and the product by name (`from_unit_name`, `to_unit_name`, `product_name`) as well as by ID.
- `create_product` takes a parent product (name or ID), `description` and `min_stock_amount`. `update_product` takes `min_stock_amount`, `move_on_open`, a default consume location (name or ID), `default_best_before_days_after_open` and the parent product by name (`parent_product_name`).
- `update_recipe_ingredient` changes one ingredient (amount, unit, note, group, optional) and `remove_recipe_ingredient` removes one; both take the ingredient `id` from `get_recipes(details=True)`.
- Recipe ingredients can be optional (`optional: true` in `create_recipe`, `add_recipe_ingredients` and `update_recipe_ingredient`): Grocy does not check them against stock. `get_recipes(details=True)` returns `optional` per ingredient.
- `get_recipes_fulfillment` returns `missing` per recipe: each ingredient not in stock in the needed amount, with product, missing amount and the product's stock unit.
- Receipt import: `check_receipt` resolves the lines of a store receipt to products and checks their sum against the total; `purchase_receipt` books them as purchases with price, store and note, remembers the printed text of newly assigned lines as a receipt alias (a product barcode `<store>:<text>`) and reduces the shopping list, parent products included (it is marked destructive, since it deletes or overwrites shopping list items). A receipt whose lines don't resolve or don't add up, or without a store, is not booked at all. New skill `grocy-receipt-import` covers reading REWE eBons.
- `create_product` takes `purchase_to_stock_factor` (stock units in one purchase unit) and sets the conversion Grocy creates when the purchase unit differs from the stock unit. Without it, Grocy counts 1 purchase unit as 1 stock unit; the result now says so in `warnings`, also for a differing consume unit.

### Changed

- `consume_product` returns product name, amount consumed in the stock unit, `spoiled`, the remaining stock and the transaction ID instead of raw journal rows.
- `get_master_data` returns only the documented fields (locations: `id`, `name`, `description`, `is_freezer`; quantity units: `id`, `name`, `name_plural`, `description`; product groups: `id`, `name`, `description`).
- Open Food Facts lookups are cached per barcode (shared by `lookup_product_openfoodfacts` and the scanner page; failures for 5 minutes), are not retried on HTTP 429, and send a User-Agent naming grocy-mcp.
- The product management skill says how detailed to track: packaged goods in their container unit with one conversion to g or ml, loose produce in pieces with a kg conversion, no extra units such as slices, and no guessed package sizes. It decides between one product with several barcodes, a parent with children (only when a recipe asks for a specific variety) and separate products, and shows how to merge a duplicate. The receipt import, recipe import and household profile skills follow it.
- **Breaking:** the standalone Docker setup puts Caddy in front of the MCP server, with TLS, a bearer token and a restriction to private networks. Set `MCP_BEARER_TOKEN` in `.env` before updating, and point clients at `https://<host>:8443/mcp` with the token; port 8001 is no longer published.
- **Breaking:** the add-on no longer publishes the MCP port (8001) on the Home Assistant host by default, because the endpoint has no authentication. The update may remove an existing port mapping, so a connected client loses its connection: re-enable the port in the add-on's network settings, or set up the nginx proxy with a token (see the add-on documentation).
- **Breaking:** `get_recipes` returns a recipe's `description` (the instructions) only with `details=True`, which keeps the list short. It no longer returns `type`, since it lists only user recipes.
- Tools that take a name and an ID for the same product, location, unit or recipe return an error with the candidate matches when both are passed and the name does not resolve uniquely to that ID. Before, the ID won silently.
- `get_stock` returns one flat row per product and location, with product, location and unit names. Stock entries in the same location are summed and report the earliest best-before date, which makes the response much smaller. Purchase dates, notes, the best-before date of each single entry, the minimum stock amount and amounts summed over sub-products are no longer returned.
- `create_recipe` and `add_recipe_ingredients` only accept an ingredient's product name when it matches a product exactly or nearly. A partial match such as "chicken" for "Chicken stock" returns the candidate matches instead of adding the ingredient.
- `get_stock` returns `{total, items}` instead of a bare list, sorted by product name, and pages with `limit` and `offset`. `total` counts the matching rows before paging.
- `create_product` and `update_product` no longer warn about a default best-before period over 365 days.
- When Grocy rejects a request, tools return Grocy's own error message (for example "QU conversion already exists") instead of only the HTTP status.
- **Breaking:** each result of `add_recipe_ingredients` and `create_recipe` keeps the input in `ingredient` and adds `ingredient_id`, `product_id`, `product_name`, `stock_amount` and `stock_unit_name`. Before, Grocy's create response replaced the input in `ingredient`.
- **Breaking:** `create_recipe` and `add_recipe_ingredients` reject an ingredient unit without a conversion to the product's stock unit, listing `valid_units`. Grocy's automatic 1:1 conversion for a differing purchase or consume unit, and any chain of conversions through it, counts as no conversion; the error says so. Before, any purchase or consume unit of the product was accepted.
- **Breaking:** `get_products` returns `{total, items}` instead of a bare list, sorted by product name, and pages with `limit` and `offset`. `total` counts the matching products before paging.
- `create_quantity_unit_conversion` replaces the factor of an existing conversion between the same units (result `status: "updated"` with `previous_factor`) instead of failing with "QU conversion already exists", so wrong factors such as Grocy's automatic 1:1 can be corrected. It is now marked destructive.
- **Breaking:** `create_meal_plan_entry` wrote the meal type into the entry's type, which Grocy uses for recipe/product/note, so the entries were broken. `meal_type` now names a meal plan section configured in Grocy, with no section as the default instead of "dinner"; an unknown name returns an error listing the available sections.
- **Breaking:** shopping list amounts are in the item's unit. `get_shopping_list` returned Grocy's stored amount, which is in the product's stock unit, next to the purchase unit's name (1 g of minced beef read as 1 kg); it now converts the amount to `unit_name` and adds `stock_amount` and `stock_unit_name` when the units differ. `add_to_shopping_list` and `remove_from_shopping_list` take `amount` in the product's purchase unit, or in `unit_name`, and convert it to the stock unit; a unit without a conversion returns an error with `valid_units`. `add_to_shopping_list` returns `product_name`, `stock_amount` and `stock_unit_name` instead of Grocy's empty `result`.
- Tools that write a product (`purchase_product`, `consume_product`, `open_product`, `transfer_product`, `add_to_shopping_list`, `remove_from_shopping_list`, `add_product_barcode`, `create_quantity_unit_conversion`, and the parent product of `create_product` and `update_product`) only accept a product name that matches exactly or nearly. A partial match such as "oat" for "Oat milk" returns the candidate matches instead of writing.

### Removed

- `get_quantity_unit_conversions`: use `get_products(query=..., details=True)`.
- `get_recipe_fulfillment`: use `get_recipes_fulfillment(recipe_name=...)` or `get_recipes_fulfillment(recipe_id=...)`.
- `match_ingredient` and `add_recipe_ingredient`: pass ingredients to `create_recipe`, or a list (also of one) to `add_recipe_ingredients`.
- `get_recipe_details`: use `get_recipes(query=..., details=True)`.
- `clear_shopping_list`: to empty the list, read it with `get_shopping_list` and remove each product with `remove_from_shopping_list`.
- `get_locations`, `get_quantity_units` and `get_product_groups`: use `get_master_data`.
- `get_volatile_stock`: use `get_stock(status="expiring")` or `get_stock(status="expired")`. Products below their minimum stock amount are no longer listed.

### Fixed

- `get_recipes(details=True)` shows an ingredient whose unit has no conversion to the stock unit in its stored unit with a `warning`, and counts them in `unit_warnings` per recipe. Before, it silently showed the stock unit.
- `update_product` returns the updated product (shaped like `get_products`, names next to IDs) instead of `"product": null`.
- Grocy server errors (5xx) and an unreachable Grocy return `status: "error"` with a suggestion to retry, also when they occur while resolving names. Error messages no longer contain the Grocy URL.
- `add_recipe_ingredients` treats an empty `qu_id` string as no unit ID. Before, it failed together with `unit_name` and was passed on to Grocy as the unit ID without it.
- `upload_recipe_image` failed on every upload: the file name in the upload URL is now base64-encoded, as Grocy requires.
- `get_recipes` and `get_recipes_fulfillment` no longer list Grocy's internal meal plan recipes (negative IDs), and recipe names resolve to user recipes only.
- `get_recipes_fulfillment` no longer lists recipes without ingredients as cookable.
- `add_to_shopping_list` and `remove_from_shopping_list` ignored `amount` and always added or removed 1. `remove_from_shopping_list` without an amount now removes the product from every shopping list, as documented.
- `create_recipe` and `add_recipe_ingredients` stored an amount given in another unit than the product's stock unit unconverted (250 g of a product stocked in cans of 240 g became 250 cans). They now convert it to the stock unit, as Grocy expects. Ingredients added this way before are still wrong: correct them with `update_recipe_ingredient`.
- Unit names in `create_product` and `create_quantity_unit_conversion` resolved to the unit with the lowest ID when several units differ only by case ("Pack" and "pack"). The exact spelling now wins; without one, the tool returns the candidates instead of guessing.
- `get_recipes(details=True)` returned ingredient amounts in the product's stock unit next to the ingredient's unit name (1.04 g instead of 250 g). The amount is now in the ingredient's unit, with `stock_amount` and `stock_unit_name` when the units differ.

### Internal

- Type checking with pyright: `just typecheck`.

## 0.2.0 – 2026-11-14

### Added

- Every tool now declares whether it is read-only and whether it is destructive, so MCP clients can ask for confirmation only where it matters.
- `get_shopping_list` returns the product name and unit name next to their IDs.
- The server version is reported in the `/health` response and in the MCP server info.

### Internal

- Local development runs against a separate Grocy test instance; staging runs against production Grocy (see CLAUDE.md).
- Release and changelog procedure documented in ADR-058 and the `grocy-mcp-build-release` skill.

## 0.1.0 – Initial release

First public release of the Grocy MCP server and Home Assistant add-on. See the README for features.
