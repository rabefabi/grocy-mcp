# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Added

- `update_scan_list`: the assistant changes scan list lines: assigns a typed name to an existing product ("Breze" → Brezel, merging with that product's line), sets a line's count, or removes a line. Nothing changes if any change is invalid.

### Changed

- `book_scan_list_as_inventory`'s preview lists `warnings` when a barcode's package size in a count unit (piece) contradicts the Open Food Facts quantity already looked up (a 300 g pack counted as 1 piece, 10 eggs as 3); they do not block the booking, and the skills ask about them.
- Skills: inventories use `update_scan_list` instead of `skip` and `amounts` workarounds, preview again instead of re-reading the scan list, and never ask whether lines on the list belong to the counted location.
