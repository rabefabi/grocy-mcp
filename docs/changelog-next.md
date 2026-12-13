# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Added

- Scanner page: scan Grocy's own product labels (Grocycodes, `grcy:p:<id>`, as DataMatrix or Code 128). A scan counts one purchase unit of the product.
- Scanner page: consuming or opening a product without a known package size (spices in g, say) asks for the amount and shows the stock, with *All* for an emptied jar. Until now it could not be booked from the page.

### Changed

- Scanner page: the camera runs at a higher resolution, so small codes are read more easily.
