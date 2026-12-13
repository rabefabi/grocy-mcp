# ADR-062: One Scan List; the Server Books It as an Inventory

**Status:** Accepted
**Date:** 2026-12-08
**Deciders:** Maintainer
**Supersedes:** the inventory session parts of ADR-061 (decision 4)

## Context

The scanner page had two kinds of lists: the global **Scan list** and one
**Scan session** per location for an inventory, reached through the menu or by
moving list lines into it (*Inventory…*, ADR-061). In a real session by voice
the user scanned the fridge onto the scan list and told the assistant that this
was the fridge inventory. `get_scan_session()` returned a closed fridge session
from the day before, which the user could not see; the agent got confused by
it. It then computed the amounts itself (scans × package size, unit
conversions, products not scanned set to 0), got package sizes wrong, and
cleared the list with `get_scan_list(clear=True)` before anything was booked.

## Decision

1. **One global scan list.** Inventory sessions are removed: their storage,
   HTTP routes, the page's inventory screens (*Inventory* in the menu,
   *Continue inventory*, *Inventory…* on list lines), `get_scan_session` and
   `set_stock_amount(scan_session_id=...)`. Stored sessions are dropped when
   the list is loaded; the list itself survives.
2. **An inventory is a booking of the scan list.** The user scans the location
   onto the list and tells the assistant which location it is. There is no
   inventory button on the page.
3. **The server computes the inventory.**
   `book_scan_list_as_inventory(location, not_scanned, amounts, skip, confirm)`
   previews with `confirm=False`: per product the scans with their package size,
   counted (scans × package size, converted to the stock unit), the opened part
   from fractions, current stock in the location and the change; products
   Grocy has there that were not scanned; stock elsewhere; and issues (unknown
   barcodes and names, missing package sizes, an undecided `not_scanned`).
   Corrections go into the same call (`amounts` per product, `skip` for lines
   to leave out), so the agent needs no second tool. `confirm=True` books
   through `set_stock_amount`'s code, books nothing while an issue is left,
   and removes the booked lines from the list.
4. **Clearing asks first.** `get_scan_list(clear=True)` refuses while the list
   still has products and says why; `force=True` drops them after the user
   agreed. Booked lines leave the list on their own, so a booking never needs
   a clear.

## Considered Options

- **Keep sessions, hide stale ones**: fixes the symptom, keeps two lists the
  user has to tell apart by voice.
- **An inventory button on the page**: the user would have to pick the
  location on the phone; saying it to the assistant is enough and also works
  by voice.
- **Let the agent compute the amounts from `get_scan_list`**: the session
  showed it gets package sizes and conversions wrong; the server already has
  that logic.

## Consequences

- Breaking change: `get_scan_session`, `scan_session_id` and the page's session
  routes (`/scan/api/sessions...`, `/scan/api/list/inventory`,
  `/scan/api/locations`) are gone; list lines are changed via
  `/scan/api/list/lines`.
- The page no longer takes amounts in g/ml; an opened package is a fraction
  (¼, ½, ¾). A weighed amount goes to the assistant, which passes it in
  `amounts`. (Amended by ADR-063 for consume and open.)
- What is left on the scan list was not booked, as before (ADR-061).
