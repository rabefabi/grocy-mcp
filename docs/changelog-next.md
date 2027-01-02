# Changes for the next release

Collects user-visible changes since the last release. Home Assistant shows
`CHANGELOG.md` from `main` in its update dialog, so pending entries live here
and move into `CHANGELOG.md` as a version section when the release is cut
(ADR-058, `grocy-mcp-build-release` skill). Sections, in this order, only when
they have an entry: `Added`, `Changed`, `Fixed`, `Removed`, `Internal`.

### Added

- **Photos in the document upload**: *Upload PDF* on the scanner page is now *Upload* and also takes photos (JPEG, PNG, WebP), several files at once, for example of a cookbook page or a paper receipt. Your assistant looks at them with `get_document_upload`, so it needs a model that can see images; the server does no text recognition. Photos are kept as a smaller copy without their location data and deleted after 3 days. ([#85](https://github.com/rabefabi/grocy-mcp/issues/85))
