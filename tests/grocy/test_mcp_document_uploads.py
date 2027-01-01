"""Document uploads: scanner page upload API -> list/get_document_upload -> purchase_receipt.

Fixture PDFs are generated here with invented content; no real receipt is used.
"""

from __future__ import annotations

import base64
import io
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import pytest
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from grocy_mcp import document_uploads
from grocy_mcp.config import get_settings

EBON = [
    "                                     EUR",
    "OAT DRINK                          3,96 A",
    "              4 Stk x    0,99",
    "SNACK MIX                          1,49 B",
    "PFAND 0,25 EUR                     0,25 A *",
    "--------------------------------------",
    "SUMME                   EUR       5,70",
]


def make_pdf(pages: list[list[str]]) -> bytes:
    """A PDF with one text page per list of lines (monospace, so columns survive); empty list = blank page."""
    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Courier"),
        })
    )
    for lines in pages:
        page = writer.add_blank_page(width=420, height=600)
        if lines:
            ops = ["BT /F1 9 Tf 11 TL 20 570 Td"]
            ops += [f"({l.replace(chr(92), '').replace('(', '[').replace(')', ']')}) '" for l in lines]
            ops.append("ET")
            stream = DecodedStreamObject()
            stream.set_data("\n".join(ops).encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(stream)
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
            })
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def make_photo() -> bytes:
    """A phone photo held upright: stored sideways (red half left) with an EXIF note to turn it clockwise."""
    photo = Image.new("RGB", (4000, 3000), "blue")
    photo.paste("red", (0, 0, 2000, 3000))
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotate 90° clockwise to show
    out = io.BytesIO()
    photo.save(out, "JPEG", exif=exif)
    return out.getvalue()


@pytest.fixture
def docs_api(mcp_app, monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "data_dir", str(tmp_path))
    transport = httpx.ASGITransport(app=mcp_app.streamable_http_app())
    return httpx.AsyncClient(transport=transport, base_url="http://test/scan/api/")


@pytest.fixture
def stored(tmp_path):
    return tmp_path / "document_uploads.json"


async def upload(api: httpx.AsyncClient, data: bytes, name: str = "eBon 2026-01-15.pdf"):
    return await api.post(
        "documents",
        content=data,
        headers={"Content-Type": "application/pdf", "X-File-Name": quote(name)},
    )


class TestUploadEndpoint:
    async def test_text_pdf_is_stored_as_text_only(self, docs_api, stored):
        data = make_pdf([EBON, ["SECOND PAGE"]])
        res = await upload(docs_api, data, "Bön 15.01.pdf")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["file_name"] == "Bön 15.01.pdf"
        assert body["first_line"] == "EUR"
        assert body["pages"] == 2 and body["read_at"] is None
        assert "OAT DRINK" in body["preview"] and "--- page" not in body["preview"]

        raw = stored.read_text(encoding="utf-8")
        [entry] = json.loads(raw).values()
        assert set(entry) == {"id", "file_name", "uploaded_at", "read_at", "text", "pages", "chars"}
        assert "--- page 2 ---\nSECOND PAGE" in entry["text"]
        assert "%PDF" not in raw and "/Courier" not in raw

        listed = (await docs_api.get("documents")).json()
        assert [d["id"] for d in listed] == [body["id"]]
        assert "text" not in listed[0]
        full = (await docs_api.get(f"documents/{body['id']}")).json()
        assert "SUMME" in full["text"] and full["read_at"] is None  # the page preview does not mark it read

    async def test_pdf_without_text_layer_is_rejected(self, docs_api, stored):
        res = await upload(docs_api, make_pdf([[]]))
        assert res.status_code == 400
        assert "No text in this PDF" in res.json()["error"]
        assert not stored.exists()

    async def test_non_pdf_is_rejected(self, docs_api, stored):
        res = await upload(docs_api, b"OAT DRINK 3,96\nSUMME 3,96\n", "bon.txt")
        assert res.status_code == 400
        assert "not a PDF" in res.json()["error"]
        broken = await upload(docs_api, b"%PDF-1.7\nnot really a pdf")
        assert broken.status_code == 400
        assert not stored.exists()

    async def test_damaged_photo_is_rejected(self, docs_api, stored):
        res = await upload(docs_api, make_photo()[:5000], "page.jpg")
        assert res.status_code == 400
        assert "readable photo" in res.json()["error"]
        assert not stored.exists()

    async def test_file_over_10_mb_is_rejected(self, docs_api, stored):
        big = make_pdf([EBON]) + b"\n%" + b"x" * document_uploads.MAX_BYTES
        res = await upload(docs_api, big)
        assert res.status_code == 413
        assert "10 MB" in res.json()["error"]
        assert not stored.exists()

    async def test_delete(self, docs_api):
        first = (await upload(docs_api, make_pdf([EBON]), "a.pdf")).json()
        second = (await upload(docs_api, make_pdf([["OTHER"]]), "b.pdf")).json()
        assert [d["id"] for d in (await docs_api.get("documents")).json()] == [second["id"], first["id"]]
        assert (await docs_api.delete(f"documents/{first['id']}")).status_code == 200
        assert (await docs_api.delete(f"documents/{first['id']}")).status_code == 404
        assert [d["id"] for d in (await docs_api.get("documents")).json()] == [second["id"]]


