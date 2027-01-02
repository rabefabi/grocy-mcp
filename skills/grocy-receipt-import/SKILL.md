---
name: grocy-receipt-import
description: >
  Book a store receipt into Grocy: every bought article becomes a purchase in
  stock with its price and store, and the shopping list shrinks accordingly.
  Use this skill whenever the user shares a receipt (a PDF such as a REWE eBon,
  a photo or pasted receipt text) or says "here is my receipt", "book this
  receipt", "I went shopping, here's the bon", "I uploaded the receipt". For a single product bought
  without a receipt, use grocy-inventory-management. For barcodes, use
  grocy-product-management.
---

# Receipt Import

Turn a store receipt into Grocy purchases with as few questions as possible. Lines the household bought before are booked silently; only new ones need the user, all in one message.

## Before You Start

Load the **grocy-household-profile** skill for: locations, quantity units and typical best-before days, which you need when you propose new products.

## Words

- **Receipt line**: one entry on the receipt: printed text, amount or weight, price. Deposit, service fee and discount lines are receipt lines too, but name no product.
- **Receipt alias**: the printed text of a line, remembered with its product (stored as a product barcode `<store>:<text>`, e.g. `rewe:BIO FETA 45%`). The next receipt of the same store resolves the line on its own.

## Available MCP Tools

- `check_receipt(store=..., total=..., lines=[...])` — resolves every line, computes the stock amount it adds and checks the sum. Changes nothing. Returns `ok`, `sum` (`difference` = total − sum of all lines), `counts` and per line `status`: `alias` (known), `assigned` (you gave the product; `learns_alias` shows the alias that will be remembered), `unknown` (with up to 3 `candidates`), `needs_conversion` (a weight line whose product has no real kg conversion, or a known line whose remembered package size is in a unit without a real conversion to the stock unit), `needs_amount` (the product is bought and stocked in pieces and nobody said yet how many one pack holds) or `skipped`. `note` is the brand or variety the stock entry will get, null when none is known. `issue` explains every line that blocks booking; `warning` marks a line that books 1 per piece because its package size is unknown. `store_exists` says whether Grocy knows the store yet (`purchase_receipt` creates it).
- `purchase_receipt(store=..., total=..., lines=[...], note=..., document_id=...)` — books all product lines, learns the aliases of assigned lines, reduces the shopping list. Books **nothing** if any line has an issue or the sum is off (`status: "rejected"`). `document_id` (only when the lines came from a document upload) deletes that upload once the receipt is booked; on `rejected` or `partial` it stays, and an unknown id does not stop the booking (`document_upload.error`).
- `list_document_uploads()` — the PDFs and photos the user uploaded on the scanner page (`id`, `file_name`, `uploaded_at`, `read_at`: null until read, `first_line`, `pages`, `chars`; a photo has `photo: true` instead of these three), newest first.
- `get_document_upload(id=...)` — the text of one upload, pages under `--- page N ---` separators, and marks it read. Cut at 100 000 characters with `truncated: true`. A photo comes as an image.
- `get_products(query=...)` — search similar products before proposing a new one; the matches are in `items`.
- `create_product(...)`, `create_quantity_unit_conversion(...)`, `add_product_barcode(...)`, `remove_product_barcode(barcode=...)` — see grocy-product-management.

Each line is an object:

| Field | Meaning |
|---|---|
| `text` | Article text exactly as printed, e.g. `"BIO FETA 45%"`. Never translate, expand or fix it. |
| `price` | Line total as printed, as a number with a dot (`1,77` → `1.77`). Negative for discount lines. |
| `quantity` | Pieces for `unit: "piece"` (default 1); kilograms for `unit: "kg"`. |
| `unit` | `"piece"` (default) or `"kg"` for lines sold by weight. |
| `product_name` / `product_id` | Only for lines check_receipt reported as `unknown`: the Grocy product the user chose. |
| `amount` | Optional total stock amount of the line in the product's stock unit (e.g. `12000` for 12 × 1 l when milk is stocked in ml). Use it when you assign a packaged product and for `needs_amount` lines, so the alias remembers the package size. |
| `note` | Brand or variety of the article, e.g. `"dark, 70 %"`. It goes on the stock entry and is remembered with the receipt alias, unless the alias has a note already. See Step 3. |
| `skip` | `true` for deposit, service fee and discount lines. Their price still counts for the sum. |
| `remember_alias` | `false` for generic texts that name no product (see below). |

