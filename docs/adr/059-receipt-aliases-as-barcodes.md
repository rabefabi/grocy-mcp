# ADR-059: Receipt Aliases Stored as Grocy Barcodes

**Status:** Accepted
**Date:** 2026-12-02
**Deciders:** Maintainer

## Context

A **Receipt import** has to resolve each **Receipt line** to a Grocy product.
Store receipts carry no EAN, only a short printed text per article (for example
`BIO FETA 45%` on a REWE eBon). That text is stable per article and store, and a
household buys mostly the same articles, so a resolution learned once can be
reused on every later receipt. The question is where Grocy keeps it.

## Decision

1. **A receipt alias is a product barcode** with the value `<store>:<printed text>`,
   for example `rewe:BIO FETA 45%`. Grocy's barcode field is free text. The
   barcode's `amount` holds the package size in the product's stock unit, so
   `12 Stk` of a milk alias books 12 × 1000 ml. Resolution reads Grocy's
   product barcodes and matches them in the server, ignoring case and extra
   whitespace. The pattern comes from
   [lidl-to-grocy](https://github.com/diogotcorreia/lidl-to-grocy), which stores
   `lidl-<id>` the same way.
2. **The agent reads the receipt, the server checks it.** The MCP client's model
   turns receipt text into lines; the purchase tool books them in one call and
   rejects the batch when the sum of line prices does not match the receipt
   total. The total check comes from webD97's
   [rewe-ebon-parser](https://github.com/webD97/rewe-ebon-parser). The server
   stays store-neutral. A deterministic per-store parser follows only when usage
   or error rates justify it.

## Considered Options

- **Product userfield with a list of texts**: not searchable through Grocy's API,
  and a second mechanism next to barcodes, which the barcode journey needs anyway.
- **Agent memory or a file**: invisible in Grocy, lost with the agent profile.
- **Deterministic store parser in the server first**: more precise, but
  store-specific in a store-neutral project and breaks when the store changes
  its layout.

## Consequences

- One alias points to one product (Grocy enforces unique barcodes); one product
  can have many aliases.
- Generic printed texts (`Versch. Sorten`) must not become aliases.
- Aliases show up in Grocy's barcode list and in barcode scanning, next to EANs.
- An alias's package size counts only through a real conversion to the stock unit.
  The 1:1 conversion Grocy creates for a differing purchase unit is a placeholder
  (ADR-057): a line that would need it asks for the real factor or books 1 per piece
  with a warning.
