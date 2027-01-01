# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Fixed

- Receipt import and scan list: products with a short Korean, Japanese or Chinese name (`얼음`, `牛乳`) are proposed as `candidates`. Words under 4 letters were ignored, which in these scripts left out most everyday products.
