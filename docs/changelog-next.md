# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.



### Changed

- **Scanner page**: a camera scan now signals its result instead of a plain beep: one high beep and a green flash for a known product, two rising beeps and amber for a new barcode found in Open Food Facts, a low buzz and red for a barcode found nowhere.
