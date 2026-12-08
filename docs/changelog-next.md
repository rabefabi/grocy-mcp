# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.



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
