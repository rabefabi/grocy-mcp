# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Fixed

- `get_master_data`, `get_recipes`, `get_shopping_list` and `get_meal_plan` report a Grocy error (wrong API key, Grocy not reachable) as `status: "error"` with Grocy's message, as the other tools do. Before, the message was hidden behind an output validation error.