Pass **every** line of the receipt, skipped ones included, in printed order. The line numbers in the result count from 1 in that order.

## Where the receipt comes from

Read the receipt whichever way you can: a PDF, a photo or pasted text you read yourself. When the user says "I uploaded the receipt", or shares a PDF or photo that does not reach you (some chat clients do not pass attachments on), use the document upload:

1. `list_document_uploads()`. Take the newest upload with `read_at` null; with several unread ones, ask which one is meant by `file_name` and `first_line`. None: ask the user to upload the PDF or photos on the scanner page (*Upload* in its ☰ menu). The server keeps an upload for 3 days.
2. `get_document_upload(id=...)`: the text is the PDF's own, see below; a photo you read yourself. Pass the lines through the workflow as usual.
3. Book with `purchase_receipt(..., document_id=<id>)`, so the upload is deleted and not booked twice. After `rejected` or `partial` it stays for the retry.

Each photo is its own upload. Photos uploaded within a few minutes are usually parts of one receipt, the first uploaded at the top: read them all before `check_receipt`, count lines that show on two photos once, and book with the `document_id` of any one of them (the others expire). If you had to ask the user something, open the photos again before you book: you may no longer see them.

## Reading a REWE eBon

The PDF text looks like this (invented example):

```
                                     EUR
OAT DRINK                          3,96 A
              4 Stk x    0,99
BANANAS                            2,58 B
          1,230 kg x   2,10 EUR/kg
PUMPKIN                            1,34 B
       Handeingabe E-Bon   0,612 kg
SNACK MIX                          1,49 B
PFAND 0,25 EUR                     0,25 A *
SERVICEGEB.ABHO.                   1,50 B
COUPON                            -0,50 B
--------------------------------------
SUMME                   EUR      10,62
```

| Printed | Line to pass |
|---|---|
| `OAT DRINK 3,96 A` + `4 Stk x 0,99` below | `{"text": "OAT DRINK", "price": 3.96, "quantity": 4}`: the price on the article line is already the total |
| `BANANAS 2,58 B` + `1,230 kg x 2,10 EUR/kg` below | `{"text": "BANANAS", "price": 2.58, "quantity": 1.23, "unit": "kg"}` |
| `PUMPKIN 1,34 B` + `Handeingabe E-Bon 0,612 kg` below | `{"text": "PUMPKIN", "price": 1.34, "quantity": 0.612, "unit": "kg"}`: also a weight line |
| `PFAND ...` (deposit) | `{"text": "PFAND 0,25 EUR", "price": 0.25, "skip": true}` |
| `SERVICEGEB.ABHO.` (pick-up fee) | `{"text": "SERVICEGEB.ABHO.", "price": 1.50, "skip": true}` |
| a line with a minus price (discount, coupon) | `{"text": "COUPON", "price": -0.50, "skip": true}` |

- The letter after the price (`A`, `B`) is the VAT rate and `*` marks lines without bonus: ignore both.
- `total` is the amount on the `SUMME` line.
- Everything after `SUMME` is not a line: payment, tax table, TSE data, the "REWE Bonus" block with its coupons and credit. The bonus credit does not reduce the total.
- `note`: store and date, e.g. `"REWE 2026-01-15"` (date from the `Datum:` line or the date near `Bon-Nr.`).
- `store`: `"REWE"` for every REWE market.