class TestTools:
    async def test_list_get_and_read_at(self, docs_api, call_tool):
        empty = await call_tool("list_document_uploads")
        assert empty["uploads"] == [] and "suggestion" in empty
        uploaded = (await upload(docs_api, make_pdf([EBON, ["PAGE TWO"]]))).json()

        [item] = (await call_tool("list_document_uploads"))["uploads"]
        assert item == {
            "id": uploaded["id"],
            "file_name": "eBon 2026-01-15.pdf",
            "uploaded_at": uploaded["uploaded_at"],
            "read_at": None,
            "first_line": "EUR",
            "pages": 2,
            "chars": uploaded["chars"],
        }

        doc = await call_tool("get_document_upload", id=uploaded["id"])
        assert doc["truncated"] is False and doc["read_at"] is not None
        assert doc["text"].startswith("--- page 1 ---\n")
        assert "\n--- page 2 ---\nPAGE TWO" in doc["text"]
        assert "SUMME" in doc["text"] and doc["chars"] == len(doc["text"])
        [item] = (await call_tool("list_document_uploads"))["uploads"]
        assert item["read_at"] == doc["read_at"]

    async def test_photo_comes_as_an_upright_image(self, docs_api, call_tool, mcp_app):
        res = await upload(docs_api, make_photo(), "page.jpg")
        assert res.status_code == 200, res.text
        uploaded = res.json()
        [item] = (await call_tool("list_document_uploads"))["uploads"]
        assert item == {
            "id": uploaded["id"],
            "file_name": "page.jpg",
            "uploaded_at": uploaded["uploaded_at"],
            "read_at": None,
            "photo": True,
        }

        entry, image = await mcp_app.call_tool("get_document_upload", {"id": uploaded["id"]})
        assert json.loads(entry.text)["read_at"] is not None
        assert image.type == "image" and image.mimeType == "image/jpeg"
        photo = Image.open(io.BytesIO(base64.b64decode(image.data)))
        assert photo.size == (1176, 1568) and not photo.getexif()
        top, bottom = photo.getpixel((588, 100)), photo.getpixel((588, 1460))
        assert top[0] > 200 and bottom[2] > 200  # red on top: turned the right way

    async def test_long_text_is_truncated(self, docs_api, call_tool):
        rows = [f"LINE {n:04d} " + "x" * 100 for n in range(1000)]
        uploaded = (await upload(docs_api, make_pdf([rows[i:i + 50] for i in range(0, 1000, 50)]))).json()
        assert uploaded["chars"] > 100_000
        doc = await call_tool("get_document_upload", id=uploaded["id"])
        assert doc["truncated"] is True and len(doc["text"]) == 100_000
        assert doc["chars"] == uploaded["chars"]

    async def test_unknown_id(self, docs_api, call_tool):
        result = await call_tool("get_document_upload", id="nope")
        assert "No document upload nope" in result["error"]

    async def test_upload_older_than_3_days_is_gone(self, docs_api, call_tool, stored):
        uploaded = (await upload(docs_api, make_pdf([EBON]))).json()
        entries = json.loads(stored.read_text(encoding="utf-8"))
        old = datetime.now(timezone.utc) - timedelta(days=3, minutes=1)
        entries[uploaded["id"]]["uploaded_at"] = old.isoformat(timespec="seconds")
        stored.write_text(json.dumps(entries), encoding="utf-8")

        assert (await call_tool("list_document_uploads"))["uploads"] == []
        assert "error" in await call_tool("get_document_upload", id=uploaded["id"])
        assert (await docs_api.get("documents")).json() == []

        fresh = (await upload(docs_api, make_pdf([EBON]))).json()
        assert list(json.loads(stored.read_text(encoding="utf-8"))) == [fresh["id"]]  # expired one dropped


