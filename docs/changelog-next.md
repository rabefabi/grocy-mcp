# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

## Added

- Scanner page: each line shows its package size and the stock per location; swipe, buttons and *All* show what will be booked beforehand (#56).

## Fixed

- Scanner page: consume no longer fails when less than a full package is left; it takes the started package first and never more than is in stock (#56).
