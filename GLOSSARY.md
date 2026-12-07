# Grocy MCP Server

An MCP server that exposes Grocy as tools for AI agents, shipped as a Home Assistant add-on and as a standalone container. This glossary fixes the words used for shopping, for stock and for versions and releases.

## Language

### Shopping

**Receipt**:
The record a store issues for one shopping trip, listing its **Receipt lines** and the total. Usually a PDF (REWE calls it eBon).
_Avoid_: Bill, invoice, Rechnung

**Receipt line**:
One entry on a **Receipt**: the printed text, an amount or weight, and a price. Deposit, service fee and discount lines are receipt lines too, but name no product.
_Avoid_: Item, position

**Receipt import**:
Booking the product **Receipt lines** of one **Receipt** as purchases into Grocy stock. It never consumes stock.
_Avoid_: Receipt scan, sync

**Receipt alias**:
The text a store prints for a product on its **Receipts**, remembered with that product so later **Receipt lines** resolve to it without asking.
_Avoid_: Mapping, short name, Bon-Kürzel

**Container unit**:
The package a product is bought in (can, jar, bottle, pack), used as the stock unit of packaged goods, with one product-specific conversion to g or ml when its size is known.
_Avoid_: Gebinde, package unit

### Stock

**Location**:
A place where stock is kept, such as the fridge or the pantry: a Grocy location. Each stock entry is in exactly one location.
_Avoid_: Shelf, Regal, storage

**Inventory**:
Counting what is in one **Location** and setting Grocy's stock there to the counted amounts. Stock of the same product in other locations stays.
_Avoid_: Stocktake, audit, Bestandsabgleich

**Scan session**:
The barcodes scanned at one **Location** during an **Inventory**, each with the number of times it was scanned. It is open until the user finishes it and is deleted once it is booked.
_Avoid_: Scan batch, queue

**Scan list**:
The barcodes and typed product names collected on the scanner page without a **Location**, each with the number of times it was scanned. From the page the user consumes or opens its products in Grocy right away (they then leave it) or moves them into the **Scan session** of a **Location**; the rest is there to talk about with the assistant. There is one; it stays until the user starts a new one or the assistant clears it.
_Avoid_: Merkliste, watch list, basket

### Documents

**Document upload**:
A PDF the user uploaded on the scanner page so the assistant can read it, kept only as its text and only for a few days. It can be a **Receipt**, a recipe or anything else.
_Avoid_: Upload, pending receipt, attachment, offener Bon

### Versioning

**Release**:
A published state of the project with one version number, a Git tag `vX.Y.Z`, a GitHub Release and a section in the changelog. Add-on, standalone container and Python package always carry the same version.
_Avoid_: Build, deployment, drop

**Beta phase**:
The period before 1.0.0, in which versions read `0.X.Y`. It ends when the tool surface is stable and the add-on is no longer `experimental`.
_Avoid_: Pre-release, alpha

**Patch release**:
A release that only changes `Y` in `0.X.Y`. It contains bug fixes only, so users can update without reading the changelog.
_Avoid_: Hotfix, minor update

**Minor release**:
A release that changes `X` in `0.X.Y` and resets `Y` to 0. It adds features or contains a breaking change, so users should read the changelog before updating.
_Avoid_: Major release (the major part stays 0 during the beta phase)

**Breaking change**:
A change that forces an existing MCP client or add-on setup to adapt: a tool or parameter renamed or removed, a changed response shape, a removed or renamed add-on option. Skills are part of this surface.
_Avoid_: Incompatible change

**Unreleased**:
The user-visible changes made since the last release, collected in `docs/changelog-next.md`. A release moves them into `CHANGELOG.md` as the new version.
_Avoid_: Next, pending

**Internal change**:
A change to how the project is developed that users cannot observe, such as the dev environment or build setup. It is listed under `Internal` and never triggers a minor release on its own.
_Avoid_: Chore, misc
