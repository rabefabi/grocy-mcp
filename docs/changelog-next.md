# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.


### Added

- **Scan list**: tap a product's number to enter an opened package as ¼, ½ or ¾ (or any number of packages); consume and open then book that share, and your assistant sees it in `get_scan_list`.

### Fixed

- **Scanner page**: the camera picture no longer freezes after the phone screen was off (Home Assistant Companion app); it starts again when you return to the page.