**Generic texts** such as `Versch. Sorten` ("various kinds") or a bare number name no product. Ask the user what it was, assign it, and set `remember_alias: false`, so the text never resolves later lines.

**Deposit, fees and discounts never become products.** Everything else is tracked: food, drinks, snacks and also drugstore and household goods (toilet paper, diapers). For a rare oddity, ask.

## Workflow

### Step 1: Check

Build all lines and call `check_receipt(store="REWE", total=..., lines=[...])`.

- `sum.ok` false: you misread a line. Re-read the receipt (a missed line, a `Stk` total, a comma) and check again. Don't ask the user about the sum unless you can't find the error.
- `ok` true and no line has a `warning`: book right away (Step 3.5) without asking anything, with `note` set where Step 3.3 allows it. Otherwise go to Step 2.

### Step 2: Ask once, in one numbered message

Collect every `unknown`, `needs_conversion`, `needs_amount`, `issue` and `warning` line in **one** message, numbered by line, each with a proposal. Units and product cuts follow "How Detailed to Track" in grocy-product-management:

1. **Look for similar products first.** Use the `candidates`, and search with `get_products(query=...)` for the main word, in the household's language (`KAESE GERIEB.` → "cheese", in German "Käse"). Receipt texts are abbreviated and write umlauts as `AE`, `OE`, `UE`. Propose an existing product when it fits: another brand, size or flavour of something the household has becomes an alias on that product (on the child, if a recipe tells the varieties apart).
2. **New products** only when nothing fits: propose name, location, stock unit and best-before days in the same line, so the user can confirm them all at once. If no existing location fits (soap in a kitchen set up for food), propose a new one in the same line and create it with `create_location` once confirmed. Packaged goods are stocked in their container (can, jar, pack) with its size in g or ml; loose goods sold by weight in pieces.
3. **Weight lines** (`needs_conversion`): the product needs to know how much stock 1 kg is. A 1:1 conversion between two different units is a placeholder Grocy creates by itself, so the issue may say one exists: it still needs the real factor. Stock unit g: the factor is 1000, don't ask. Stock unit piece: ask "about how many per kg?" once; Grocy converts from then on. The server books whole pieces; `rounded_from` shows the exact value and needs no question.
4. **Package sizes**: never guess one, and never let a line book 1 per piece when a pack holds more. A line of a product stocked in g, ml, l or kg whose package size is unknown has an `issue`; propose the size ("Milk, 1 l cartons") and pass `amount` = quantity × package size. A line with a `warning` books 1 per piece: if a pack holds more (eggs, rolls), propose the size the same way. A `needs_amount` line needs the count once: "Cheese slices, 10 per pack?", or 1 for single pieces ("Lemon, 1 each?"), then `amount` = quantity × count. When you assign an `unknown` line to a product stocked in pieces, propose the count in the same question, or the next check asks for it.
5. **Parent without own stock**: the `issue` says so and `candidates` lists its children. Propose the child that fits, or a new one. If the `issue` names a `remove_product_barcode` call, make it before you check again; the text is then remembered with the child.

Don't ask about best-before dates or storage locations of existing products: the product defaults apply.

```
Agent: "I read 19 lines, total 28.40. 14 I know. 5 are new:
2. MOUNTAIN TEA (3 pcs) → Herbal tea (existing)?
5. ZUCCHINI (0.840 kg) → Zucchini (existing, stocked in pieces): about how many per kg?
8. CHICKPEAS 400G → new product "Chickpeas", pantry, stocked in cans of 400 g, 730 days?
12. CORN CRACKERS → Crackers (existing, stocked in pieces): how many per pack?
16. Versch. Sorten (2.29) → what was it?
Deposit and service fee are not booked."

User: "2 yes, 5 about 3 per kg, 8 ok, 12 yes, 10 per pack, 16 was chocolate"
```

### Step 3: Fix and book

