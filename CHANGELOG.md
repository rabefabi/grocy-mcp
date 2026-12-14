# Changelog

## 0.14.0 – 2026-12-15

### Added

- `update_product` can set whether opened stock counts towards the minimum stock (`treat_opened_as_out_of_stock`), and `get_products` returns it.

## 0.13.0 – 2026-12-13

### Added

- Scanner page: each line shows its package size and the stock per location; swipe, buttons and *All* show what will be booked beforehand (#56).

### Fixed

- Scanner page: consume no longer fails when less than a full package is left; it takes the started package first and never more than is in stock (#56).

## 0.12.0 – 2026-12-13

### Added

- Scanner page: scan Grocy's own product labels (Grocycodes, `grcy:p:<id>`, as DataMatrix or Code 128). A scan counts one purchase unit of the product.
- Scanner page: consuming or opening a product without a known package size (spices in g, say) asks for the amount and shows the stock, with *All* for an emptied jar. Until now it could not be booked from the page.

### Changed

- Scanner page: the camera runs at a higher resolution, so small codes are read more easily.

## 0.11.0 – 2026-12-08

### Added

- `update_scan_list`: the assistant changes scan list lines: assigns a typed name to an existing product ("Breze" → Brezel, merging with that product's line), sets a line's count, or removes a line. Nothing changes if any change is invalid.

### Changed

- `book_scan_list_as_inventory`'s preview lists `warnings` when a barcode's package size in a count unit (piece) contradicts the Open Food Facts quantity already looked up (a 300 g pack counted as 1 piece, 10 eggs as 3); they do not block the booking, and the skills ask about them.
- Skills: inventories use `update_scan_list` instead of `skip` and `amounts` workarounds, preview again instead of re-reading the scan list, and never ask whether lines on the list belong to the counted location.

## 0.10.0 – 2026-12-08

### Added

- Scanner page: − and + next to a product's quantity change it by one whole package; an opened fraction stays (1½ → 2½).

## 0.9.0 – 2026-12-08

### Added

- `book_scan_list_as_inventory` books the scan list as the inventory of one location. The server computes the amounts (scans × package size in the stock unit, the opened part from fractions) and shows a preview with open issues, products that were not scanned and stock elsewhere. It books only with `confirm=True` and no open issues, takes corrections in the same call (`amounts`, `skip`, `not_scanned="zero"|"keep"`), and removes the booked products from the list.
- `delete_product` deletes a product, e.g. a duplicate. It refuses while the product has stock (saying how much and where) or while recipes, shopping list or meal plan entries or child products use it; `force=True` deletes it anyway.
- `update_product` changes the stock, purchase and consume units (by name or ID) and `purchase_to_stock_factor`. The stock unit changes only while the product has no stock; when Grocy needs a conversion between the old and the new unit, the error says how to add it.

### Changed

- **Breaking:** the scanner page has one scan list only. To take an inventory, scan the location onto the list and tell your assistant which location it is. Opened packages are entered as ¼, ½ or ¾; there is no g/ml entry any more.
- **Breaking:** `get_scan_list(clear=True)` refuses while products are still on the list and says why; `force=True` drops them after the user agreed.
- Skills: `grocy-inventory-count` works with the scan list and `book_scan_list_as_inventory`; `grocy-product-management` searches synonyms and the products of the target location before creating a product, never takes a multi-pack's package size from Open Food Facts without asking, and covers changing units and deleting duplicates.

### Fixed

- Tools reject arguments they do not take and name the valid ones, instead of ignoring them silently (`get_stock(query=...)` returned the whole stock).

### Removed

- **Breaking:** inventory sessions: the `get_scan_session` tool, `set_stock_amount(scan_session_id=...)`, the page's *Inventory* screens and *Inventory…* buttons, and their HTTP routes. Stored inventory sessions are dropped on update; the scan list stays.

## 0.8.0 – 2026-12-08

### Changed

- **Scanner page**: the *Grocy Scanner* sidebar panel is shown to every Home Assistant user, not only to admins. Users who don't need it can hide it in their sidebar settings.

## 0.7.0 – 2026-12-07

### Changed

- **Scanner page**: a camera scan now signals its result instead of a plain beep: one high beep and a green flash for a known product, two rising beeps and amber for a new barcode found in Open Food Facts, a low buzz and red for a barcode found nowhere.

## 0.6.0 – 2026-12-07

### Added

- **Scan list**: tap a product's number to enter an opened package as ¼, ½ or ¾ (or any number of packages); consume and open then book that share, and your assistant sees it in `get_scan_list`.

### Fixed

- **Scanner page**: the camera picture no longer freezes after the phone screen was off (Home Assistant Companion app); it starts again when you return to the page.

## 0.5.0 – 2026-12-07

### Changed

- **Scanner page**: it opens on the scan list with the camera running and is laid out for phones (Home Assistant Companion app). Swipe a product right to open it or left to consume it in Grocy, or tap it for *Consume*, *Open* and *Inventory…*; the bottom bar does the same for all products. Booked products leave the list, *Undo* puts stock and line back. *Inventory…* moves scans into the open inventory of a location. *Inventory* and *Upload PDF* moved into the ☰ menu; barcode and product name share one input field.

## 0.4.0 – 2026-12-04

### Added

- **Document upload**: upload a text PDF (a receipt such as a REWE eBon, a recipe) on the scanner page and tell your assistant. The server keeps only the text, for 3 days; your assistant reads it with `list_document_uploads` and `get_document_upload`, which helps when your chat client does not pass PDF attachments on. `purchase_receipt` takes an optional `document_id` and deletes the upload once the receipt is booked.

### Changed

- **Scanner page layout**: the start screen offers *Scan barcodes* (then *Scan list* or *Inventory*) and *Upload PDF*, each with a *Back* button; the browser back button works too.

## 0.3.0 – 2026-12-04

### Added

- **Scanner page** (*Grocy Scanner*): count a storage location with your phone camera, or collect scanned products to talk about with your assistant. In Home Assistant it is a sidebar panel (turn on *Show in sidebar* in the add-on; it also works in the Companion app), in the standalone setup it is served at `/scan`.
  - Inventory: pick a location, scan every package, enter opened packages as ¼, ½ or ¾, add products without a barcode by name, press *Done*. Your assistant compares the counts with the stock and books them (`get_scan_session`, `set_stock_amount`).
  - Scan list: scanned codes and typed names are collected without booking anything; your assistant reads them with `get_scan_list`.
  - Unknown barcodes show the Open Food Facts name and can get a name hint.
- `set_stock_amount` sets the stock of one storage location to the counted amounts and can mark opened packages as opened.
- Barcodes: `add_product_barcode`, `remove_product_barcode` and `get_products(barcode=...)` manage and find barcodes (package size, note, store, check digit validation); `lookup_product_openfoodfacts` returns brand and package size.
- Receipt import: `check_receipt` and `purchase_receipt` book a store receipt as purchases with price, store and note, and reduce the shopping list. The new skills `grocy-receipt-import` and `grocy-inventory-count` guide your assistant.
- Recipes: `create_recipe` takes ingredients in one call, ingredients can be optional, `update_recipe_ingredient` and `remove_recipe_ingredient` edit single ingredients, and `get_recipes(details=True)` and `get_recipes_fulfillment` show ingredients and what is missing.
- Meal plan: `create_meal_plan_entry` takes `servings`; `get_meal_plan` returns the meal type and names.
- Stock: `get_stock` filters by product and product group and lists stock that expires soon or is expired (`status`).
- Master data: `get_master_data` lists locations, units and product groups; `create_location` and `create_product_group` add new ones; `delete_quantity_unit_conversion` removes a conversion.
- Products: `create_product` and `update_product` support parent products, descriptions, minimum stock and consume locations; `purchase_product` takes a note and a store.

### Changed

- **Breaking:** the standalone Docker setup now runs behind Caddy with TLS and a bearer token, limited to private networks. Set `MCP_BEARER_TOKEN` in `.env` before updating and point clients at `https://<host>:8443/mcp` with the token.
- **Breaking:** the add-on no longer publishes the MCP port (8001) by default, since the endpoint has no authentication. An existing port mapping may be removed and a connected client loses its connection: re-enable the port in the add-on's network settings, or set up the nginx proxy with a token (see the add-on documentation).
- **Breaking:** `get_products` and `get_stock` return `{total, items}` and page with `limit` and `offset`. `get_stock` returns one row per product and location.
- **Breaking:** shopping list amounts are in the item's unit (before, they could read 1 g as 1 kg). `add_to_shopping_list` and `remove_from_shopping_list` convert and honour `amount`.
- **Breaking:** `create_meal_plan_entry` fills the meal type correctly: `meal_type` names a meal plan section configured in Grocy. Entries created earlier with a meal type were broken.
- **Breaking:** `create_recipe` and `add_recipe_ingredients` reject an ingredient unit that has no conversion to the product's stock unit and list the valid units; results carry more details per ingredient.
- **Breaking:** `get_recipes` returns the instructions only with `details=True`.
- Tools that write products, and recipe ingredients, only accept names that match exactly or nearly; otherwise they return the candidates instead of guessing.
- Tool responses are shorter and show names next to IDs; `consume_product` reports amount and remaining stock; Grocy's own error messages come through.
- The product management skill explains how detailed to track products, and when to use several barcodes, parent products or separate products.

### Removed

- `get_quantity_unit_conversions`, `get_recipe_details`, `get_recipe_fulfillment`, `match_ingredient`, `add_recipe_ingredient`, `clear_shopping_list`, `get_locations`, `get_quantity_units`, `get_product_groups` and `get_volatile_stock`. Use `get_products(details=True)`, `get_recipes(details=True)`, `get_recipes_fulfillment`, `create_recipe` or `add_recipe_ingredients`, `remove_from_shopping_list`, `get_master_data` and `get_stock(status=...)` instead.

### Fixed

- Recipe ingredient amounts are converted to and shown in the right unit (before, 250 g of a product stocked in cans could become 250 cans). Ingredients added before the fix are still wrong: correct them with `update_recipe_ingredient`.
- `upload_recipe_image` works again.
- `get_recipes` and `get_recipes_fulfillment` no longer list Grocy's internal meal plan recipes or recipes without ingredients as cookable.
- Unit names that differ only by case no longer resolve to the wrong unit.
- An unreachable Grocy or a server error returns a clear message with a retry hint, without the Grocy URL.
- `create_quantity_unit_conversion` corrects the factor of an existing conversion instead of failing.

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
