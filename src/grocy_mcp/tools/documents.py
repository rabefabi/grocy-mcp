"""
Document upload tools: read the PDFs and look at the photos the user uploaded
on the scanner page (a receipt, a recipe, anything else).
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import Image

from .. import document_uploads
from ..utils.annotations import READ_ONLY, WRITE

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from ..client import GrocyClient

MAX_CHARS = 100_000


def register(mcp: FastMCP, client: GrocyClient) -> None:
    """Register document upload tools."""

    @mcp.tool(annotations=READ_ONLY)
    def list_document_uploads() -> dict[str, Any]:
        """
        List the documents (PDFs and photos) the user uploaded on the scanner
        page (/scan, "Upload"), newest first. Use it when the user says they
        uploaded a receipt or recipe, or when a PDF or photo shared in the chat
        did not reach you. The server keeps an upload for 3 days.

        Returns:
            uploads: per upload id, file_name, uploaded_at, read_at (null until
            get_document_upload read it), first_line (first non-empty line of
            the text), pages, chars. A photo has photo: true instead of the
            last three. Each photo is its own upload: photos uploaded within a
            few minutes usually show one document, its first page uploaded
            first. Otherwise, with several unread uploads, ask the user which
            one is meant. suggestion when there is none: ask the user to
            upload the PDF or photos on the scanner page.
        """
        uploads = document_uploads.list_uploads()
        result: dict[str, Any] = {"uploads": uploads}
        if not uploads:
            result["suggestion"] = (
                "No document upload: ask the user to upload the PDF or photos on the scanner page (/scan, Upload)"
            )
        return result

    @mcp.tool(annotations=WRITE)
    def get_document_upload(id: str) -> Any:  # a dict annotation would refuse the image
        """
        Read an uploaded document and mark it as read (read_at). A photo comes
        as an image: look at it yourself, and call this again when you need a
        detail later. The text of a PDF is what the PDF contains, page by page under
        "--- page N ---" separators, in the PDF's own column layout. Read it as
        you would a PDF shared in the chat: for a receipt see
        grocy-receipt-import (book it with purchase_receipt(document_id=...)),
        for a recipe grocy-recipe-import.

        Args:
            id: The upload's id from list_document_uploads

        Returns:
            id, file_name, uploaded_at, read_at, pages, chars (of the whole
            text), text (cut at 100000 characters), truncated (true when it
            was cut). For a photo: id, file_name, uploaded_at, read_at, photo,
            followed by the image. error when the id is unknown or the upload expired.
        """
        upload = document_uploads.get_upload(id, mark_read=True)
        if upload is None:
            return {
                "error": f"No document upload {id} (deleted or older than 3 days)",
                "suggestion": "Call list_document_uploads, or ask the user to upload it again",
            }
        if "photo" in upload:
            return [document_uploads.summary(upload), Image(data=base64.b64decode(upload["photo"]), format="jpeg")]
        text = upload["text"]
        return {
            **{k: v for k, v in document_uploads.summary(upload).items() if k != "first_line"},
            "text": text[:MAX_CHARS],
            "truncated": len(text) > MAX_CHARS,
        }