1. Create what the user confirmed: `create_product(..., qu_stock_name="can")` and `create_quantity_unit_conversion(product_name="Chickpeas", from_unit_name="can", to_unit_name="g", factor=400)` for a new packaged product, `create_quantity_unit_conversion(product_name="Zucchini", from_unit_name="kg", to_unit_name="piece", factor=3)` for a weight line. `create_quantity_unit_conversion` also corrects an existing 1:1 placeholder.
2. Set `product_name` on the assigned lines (and `remember_alias: false` on generic ones) and `amount` where the package size or count was asked.
3. Set `note` on lines whose product is broader than the article, so varieties can be told apart in stock: the user says "0 was the dark chocolate" → product Chocolate, `note: "dark"`. Do it for known lines with `note` null too, when the printed text makes the variety clear (`CHOC CARAMEL` on Chocolate → `"caramel"`). Write it in the household's language. Leave it empty when you would have to guess, and never ask only for a note.
4. `check_receipt` again and look at `amount` and `unit_name` of the assigned lines: they must be plausible ("1 can Chickpeas", "500 g Flour", not "1 g").
5. When `ok` is true: `purchase_receipt(store="REWE", total=..., lines=[...], note="REWE 2026-01-15")` with the same lines.

An `issue` saying the alias belongs to another product means the line was assigned differently before. Ask which is right: keep the old one (drop `product_name`), book this once with `remember_alias: false`, or move it with `remove_product_barcode(barcode="rewe:...")` and book again.

### Step 4: Clean up the shopping list

The import reduces products only. `get_shopping_list()` afterwards:

- Free text (`product_id` null) that is on the receipt: remove it with `remove_from_shopping_list(item_id=...)`.
- Ticked items left over: offer to remove them with `remove_from_shopping_list(done_only=True)`. Only after the receipt is booked completely, never after `rejected` or `partial`.

### Step 5: Summary

Keep it short:

```
Booked 17 articles from REWE (28.40 €).
New: Chickpeas. Remembered 4 receipt texts.
Shopping list: Milk and Bananas done, Eggs 6 left.
Not booked: deposit 0.25, service fee 1.50.
```

`status: "partial"` means Grocy failed mid-way: say which lines (`not_booked`) are missing and what the `error` says. Booked lines stay booked. After a partial result or a timeout, first check with `get_stock(product_name=...)` whether the `not_booked` lines arrived anyway; then book the rest with a second `purchase_receipt` containing only those lines and their prices, with `total` = their sum. Never re-send booked lines: Grocy would book them twice (undo in Grocy's stock journal if that happens).

## Common Patterns

| Situation | Action |
|---|---|
| "I uploaded the receipt" | `list_document_uploads` → newest unread → `get_document_upload` → `check_receipt` → `purchase_receipt(document_id=...)` |
| PDF or photo shared in the chat but it does not reach you | point the user to the scanner page: *Upload* |
| Receipt shared | read lines → `check_receipt` → `ok`? `purchase_receipt` : ask once |
| Same text twice on one receipt | pass both lines; assign both if unknown. Two different products for the same text: `remember_alias: false` on one |
| `issue` mentions tare weight | the product is weighed with its container; `skip: true` and book it with the user by hand |
| Line for a product sold by weight but stocked in g | conversion factor 1000, no question |
| User names or corrects the variety of a known line | `add_product_barcode(barcode="rewe:<text>", product_id=..., note="dark")`; later receipts use it |
| User says a known line is wrong | `remove_product_barcode(barcode="rewe:<text>")`, then assign anew |

## Credits

Receipt aliases stored as barcodes come from [lidl-to-grocy](https://github.com/diogotcorreia/lidl-to-grocy); the sum check against the receipt total from [rewe-ebon-parser](https://github.com/webD97/rewe-ebon-parser).

## Integration with Other Skills

- **grocy-product-management**: creating products, barcodes and unit conversions
- **grocy-inventory-management**: stock after the import, single purchases without a receipt
- **grocy-shopping-list**: the list the import reduces
- **grocy-household-profile**: defaults for new products