class TestPurchaseReceiptWithDocument:
    @pytest.fixture
    def lines_for(self, api_get, api_post, api_delete, default_location_id, name_factory):
        created: list[int] = []
        shops: list[str] = []

        def _make() -> tuple[str, list[dict], int]:
            unit = next(u for u in api_get("/api/objects/quantity_units") if u["name"] == "piece")
            pid = int(api_post("/api/objects/products", {
                "name": name_factory("Oat"), "qu_id_stock": unit["id"], "qu_id_purchase": unit["id"],
                "qu_id_consume": unit["id"], "default_best_before_days": 0, "location_id": default_location_id,
            })["created_object_id"])
            created.append(pid)
            shop = name_factory("DocShop")
            shops.append(shop)
            return shop, [{"text": "OAT DRINK", "price": 3.96, "quantity": 4, "amount": 4, "product_name": api_get(f"/api/objects/products/{pid}")["name"]}], pid

        yield _make
        for pid in created:
            api_delete(f"/api/objects/products/{pid}")
        for s in api_get("/api/objects/shopping_locations"):
            if s["name"] in shops:
                api_delete(f"/api/objects/shopping_locations/{s['id']}")

    async def test_booked_receipt_deletes_the_upload(self, docs_api, call_tool, lines_for):
        shop, lines, _ = lines_for()
        uploaded = (await upload(docs_api, make_pdf([EBON]))).json()
        result = await call_tool(
            "purchase_receipt", store=shop, total=3.96, lines=lines, document_id=uploaded["id"]
        )
        assert result["status"] == "booked", result
        assert result["document_upload"] == {"id": uploaded["id"], "deleted": True}
        assert (await call_tool("list_document_uploads"))["uploads"] == []

    async def test_rejected_receipt_keeps_the_upload(self, docs_api, call_tool, lines_for):
        shop, lines, _ = lines_for()
        uploaded = (await upload(docs_api, make_pdf([EBON]))).json()
        result = await call_tool(
            "purchase_receipt", store=shop, total=9.99, lines=lines, document_id=uploaded["id"]
        )
        assert result["status"] == "rejected", result
        assert "document_upload" not in result
        assert [d["id"] for d in (await call_tool("list_document_uploads"))["uploads"]] == [uploaded["id"]]

    async def test_unknown_document_id_still_books(self, docs_api, call_tool, lines_for):
        shop, lines, _ = lines_for()
        keep = (await upload(docs_api, make_pdf([EBON]))).json()
        result = await call_tool(
            "purchase_receipt", store=shop, total=3.96, lines=lines, document_id="nope"
        )
        assert result["status"] == "booked", result
        assert result["document_upload"]["deleted"] is False
        assert "not found" in result["document_upload"]["error"]
        assert [d["id"] for d in (await call_tool("list_document_uploads"))["uploads"]] == [keep["id"]]

    async def test_without_document_id_nothing_changes(self, docs_api, call_tool, lines_for):
        shop, lines, _ = lines_for()
        keep = (await upload(docs_api, make_pdf([EBON]))).json()
        result = await call_tool("purchase_receipt", store=shop, total=3.96, lines=lines)
        assert result["status"] == "booked" and "document_upload" not in result
        assert [d["id"] for d in (await call_tool("list_document_uploads"))["uploads"]] == [keep["id"]]

    async def test_lines_read_from_upload_pass_check_receipt(self, docs_api, call_tool, lines_for):
        shop, lines, _ = lines_for()
        lines += [
            {"text": "SNACK MIX", "price": 1.49, "amount": 1, "product_name": lines[0]["product_name"]},
            {"text": "PFAND 0,25 EUR", "price": 0.25, "skip": True},
        ]
        uploaded = (await upload(docs_api, make_pdf([EBON]))).json()
        doc = await call_tool("get_document_upload", id=uploaded["id"])
        for text in ("OAT DRINK", "SNACK MIX", "PFAND 0,25 EUR", "SUMME"):
            assert text in doc["text"]
        check = await call_tool("check_receipt", store=shop, total=5.70, lines=lines)
        assert check["sum"]["ok"] is True and check["ok"] is True, check
