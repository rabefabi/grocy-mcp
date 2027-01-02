# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Added

- **Photos in the document upload**: *Upload PDF* on the scanner page is now *Upload* and also takes photos (JPEG, PNG, WebP), several files at once, for example of a cookbook page or a paper receipt. Your assistant looks at them with `get_document_upload`, so it needs a model that can see images; the server does no text recognition. Photos are kept as a smaller copy without their location data and deleted after 3 days. ([#85](https://github.com/rabefabi/grocy-mcp/issues/85))
- **Free text on the shopping list**: your assistant can add one-off items such as wrapping paper without creating a product (`add_to_shopping_list(free_text=...)`). A misspelled product name still gives an error instead of landing on the list. ([#86](https://github.com/rabefabi/grocy-mcp/issues/86))
- **Remove single or ticked items**: `remove_from_shopping_list` takes `item_id` for one item, with or without a product, and `done_only=True` for everything that is ticked; open items stay. ([#86](https://github.com/rabefabi/grocy-mcp/issues/86))
- Skills: `grocy-shopping-list` tells when to use a product and when free text, and to book the shopping before ticked items are removed; `grocy-receipt-import` cleans up free text and ticked items after the booking. ([#86](https://github.com/rabefabi/grocy-mcp/issues/86))

### Fixed

- Adding a product that is still ticked on the shopping list opens it again with the new amount and note. Before, only the amount of the ticked item grew, so it was overlooked in the shop. ([#86](https://github.com/rabefabi/grocy-mcp/issues/86))
