# ADR-061: The Scan List Books Consume and Open from the Page

**Status:** Accepted
**Date:** 2026-12-07
**Deciders:** Maintainer

## Context

The scanner page only collected scans; every booking went through the assistant.
Consuming or opening something in the kitchen is the most frequent stock change,
and asking the assistant for each one is slower than scanning it. Most use is on
a phone in the Home Assistant Companion app.

## Decision

1. **The scan list is the start screen**, with the camera running. *Inventory*
   and *Upload PDF* move into a menu.
2. **The page books consume and open directly in Grocy**, per product (swipe or
   button) or for the whole list. The amount is scans × package size; products
   unknown to Grocy or without a known package size are not booked by the page.
   (Amended by #56: the started package goes first and never more than is in
   stock is booked; see `plan_booking`.)
3. **Booked lines leave the list; undo uses Grocy's transaction undo** and puts
   the line back.
4. **Inventory stays with the assistant.** *Inventory…* on the list moves the
   scans into the open **Scan session** of a chosen location; booking it keeps
   the summary-and-confirm flow of `set_stock_amount`.

## Considered Options

- **Keep booking in the assistant only**: one place for every stock change, but
  too slow for everyday consume and open.
- **Inventory per product straight from the page** (set the product's total to
  the scans): skips the summary the location inventory gives, and the scan list
  has no location to count.

## Consequences

- The page's HTTP API now writes to Grocy (`/scan/api/list/book`,
  `/scan/api/list/undo`). It still has no authentication of its own, so it must
  stay behind Ingress or a proxy in a trusted network, as before.
- What is left on the scan list was not booked there; the assistant can rely on
  that.
