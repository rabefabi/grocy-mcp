# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Changed

- **Scanner page**: it opens on the scan list with the camera running and is laid out for phones (Home Assistant Companion app). Swipe a product right to open it or left to consume it in Grocy, or tap it for *Consume*, *Open* and *Inventory…*; the bottom bar does the same for all products. Booked products leave the list, *Undo* puts stock and line back. *Inventory…* moves scans into the open inventory of a location. *Inventory* and *Upload PDF* moved into the ☰ menu; barcode and product name share one input field.
