# ADR-063: Consume and Open Ask for the Amount When the Package Size Is Unknown

**Status:** Accepted
**Date:** 2026-12-13
**Deciders:** Maintainer
**Amends:** ADR-061 (decision 2), ADR-062 (no amounts in g/ml on the page)

## Context

The page books scans × package size and refused products without one. Spices in
refilled jars are stocked and bought in g and have no fixed package size, so a
scanned jar label could not be consumed, and the line just snapped back.

## Decision

Consuming or opening a single such line asks for the amount in the product's
stock unit, shows the stock and offers all of it. The amount belongs to that
booking only; the line keeps counting packages. *Consume* and *Open* for the
whole list still leave these lines out.

## Considered Options

- **Only show why the line is locked**: explains the refusal, but still needs
  the assistant for an everyday booking.
- **Require a purchase unit such as "jar"**: right for fixed sizes and still
  possible, wrong where each jar holds a different amount.

## Consequences

- `/scan/api/list/book` takes `amounts` per line key, and
  `/scan/api/stock/{product_id}` gives the page a product's stock.
- The inventory is unchanged: an unknown package size stays an issue there.
