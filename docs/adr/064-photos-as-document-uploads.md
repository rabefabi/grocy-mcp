# ADR-064: Photos Are Document Uploads; the Assistant Reads Them

**Status:** Accepted
**Date:** 2027-01-02
**Deciders:** Maintainer
**Amends:** ADR-060 (decision 2, text only)

## Context

Cookbook pages, recipe cards and paper receipts exist only as photos. A user
whose only way to the assistant is a chat without attachments, such as Home
Assistant Assist, cannot show them to it, and the **Document upload** refuses
them. Receipts and recipes come in the same forms, PDF or photo; they differ
only in what the assistant books from them.

## Decision

1. **One upload for both forms.** The scanner page's *Upload* takes PDFs and
   photos and does not ask what they are. The user tells the assistant, which
   fetches the upload when asked; nothing is pushed into the chat.
2. **No OCR in the server.** A PDF's text layer is passed on as text, a photo as
   an image (MCP image content). Reading it is the job of the client's model, as
   in ADR-059, point 2.
3. **One photo is one document upload.** Photos of the same recipe or receipt
   are recognised by their upload time and content, not by a group.
4. **A shrunk copy is kept.** The server turns the photo upright, limits it to
   1568 pixels, drops its metadata (such as the location) and stores it in the
   same JSON file as the PDF texts, for the same three days. 1568 is a size
   common clients pass on unchanged; one of them halves anything larger, so a
   bigger copy would arrive with less detail.
5. **Recipes do not clean up.** `create_recipe` gets no `document_id`: a recipe
   created twice is harmless, unlike a receipt booked twice. The upload expires
   or the user deletes it.

## Considered Options

- **Another chat client for the assistant**: photo and conversation in one
  place, but one more app and login for a user who has Home Assistant already.
- **Photos on the scan list**: it holds products to book (ADR-062), not
  documents.
- **OCR in the server**: needs language data, makes the add-on much larger and
  reads layouts and handwriting worse than a model that sees the photo. Whoever
  runs an assistant without vision can give that assistant an OCR tool.
- **Several photos in one upload**: needs its own storage format and a tool that
  returns images in portions, since clients limit the images per tool result.

## Consequences

- An assistant without vision cannot use a photo.
- Two recipes photographed right after each other can be mixed up; the
  assistant tells them apart by content or asks.
- Chat clients may keep only text between messages, so the skills tell the
  assistant to open the photo again before it books after a question.
- A long receipt needs several photos; in one it becomes too narrow to read.
- PDFs without a text layer are still refused; a photo of the page works.
