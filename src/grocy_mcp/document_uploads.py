"""
Document uploads: PDFs the user uploaded on the scanner page so the assistant
can read them (a receipt, a recipe, anything with a text layer).

The page sends the file over a small HTTP API; the server keeps only its text,
never the PDF, in one JSON file in the data directory (it survives a restart).
The MCP tools ``list_document_uploads`` and ``get_document_upload`` read it,
and ``purchase_receipt`` deletes an upload once it is booked. An upload
expires ``EXPIRES_AFTER`` after its upload time; expired ones are dropped on
the next access. The server extracts text and nothing else: it does not parse
receipts, dates or stores.

Each upload: ``id``, ``file_name``, ``uploaded_at``, ``read_at`` (None until
``get_document_upload`` reads it), ``text`` (pages joined with
``--- page N ---`` separators), ``pages``, ``chars``.
"""

from __future__ import annotations

import io
import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from pypdf import PdfReader
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from .config import get_settings

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

log = logging.getLogger("grocy_mcp")

_lock = threading.Lock()

MAX_BYTES = 10 * 1024 * 1024
EXPIRES_AFTER = timedelta(days=3)
PREVIEW_LINES = 12


class UploadError(Exception):
    """The upload is refused; the message is for the user on the scanner page."""


def _path() -> Path:
    return Path(get_settings().data_dir) / "document_uploads.json"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load() -> dict[str, dict[str, Any]]:
    """All uploads that have not expired yet."""
    path = _path()
    if not path.exists():
        return {}
    cutoff = (_now() - EXPIRES_AFTER).isoformat(timespec="seconds")
    uploads = json.loads(path.read_text(encoding="utf-8"))
    return {k: u for k, u in uploads.items() if u["uploaded_at"] > cutoff}


def _save(uploads: dict[str, dict[str, Any]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(uploads, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def first_line(text: str) -> str:
    """The first non-empty line of the text, trimmed; page separators do not count."""
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("--- page "):
            return line
    return ""


def extract_text(data: bytes) -> tuple[str, int]:
    """Text of all pages, each under a ``--- page N ---`` separator, and the page count.

    Raises UploadError for a file that is not a readable PDF or has no text layer.
    """
    if b"%PDF-" not in data[:1024]:
        raise UploadError("This is not a PDF file")
    try:
        reader = PdfReader(io.BytesIO(data))
        texts = [(page.extract_text() or "").strip("\n") for page in reader.pages]
    except Exception as e:
        log.warning("Cannot read uploaded PDF: %s", e)
        raise UploadError("Cannot read this PDF (damaged or password protected)") from e
    if not any(t.strip() for t in texts):
        raise UploadError("No text in this PDF – send it to your assistant as a photo")
    text = "\n".join(f"--- page {n} ---\n{t}" for n, t in enumerate(texts, 1))
    return text, len(texts)


def add_upload(file_name: str, data: bytes) -> dict[str, Any]:
    """Store the text of a PDF as a new upload. Raises UploadError; nothing is stored then."""
    if len(data) > MAX_BYTES:
        raise UploadError("The file is larger than 10 MB")
    text, pages = extract_text(data)
    upload = {
        "id": uuid.uuid4().hex[:12],
        "file_name": " ".join(file_name.split())[:200] or "document.pdf",
        "uploaded_at": _now().isoformat(timespec="seconds"),
        "read_at": None,
        "text": text,
        "pages": pages,
        "chars": len(text),
    }
    with _lock:
        uploads = _load()
        uploads[upload["id"]] = upload
        _save(uploads)
    return upload


def summary(upload: dict[str, Any]) -> dict[str, Any]:
    """An upload without its text, with its first non-empty line."""
    return {
        "id": upload["id"],
        "file_name": upload["file_name"],
        "uploaded_at": upload["uploaded_at"],
        "read_at": upload["read_at"],
        "first_line": first_line(upload["text"]),
        "pages": upload["pages"],
        "chars": upload["chars"],
    }


def list_uploads() -> list[dict[str, Any]]:
    """Summaries of all uploads, newest first."""
    with _lock:
        uploads = list(_load().values())
    # Newest first; of two in the same second the later one (stable sort on the reversed list).
    uploads = sorted(reversed(uploads), key=lambda u: u["uploaded_at"], reverse=True)
    return [summary(u) for u in uploads]


def get_upload(upload_id: str, mark_read: bool = False) -> dict[str, Any] | None:
    with _lock:
        uploads = _load()
        upload = uploads.get(upload_id)
        if upload is not None and mark_read:
            upload["read_at"] = _now().isoformat(timespec="seconds")
            _save(uploads)
        return upload


def delete_upload(upload_id: str) -> bool:
    with _lock:
        uploads = _load()
        if uploads.pop(upload_id, None) is None:
            return False
        _save(uploads)
        return True


async def _read_body(request: Request) -> bytes:
    """The request body, refused as soon as it passes the size limit."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_BYTES:
        raise UploadError("The file is larger than 10 MB")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise UploadError("The file is larger than 10 MB")
    return bytes(body)


def register(mcp: FastMCP) -> None:
    """Register the HTTP API of the scanner page's document uploads."""

    @mcp.custom_route("/scan/api/documents", methods=["GET"])
    async def documents_list(request: Request) -> JSONResponse:
        return JSONResponse(list_uploads())

    @mcp.custom_route("/scan/api/documents", methods=["POST"])
    async def documents_upload(request: Request) -> JSONResponse:
        """The PDF as raw body; its name URL-encoded in the X-File-Name header."""
        name = unquote(request.headers.get("x-file-name", ""))
        try:
            data = await _read_body(request)
            upload = await run_in_threadpool(add_upload, name, data)
        except UploadError as e:
            return JSONResponse({"error": str(e)}, status_code=413 if "10 MB" in str(e) else 400)
        lines = [l for l in upload["text"].splitlines() if l.strip() and not l.startswith("--- page ")]
        return JSONResponse({**summary(upload), "preview": "\n".join(lines[:PREVIEW_LINES])})

    @mcp.custom_route("/scan/api/documents/{document_id}", methods=["GET"])
    async def documents_get(request: Request) -> JSONResponse:
        """One upload with its text, for the preview on the page; does not mark it read."""
        upload = get_upload(request.path_params["document_id"])
        if upload is None:
            return JSONResponse({"error": "Unknown document upload"}, status_code=404)
        return JSONResponse({**summary(upload), "text": upload["text"]})

    @mcp.custom_route("/scan/api/documents/{document_id}", methods=["DELETE"])
    async def documents_delete(request: Request) -> JSONResponse:
        if not delete_upload(request.path_params["document_id"]):
            return JSONResponse({"error": "Unknown document upload"}, status_code=404)
        return JSONResponse({"deleted": True})
