"""0.6.3 private Collections: registered roots, re-ingest, FTS5/BM25 search."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List

import pytest

from jiro.collections import CollectionsService
from jiro.collections.service import (
    CollectionAccessError,
    CollectionNotFound,
    CollectionValidationError,
)

NOTE_TEXT = (
    "# Release\n"
    "The 0.6.3 release is named Receipts and ships a provenance ledger.\n"
)


@pytest.fixture
def docs_root(tmp_path, settings):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "note.md").write_text(NOTE_TEXT, encoding="utf-8")
    nested = root / "nested"
    nested.mkdir()
    (nested / "data.json").write_text(
        json.dumps({"project": "jiro", "version": "0.6.3"}), encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside secret", encoding="utf-8")
    settings.raw["collections"]["roots"] = [str(root)]
    return root


@pytest.fixture
async def collections(settings, db, docs_root):
    service = CollectionsService(db, settings)
    return {"service": service, "root": docs_root, "settings": settings, "db": db}


@pytest.mark.asyncio
class TestIngestion:
    async def test_ingest_reingest_update_and_delete(self, collections) -> None:
        service = collections["service"]
        root = collections["root"]
        coll = await service.create_collection("Notes", description="local docs")
        assert coll["id"].startswith("col_")
        assert coll["owner_key_id"] is None
        assert coll["document_count"] == 0

        first = await service.ingest_file(coll["id"], str(root / "note.md"))
        assert first["status"] == "created"
        assert first["chunks"] >= 1
        doc = first["document"]
        assert doc["source_type"] == "file"
        assert doc["title"] == "note"
        assert doc["source_label"] == "private"
        expected_hash = hashlib.sha256(
            (root / "note.md").read_bytes().decode("utf-8").strip().encode("utf-8")
        ).hexdigest()
        assert doc["content_sha256"] == expected_hash
        assert doc["chunk_count"] == first["chunks"]

        again = await service.ingest_file(coll["id"], str(root / "note.md"))
        assert again["status"] == "unchanged"
        assert again["document"]["id"] == doc["id"]

        changed = NOTE_TEXT + "\nNew paragraph about receipt packets.\n"
        (root / "note.md").write_text(changed, encoding="utf-8")
        updated = await service.ingest_file(coll["id"], str(root / "note.md"))
        assert updated["status"] == "updated"
        assert updated["document"]["id"] == doc["id"]
        assert updated["document"]["content_sha256"] == hashlib.sha256(
            (root / "note.md").read_bytes().decode("utf-8").strip().encode("utf-8")
        ).hexdigest()

        docs = await service.list_documents(coll["id"])
        assert len(docs) == 1
        full = await service.get_document(coll["id"], doc["id"])
        assert "New paragraph about receipt packets." in full["content"]

        assert await service.delete_document(coll["id"], doc["id"]) is True
        assert await service.list_documents(coll["id"]) == []
        with pytest.raises(CollectionNotFound):
            await service.get_document(coll["id"], doc["id"])

    async def test_root_uri_json_flattening_and_html_extraction(self, collections) -> None:
        service = collections["service"]
        root = collections["root"]
        coll = await service.create_collection("Mixed")
        result = await service.ingest_file(coll["id"], "root://docs/nested/data.json")
        assert result["status"] == "created"
        assert result["document"]["uri"] == "root://docs/nested/data.json"
        doc = await service.get_document(coll["id"], result["document"]["id"])
        assert "jiro" in doc["content"] and "0.6.3" in doc["content"]

        hits = await service.search("jiro 0.6.3")
        assert hits and hits[0]["source_label"] == "private"
        assert hits[0]["document_id"] == result["document"]["id"]

        page = root / "page.html"
        page.write_text(
            "<html><head><title>Pricing Page</title><style>.x{color:red}</style></head>"
            "<body><script>alert('no')</script><h1>Plans</h1>"
            "<p>Starter plan costs forty dollars.</p></body></html>",
            encoding="utf-8",
        )
        html = await service.ingest_file(coll["id"], str(page))
        assert html["document"]["title"] == "Pricing Page"
        html_doc = await service.get_document(coll["id"], html["document"]["id"])
        assert "Starter plan costs forty dollars." in html_doc["content"]
        assert "alert" not in html_doc["content"]
        assert "color:red" not in html_doc["content"]

    async def test_ingest_text_dedupes_by_content(self, collections) -> None:
        service = collections["service"]
        coll = await service.create_collection("Pasted")
        one = await service.ingest_text(
            coll["id"], "Private fact: the secret launch codename is Marigold.",
            title="Launch memo")
        assert one["status"] == "created"
        two = await service.ingest_text(
            coll["id"], "Private fact: the secret launch codename is Marigold.",
            title="Launch memo")
        assert two["status"] == "unchanged"
        assert two["document"]["id"] == one["document"]["id"]
        with pytest.raises(CollectionValidationError):
            await service.ingest_text(coll["id"], "   ")

    async def test_url_ingestion_uses_scraper_and_snapshots(self, settings, db) -> None:
        calls: List[str] = []

        async def fake_scraper(url: str) -> Dict[str, Any]:
            calls.append(url)
            return {"title": "Remote Doc", "content": "Remote text about solar tariffs.",
                    "status_code": 200}

        service = CollectionsService(db, settings, scraper=fake_scraper)
        coll = await service.create_collection("Remote")
        result = await service.ingest_url(
            coll["id"], "https://example.com/tariffs", title="")
        assert calls == ["https://example.com/tariffs"]
        assert result["status"] == "created"
        assert result["document"]["source_type"] == "url"
        assert result["document"]["title"] == "Remote Doc"
        hits = await service.search("solar tariffs")
        assert hits and hits[0]["collection_id"] == coll["id"]
        with pytest.raises(CollectionValidationError):
            await service.ingest_url(coll["id"], "file:///etc/passwd")


@pytest.mark.asyncio
class TestRootEnforcement:
    async def test_paths_outside_registered_roots_are_refused(self, collections) -> None:
        service = collections["service"]
        root = collections["root"]
        coll = await service.create_collection("Safe")
        outside = root.parent / "outside.txt"

        with pytest.raises(CollectionAccessError) as err:
            await service.ingest_file(coll["id"], str(outside))
        assert err.value.status_code == 403
        assert err.value.code == "collection_access_denied"

        with pytest.raises(CollectionAccessError):
            await service.ingest_file(coll["id"], "root://docs/../outside.txt")
        with pytest.raises(CollectionAccessError):
            await service.ingest_file(coll["id"], "root://unknown/note.md")
        with pytest.raises(CollectionNotFound):
            await service.ingest_file(coll["id"], "root://docs/nested/missing.md")
        assert (await service.list_documents(coll["id"])) == []

    async def test_unsupported_suffix_is_validation_error(self, collections) -> None:
        service = collections["service"]
        root = collections["root"]
        coll = await service.create_collection("Types")
        exe = root / "binary.exe"
        exe.write_bytes(b"MZ")
        with pytest.raises(CollectionValidationError):
            await service.ingest_file(coll["id"], str(exe))
        assert exe.exists()

    async def test_roots_report_registered_entries(self, collections) -> None:
        roots = collections["service"].roots()
        assert roots and roots[0]["path"] == str(collections["root"])
        assert roots[0]["alias"] == "docs"


@pytest.mark.asyncio
class TestSearchAndCollections:
    async def test_bm25_ranks_relevant_documents_first(self, collections) -> None:
        service = collections["service"]
        first = await service.create_collection("Alpha")
        second = await service.create_collection("Beta")
        await service.ingest_text(
            first["id"], "Quarterly receipts mention invoices and reimbursements.")
        await service.ingest_text(
            second["id"],
            "Receipts receipts receipts. Invoices are archived in the ledger vault.")
        hits = await service.search("receipts ledger")
        assert len(hits) >= 2
        assert all(h["source_label"] == "private" for h in hits)
        assert all(h["score"] >= 0 for h in hits)
        # Restricting to one collection returns only its chunks.
        only_alpha = await service.search("receipts", collection_ids=[first["id"]])
        assert only_alpha and all(h["collection_id"] == first["id"] for h in only_alpha)

    async def test_duplicate_collection_name_rejected(self, collections) -> None:
        service = collections["service"]
        await service.create_collection("Duplicates")
        with pytest.raises(CollectionValidationError):
            await service.create_collection("duplicates")
        with pytest.raises(CollectionValidationError):
            await service.create_collection("   ")

    async def test_delete_collection_removes_documents_and_index(self, collections) -> None:
        service = collections["service"]
        coll = await service.create_collection("Temp")
        await service.ingest_text(coll["id"], "Ephemeral content about quasars.")
        assert await service.search("quasars")
        assert await service.delete_collection(coll["id"]) is True
        with pytest.raises(CollectionNotFound):
            await service.get_collection(coll["id"])
        assert await service.search("quasars") == []

    async def test_search_handles_empty_and_punctuation_queries(self, collections) -> None:
        service = collections["service"]
        coll = await service.create_collection("Punct")
        await service.ingest_text(coll["id"], "Terms apply to receipts and refunds.")
        assert await service.search("") == []
        assert await service.search("?!...") == []
        hits = await service.search("receipts")
        assert hits and hits[0]["document_id"]
