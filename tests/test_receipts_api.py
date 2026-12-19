"""0.6.3 REST + Workbench smoke: receipts, collections, provenance, CSP surface."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from jiro.receipts import verify_audit_pack, verify_jsonl
from jiro.server import create_app
from tests.test_receipts import FakeAgent


@pytest.fixture
def api(tmp_path, settings):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "note.md").write_text(
        "The secret launch codename is Marigold and the build ships in 2026.",
        encoding="utf-8")
    settings.raw["collections"]["roots"] = [str(root)]
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.receipts.agent = FakeAgent()
        yield SimpleNamespace(client=client, app=app, settings=settings,
                              root=root, tmp=tmp_path)


class TestWorkbenchSurface:
    def test_workbench_html_is_self_contained_and_strict_csp(self, api) -> None:
        client = api.client
        response = client.get("/workbench")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["content-security-policy"] == "default-src 'self'"
        html = response.text
        assert "Jiro Workbench" in html
        assert "/workbench/static/app.css" in html
        assert "/workbench/static/app.js" in html
        # No remote assets and no inline script/style/event handlers.
        # (Placeholders like https://… are plain text, not loaded assets.)
        assert re.search(r'(?:src|href)\s*=\s*["\']https?://', html, re.I) is None
        assert "url(http" not in html.lower()
        assert "//cdn" not in html
        assert re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.I) is None
        assert re.search(r"<style\b", html, re.I) is None
        assert "style=" not in html
        assert "onclick=" not in html.lower()
        for marker in ("data-view=\"ask\"", "data-view=\"search\"",
                       "data-view=\"collections\"", "data-view=\"provenance\"",
                       "data-view=\"engines\""):
            assert marker in html

    def test_static_assets_are_same_origin_whitelist(self, api) -> None:
        client = api.client
        css = client.get("/workbench/static/app.css")
        assert css.status_code == 200
        assert css.headers["content-type"].startswith("text/css")
        assert len(css.text) > 5000
        js = client.get("/workbench/static/app.js")
        assert js.status_code == 200
        assert js.headers["content-type"].startswith("text/javascript")
        assert len(js.text) > 5000
        assert "innerHTML" not in js.text
        for path in ("/workbench/static/nope.js", "/workbench/static/../api.py",
                     "/workbench/static/..%2Fapi.py"):
            nope = client.get(path)
            assert nope.status_code == 404


class TestReceiptsEndpoints:
    def test_full_ask_verify_collections_provenance_flow(self, api) -> None:
        client = api.client

        # --- collections ----------------------------------------------------
        created = client.post("/collections", json={
            "name": "Notes", "description": "local docs"})
        assert created.status_code in (200, 201), created.text
        coll_id = created.json()["id"]

        text_ingest = client.post(f"/collections/{coll_id}/documents", json={
            "text": "Private fact: the secret launch codename is Marigold.",
            "title": "Launch memo",
        })
        assert text_ingest.status_code in (200, 201), text_ingest.text
        assert text_ingest.json()["status"] == "created"
        doc_id = text_ingest.json()["document"]["id"]

        file_ingest = client.post(f"/collections/{coll_id}/documents", json={
            "path": str(api.root / "note.md")})
        assert file_ingest.status_code in (200, 201), file_ingest.text
        assert file_ingest.json()["document"]["source_type"] == "file"
        again = client.post(f"/collections/{coll_id}/documents", json={
            "path": str(api.root / "note.md")})
        assert again.json()["status"] == "unchanged"

        docs = client.get(f"/collections/{coll_id}/documents").json()
        assert docs["count"] == 2
        one_doc = client.get(f"/collections/{coll_id}/documents/{doc_id}").json()
        assert "Marigold" in one_doc["content"]
        assert one_doc["source_label"] == "private"

        listing = client.get("/collections").json()
        assert listing["count"] == 1
        assert listing["collections"][0]["document_count"] == 2
        roots = client.get("/collections/roots").json()["roots"]
        assert roots and roots[0]["path"] == str(api.root)

        search = client.post("/collections/search", json={
            "query": "Marigold", "collection_ids": [coll_id]})
        assert search.status_code == 200, search.text
        hits = search.json()
        assert hits["count"] >= 1
        assert hits["results"][0]["source_label"] == "private"
        assert "Marigold" in hits["results"][0]["snippet"]
        assert hits["ledger_seq"] is not None

        # --- verified ask (web) --------------------------------------------
        asked = client.post("/ask", json={
            "query": "When was Python first released?", "scope": "web"})
        assert asked.status_code == 200, asked.text
        packet = asked.json()
        assert packet["schema"] == "jiro.receipts/v1"
        assert packet["status"] == "verified"
        assert packet["engine_requested"] == "google"
        assert packet["engine_served"] == "brave"
        assert packet["ledger_seq"] >= 1
        assert packet["refusal"] is None
        claim = packet["claims"][0]
        assert claim["receipt"]["snapshot_hash"]

        # --- verified ask (collection) -------------------------------------
        private_ask = client.post("/ask", json={
            "query": "What is the secret launch codename?",
            "scope": "collection", "collection_ids": [coll_id]})
        assert private_ask.status_code == 200, private_ask.text
        private_packet = private_ask.json()
        assert private_packet["status"] == "verified"
        assert private_packet["claims"][0]["receipt"]["source_label"] == "private"

        # --- refusal --------------------------------------------------------
        refused = client.post("/ask", json={
            "query": "zzzznonexistenttopic", "scope": "collection"})
        assert refused.status_code == 200, refused.text
        refused_body = refused.json()
        assert refused_body["status"] == "insufficient_evidence"
        assert refused_body["refusal"]["reason"] == "no_collection_sources"
        assert refused_body["refusal"]["type"] == "insufficient_evidence"

        # --- verify endpoint -------------------------------------------------
        whole = client.post("/verify", json={"packet_id": packet["id"]})
        assert whole.status_code == 200, whole.text
        assert whole.json()["status"] == "verified"
        assert whole.json()["packet_hash_valid"] is True
        one = client.post("/verify", json={
            "packet_id": packet["id"], "claim_id": claim["id"]})
        assert one.json()["status"] == "verified"
        assert one.json()["quote_valid"] is True
        free = client.post("/verify", json={
            "claim": "Python was created by Guido van Rossum.", "scope": "web"})
        assert free.json()["status"] == "verified"
        assert free.json()["receipt"]["quote"]

        # --- receipts store ---------------------------------------------------
        recent = client.get("/receipts").json()
        assert recent["count"] >= 3
        assert recent["schema"] == "jiro.receipts/v1"
        fetched = client.get(f"/receipts/{packet['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["packet_hash"] == packet["packet_hash"]
        reverify = client.post(f"/receipts/{packet['id']}/verify")
        assert reverify.status_code == 200
        assert reverify.json()["status"] == "verified"
        bundle = client.get(f"/receipts/{packet['id']}/bundle")
        assert bundle.status_code == 200
        assert bundle.headers["content-type"] == "application/zip"
        bundle_report = verify_audit_pack(bundle.content)
        assert bundle_report["valid"] is True, bundle_report["errors"]
        assert bundle_report["packets"] == 1

        # --- provenance -------------------------------------------------------
        summary = client.get("/provenance/summary").json()
        assert summary["schema"] == "jiro.receipts/v1"
        assert summary["chain"]["valid"] is True
        assert summary["ledger_entries"] >= 4
        assert summary["collections"] == 1
        assert summary["packets"] == recent["count"]

        chain = client.get("/provenance/verify").json()
        assert chain["valid"] is True
        assert chain["entries"] == summary["ledger_entries"]

        ledger = client.get("/provenance/ledger").json()
        assert ledger["count"] >= 4
        assert ledger["total"] == summary["ledger_entries"]
        assert ledger["entries"][0]["seq"] == ledger["total"]
        event_types = {e["event_type"] for e in ledger["entries"]}
        assert {"ask", "verify", "collection_ingest", "collection_search"} <= event_types

        jsonl = client.get("/provenance/export", params={"format": "jsonl"})
        assert jsonl.status_code == 200
        assert jsonl.headers["content-type"].startswith("application/x-ndjson")
        report = verify_jsonl(jsonl.text)
        assert report["valid"] is True
        assert report["entries"] == summary["ledger_entries"]

        a12 = client.get("/provenance/export", params={"format": "a12"})
        assert a12.status_code == 200
        assert a12.json()

        pack = client.get("/provenance/audit-pack")
        assert pack.status_code == 200
        assert pack.headers["content-type"] == "application/zip"
        pack_report = verify_audit_pack(pack.content)
        assert pack_report["valid"] is True, pack_report["errors"]
        assert pack_report["packets"] == recent["count"]

        # --- deleting a document ---------------------------------------------
        deleted = client.delete(
            f"/collections/{coll_id}/documents/{doc_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        remaining = client.get(f"/collections/{coll_id}/documents").json()
        assert remaining["count"] == 1

    def test_validation_and_access_errors(self, api) -> None:
        client = api.client
        coll_id = client.post("/collections", json={"name": "Guarded"}).json()["id"]

        empty_query = client.post("/ask", json={"query": "   "})
        assert empty_query.status_code == 422
        assert empty_query.json()["error_code"] == "validation_error"

        missing = client.post("/verify", json={})
        assert missing.status_code == 422
        assert missing.json()["error_code"] == "validation_error"

        bad_scope = client.post("/ask", json={"query": "q", "scope": "everything"})
        assert bad_scope.status_code == 422

        no_packet = client.post("/verify", json={"packet_id": "pkt_missing"})
        assert no_packet.status_code == 404
        assert no_packet.json()["error_code"] == "not_found"

        outside = api.tmp / "outside.txt"
        outside.write_text("outside secret", encoding="utf-8")
        blocked = client.post(f"/collections/{coll_id}/documents",
                              json={"path": str(outside)})
        assert blocked.status_code == 403
        assert blocked.json()["error_code"] == "collection_access_denied"

        both = client.post(f"/collections/{coll_id}/documents",
                           json={"text": "x", "path": str(api.root / "note.md")})
        assert both.status_code == 422

        duplicate = client.post("/collections", json={"name": "guarded"})
        assert duplicate.status_code == 422
        assert duplicate.json()["error_code"] == "validation_error"

        missing_coll = client.post("/collections/search", json={
            "query": "x", "collection_ids": ["col_missing"]})
        assert missing_coll.status_code == 404

        bad_export = client.get("/provenance/export", params={"format": "xml"})
        assert bad_export.status_code == 422
        assert bad_export.json()["error_code"] == "validation_error"


class TestOwnershipIsolation:
    def test_keys_are_isolated_across_collections_and_packets(self, tmp_path) -> None:
        from jiro.config import Settings

        settings = Settings.load()
        settings.raw["db"]["path"] = str(tmp_path / "ownership.db")
        settings.raw["cache"]["type"] = "sqlite"
        settings.raw["auth"]["enabled"] = True
        settings.raw["auth"]["jwt_secret"] = "x" * 40
        settings.raw["collections"]["roots"] = [str(tmp_path)]
        app = create_app(settings)
        with TestClient(app) as client:
            app.state.receipts.agent = FakeAgent()
            alice = client.portal.call(app.state.auth.create_key, "alice")
            bob = client.portal.call(app.state.auth.create_key, "bob")
            alice_key = alice["api_key"]
            bob_key = bob["api_key"]
            ha = {"X-API-Key": alice_key}
            hb = {"X-API-Key": bob_key}

            # Unauthenticated requests are rejected when auth is enabled.
            assert client.get("/collections").status_code == 401

            created = client.post("/collections", json={"name": "Alice Notes"},
                                  headers=ha)
            assert created.status_code in (200, 201), created.text
            coll_id = created.json()["id"]
            assert created.json()["owner_key_id"] == alice["id"]
            assert client.get("/collections", headers=hb).json()["count"] == 0
            assert client.get(f"/collections/{coll_id}", headers=hb).status_code == 404
            assert client.delete(f"/collections/{coll_id}", headers=hb).status_code == 404
            assert client.get(f"/collections/{coll_id}/documents",
                              headers=hb).status_code == 404
            blocked = client.post("/collections/search", json={
                "query": "x", "collection_ids": [coll_id]}, headers=hb)
            assert blocked.status_code == 404
            assert client.post("/collections/search", json={"query": "x"},
                               headers=hb).json()["results"] == []

            asked = client.post("/ask", json={
                "query": "When was Python first released?", "scope": "web"},
                headers=ha)
            assert asked.status_code == 200, asked.text
            packet_id = asked.json()["id"]

            assert client.get(f"/receipts/{packet_id}", headers=hb).status_code == 404
            assert client.post(f"/receipts/{packet_id}/verify",
                               headers=hb).status_code == 404
            assert client.get(f"/receipts/{packet_id}/bundle",
                              headers=hb).status_code == 404
            assert client.get("/receipts", headers=hb).json()["count"] == 0
            alice_packets = client.get("/receipts", headers=ha).json()
            assert alice_packets["count"] == 1
            assert alice_packets["packets"][0]["id"] == packet_id
            assert client.get(f"/receipts/{packet_id}", headers=ha).status_code == 200
            own_verify = client.post(f"/receipts/{packet_id}/verify", headers=ha)
            assert own_verify.status_code == 200
            assert own_verify.json()["status"] == "verified"
            # Bob sees only his own zero collections in the summary.
            summary = client.get("/provenance/summary", headers=hb).json()
            assert summary["collections"] == 0
