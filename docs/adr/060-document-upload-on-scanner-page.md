# ADR-060: Document Upload on the Scanner Page

**Status:** Accepted
**Date:** 2026-12-04
**Deciders:** Maintainer

## Context

The **Receipt import** relies on the MCP client's model reading the receipt
(ADR-059, point 2). Some chat clients do not pass PDF attachments to the model,
and some assistants have no shell, OCR or vision to read a PDF another way. For
them an eBon PDF cannot reach the **Receipt import** at all.

## Decision

1. **A Document upload on the scanner page.** The user uploads a PDF on the
   scanner page; the server extracts its text and keeps only the text for three
   days. The assistant reads it through MCP tools (`list_document_uploads`,
   `get_document_upload`). It is not specific to receipts: any text PDF, such as
   a recipe, works the same way.
2. **Text only, no parsing.** The server does not turn the text into
   **Receipt lines**, extract a date or store, or mask numbers. The assistant
   reads the lines as before, so ADR-059 point 2 stands and the server stays
   store-neutral. (Amended by ADR-064: photos are kept as images.)
3. **An additional way in.** Assistants that read PDFs, photos or pasted text
   themselves keep doing so; every tool works without a document upload.
4. **Booking cleans up.** `purchase_receipt` takes an optional `document_id` and
   deletes the upload once the receipt is booked, so it is not booked twice.

## Considered Options

- **Shared volume or shell access for the assistant**: ties the server to one
  deployment and gives the assistant more access than reading a file needs.
- **Fixing attachments in the chat client**: outside this project, and every
  client would need it separately.
- **A REWE parser in the server at upload**: precise and checks the sum early,
  but store-specific and not needed as long as the assistant reads the lines well.

## Consequences

- The workflow spans two surfaces: upload on the scanner page, booking in the chat.
- grocy-mcp now stores user documents as text in its data directory, for at most
  three days. Text-free PDFs (scans, photos) are rejected; they still need an
  assistant that can read images.
- `pypdf` becomes a runtime dependency.
