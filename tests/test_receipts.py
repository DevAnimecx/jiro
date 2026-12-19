"""0.6.3 Receipts: claim grounding, refusals, evidence packets, ledger, audit packs."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from typing import Any, Dict, List, Optional

import pytest

from jiro.collections import CollectionsService
from jiro.receipts import (
    PACKET_DISCLAIMER,
    REFUSAL_PREFIX,
    ProvenanceLedger,
    ReceiptsNotFound,
    ReceiptsService,
    ReceiptsStore,
    ReceiptsValidationError,
    build_evidence_packet,
    compute_packet_hash,
    evaluate_claim,
    finalize_packet,
    split_claims,
    verify_audit_pack,
    verify_jsonl,
    verify_packet_hash,
)
from jiro.receipts.claims import strip_markup

WEB_SOURCES = [
    {
        "title": "Python",
        "url": "https://example.com/python",
        "snippet": "Python was created by Guido van Rossum and first released in 1991.",
        "content": (
            "Python is a language. Python was created by Guido van Rossum. "
            "It was first released in 1991."
        ),
        "scraped": True,
    },
    {
        "title": "Other",
        "url": "https://other.example/x",
        "snippet": "Python was first released in 1991.",
        "content": "",
        "scraped": False,
    },
]


class FakeAgent:
    """Offline stand-in for Agent.research + Agent._synthesize."""

    def __init__(self, *, answer: Optional[str] = None,
                 sources: Optional[List[Dict[str, Any]]] = None) -> None:
        self.answer = answer
        self.sources = WEB_SOURCES if sources is None else sources

    async def research(self, query: str, **kw: Any) -> Dict[str, Any]:
        answer = self.answer
        if answer is None:
            answer = (
                "Python was created by Guido van Rossum [1]. "
                "It was first released in 1991 [1]."
            )
        return {
            "answer": answer,
            "citations": [{"url": "https://example.com/python", "title": "Python"}],
            "search_results": [{
                "search_metadata": {
                    "engine": "brave",
                    "engine_requested": "google",
                    "skipped_engines": ["google: blocked"],
                },
                "organic_results": [{"link": "https://example.com/python"}],
            }],
            "sources_used": [dict(s) for s in self.sources],
            "reasoning_steps": [{"step": "search", "engine": "brave"}],
            "provider": "extractive-fallback",
            "model": None,
        }

    async def _synthesize(self, query: str, sources: List[Dict[str, Any]], *,
                          provider: Optional[str] = None,
                          model: Optional[str] = None,
                          used_llm_flag: Any = None) -> Any:
        if used_llm_flag is not None:
            used_llm_flag[0] = False
        lines = []
        for source in sources:
            text = (source.get("content") or source.get("snippet") or "").strip()
            lines.append(f"{text.split(chr(10))[0][:300]} [{source['index']}]")
        return " ".join(lines), "extractive-fallback", None


def _normalized_source(**overrides: Any) -> Dict[str, Any]:
    content = overrides.pop(
        "content",
        "Python is a language. Python was created by Guido van Rossum. "
        "It was first released in 1991.",
    )
    base: Dict[str, Any] = {
        "index": 1, "title": "Python", "url": "https://example.com/python",
        "label": "web", "source_type": "web", "collection_id": "",
        "document_id": "", "snippet": "Python was first released in 1991.",
        "content": content, "fetched": True, "fetched_at": 1.0,
        "engine_requested": "google", "engine_served": "brave",
        "snapshot_hash": "snap-hash-1",
    }
    base.update(overrides)
    return base


@pytest.fixture
async def receipts(settings, db):
    coll = CollectionsService(db, settings)
    store = ReceiptsStore(db)
    ledger = ProvenanceLedger(db)
    service = ReceiptsService(
        settings, agent=FakeAgent(), orchestrator=None, db=db,
        store=store, ledger=ledger, collections=coll,
    )
    return {"service": service, "store": store, "ledger": ledger,
            "collections": coll, "db": db, "settings": settings}


# ---------------------------------------------------------------- claims
class TestSplitClaims:
    def test_markdown_bold_is_removed_from_claim_text(self) -> None:
        claims = split_claims(
            "1. **Marigold launch memo** — Project Marigold is the internal codename.\n"
            "- **Second** claim here."
        )
        assert [c["text"] for c in claims] == [
            "Marigold launch memo — Project Marigold is the internal codename.",
            "Second claim here.",
        ]

    def test_citations_links_and_inline_code_are_stripped(self) -> None:
        assert strip_markup("Use `llm.api_key` with [docs](https://example.com).") == (
            "Use llm.api_key with docs."
        )
        claims = split_claims("Python was released in 1991 [1]. It is `open source`.")
        assert [c["text"] for c in claims] == [
            "Python was released in 1991.",
            "It is open source.",
        ]
        assert claims[0]["cited_indices"] == [0]


class TestEvaluateClaim:
    def test_verified_on_fetched_content_with_exact_span(self) -> None:
        result = evaluate_claim(
            {"text": "Python was first released in 1991.", "cited_indices": [0]},
            [_normalized_source()],
        )
        assert result["status"] == "verified"
        receipt = result["receipt"]
        assert receipt is not None
        assert content_span_ok(_normalized_source()["content"], receipt)
        assert receipt["snapshot_hash"] == "snap-hash-1"
        assert "snippet_only" not in (result["flags"] or [])
        assert receipt["disagreements"] == []

    def test_snippet_only_caps_at_partial(self) -> None:
        source = _normalized_source(
            content="", snippet="Python was first released in 1991.",
            fetched=False,
        )
        result = evaluate_claim(
            {"text": "Python was first released in 1991.", "cited_indices": []},
            [source],
        )
        assert result["status"] == "partial"
        assert "snippet_only" in result["flags"]
        assert result["receipt"]["fetched"] is False

    def test_weak_or_missing_match_is_unsupported(self) -> None:
        result = evaluate_claim(
            {"text": "The moon is made of titanium cheeseburgers.",
             "cited_indices": []},
            [_normalized_source()],
        )
        assert result["status"] in ("unsupported",)
        assert result["receipt"] is None
        assert result["flags"]

    def test_numeric_conflict_flags_disagreement(self) -> None:
        first = _normalized_source(
            index=1, url="https://a.example/python",
            content="Python was first released in 1991.",
            snapshot_hash="hash-a",
        )
        second = _normalized_source(
            index=2, url="https://b.example/python",
            content="Python was first released in 1989.",
            snapshot_hash="hash-b", title="Other",
        )
        result = evaluate_claim(
            {"text": "Python was first released in 1991.", "cited_indices": [0]},
            [first, second],
        )
        assert result["status"] == "partial"
        assert "conflict:numeric" in result["flags"]
        disagreements = result["receipt"]["disagreements"]
        assert disagreements and disagreements[0]["kind"] == "numeric"
        assert disagreements[0]["url"] == "https://b.example/python"

    def test_number_free_claim_is_not_contradicted_by_extra_figures(self) -> None:
        first = _normalized_source(
            index=1, url="https://a.example/py",
            content="Python was created by Guido van Rossum.",
        )
        second = _normalized_source(
            index=2, url="https://b.example/py", title="Other",
            content=("Python was created by Guido van Rossum and first released "
                     "in 1991 with 2 major branches."),
        )
        result = evaluate_claim(
            {"text": "Python was created by Guido van Rossum.",
             "cited_indices": [0]},
            [first, second],
        )
        assert result["status"] == "verified"
        assert "conflict:numeric" not in result["flags"]
        assert result["receipt"]["disagreements"] == []

    def test_negation_conflict_flags_disagreement(self) -> None:
        first = _normalized_source(
            index=1, url="https://a.example/cache",
            content="The library does not cache results.",
            snapshot_hash="hash-a",
        )
        second = _normalized_source(
            index=2, url="https://b.example/cache", title="Other",
            content="The library does cache results.",
            snapshot_hash="hash-b",
        )
        result = evaluate_claim(
            {"text": "The library does not cache results.",
             "cited_indices": [0]},
            [first, second],
        )
        assert result["status"] == "partial"
        assert "conflict:negation" in result["flags"]
        assert result["receipt"]["disagreements"][0]["kind"] == "negation"


def content_span_ok(content: str, receipt: Dict[str, Any]) -> bool:
    start, end = int(receipt["quote_start"]), int(receipt["quote_end"])
    return 0 <= start < end <= len(content) and content[start:end] == receipt["quote"]


# ---------------------------------------------------------------- packets
class TestPackets:
    def test_packet_hash_ignores_ledger_seq_and_detects_tampering(self) -> None:
        packet = finalize_packet({"schema": "jiro.receipts/v1", "answer": "A",
                                  "claims": [], "ledger_seq": None})
        original = packet["packet_hash"]
        assert verify_packet_hash(packet) is True
        packet["ledger_seq"] = 7
        assert compute_packet_hash(packet) == original
        assert verify_packet_hash(packet) is True
        packet["answer"] = "TAMPERED"
        assert verify_packet_hash(packet) is False
        assert compute_packet_hash(packet) != original

    def test_no_sources_produces_first_class_refusal(self) -> None:
        packet = build_evidence_packet(
            query="What is the airspeed velocity?", answer="It is 42 [1].",
            sources=[], engine_requested="google", engine_served="",
        )
        assert packet["status"] == "insufficient_evidence"
        assert packet["refusal"]["type"] == "insufficient_evidence"
        assert packet["refusal"]["reason"] == "no_sources"
        assert packet["answer"].startswith(REFUSAL_PREFIX)
        assert packet["refusal"]["message"].startswith(REFUSAL_PREFIX)
        assert verify_packet_hash(packet) is True
        assert packet["counts"]["claims"] == 0

    def test_unsupported_claims_produce_refusal_with_claims_recorded(self) -> None:
        packet = build_evidence_packet(
            query="Unrelated query", answer="Bananas orbit Jupiter.",
            sources=[_normalized_source()],
        )
        assert packet["status"] == "insufficient_evidence"
        assert packet["refusal"]["reason"] == "no_supported_claims"
        assert packet["claims"] and packet["claims"][0]["status"] == "unsupported"
        assert verify_packet_hash(packet) is True

    def test_evidence_packet_counts_and_receipts(self) -> None:
        sources = [_normalized_source()]
        packet = build_evidence_packet(
            query="Python", answer="Python was created by Guido van Rossum [1].",
            sources=sources, engine_requested="google", engine_served="brave",
        )
        assert packet["schema"] == "jiro.receipts/v1"
        assert packet["status"] == "verified"
        assert packet["counts"]["verified"] == 1
        claim = packet["claims"][0]
        assert claim["id"].startswith("clm_")
        assert claim["receipt"]["id"].startswith("rcpt_")
        assert claim["receipt"]["url"] == "https://example.com/python"
        assert packet["disclaimer"] == PACKET_DISCLAIMER
        assert verify_packet_hash(packet) is True


# ---------------------------------------------------------------- service
@pytest.mark.asyncio
class TestReceiptsService:
    async def test_web_ask_seals_packet_into_ledger(self, receipts) -> None:
        service = receipts["service"]
        packet = await service.ask("When was Python first released?", scope="web")
        assert packet["status"] == "verified"
        assert packet["scope"] == "web"
        assert packet["engine_requested"] == "google"
        assert packet["engine_served"] == "brave"
        assert packet["skipped_reasons"] == ["google: blocked"]
        assert packet["ledger_seq"] >= 1
        assert packet["id"].startswith("pkt_")
        assert verify_packet_hash(packet) is True
        for claim in packet["claims"]:
            assert claim["status"] == "verified"
            receipt = claim["receipt"]
            snapshot = await receipts["store"].get_snapshot(receipt["snapshot_hash"])
            assert snapshot is not None
            assert content_span_ok(snapshot["content"], receipt)

        stored = await receipts["store"].get_packet(packet["id"])
        assert stored is not None
        assert stored["packet_hash"] == packet["packet_hash"]

        entries = await receipts["ledger"].list_entries(packet_id=packet["id"])
        ask_entries = [e for e in entries if e["event_type"] == "ask"]
        assert len(ask_entries) == 1
        assert ask_entries[0]["details"]["packet_hash"] == packet["packet_hash"]
        assert ask_entries[0]["details"]["status"] == packet["status"]

    async def test_verify_packet_claim_and_free_claim(self, receipts) -> None:
        service = receipts["service"]
        packet = await service.ask("When was Python first released?", scope="web")

        whole = await service.verify(packet_id=packet["id"])
        assert whole["status"] == "verified"
        assert whole["packet_hash_valid"] is True
        assert whole["counts"]["verified"] == len(packet["claims"])
        assert whole["counts"]["unsupported"] == 0
        assert whole["ledger_seq"] > packet["ledger_seq"]

        claim_id = packet["claims"][0]["id"]
        one = await service.verify(packet_id=packet["id"], claim_id=claim_id)
        assert one["claim_id"] == claim_id
        assert one["status"] == "verified"
        assert one["quote_valid"] is True
        assert one["packet_hash_valid"] is True
        assert one["receipt"]["quote"]

        free = await service.verify(
            claim="Python was created by Guido van Rossum.", scope="web")
        assert free["status"] == "verified"
        assert free["receipt"] is not None
        assert free["refusal"] is None
        assert free["sources_checked"] >= 1

        bogus = await service.verify(
            claim="The moon is made of titanium cheeseburgers.", scope="web")
        assert bogus["status"] == "unsupported"
        assert bogus["receipt"] is None
        assert bogus["refusal"]["type"] == "insufficient_evidence"

    async def test_verify_unknown_packet_and_validation(self, receipts) -> None:
        service = receipts["service"]
        with pytest.raises(ReceiptsNotFound):
            await service.verify(packet_id="pkt_missing")
        with pytest.raises(ReceiptsNotFound):
            await service.verify(packet_id="pkt_missing", claim_id="0")
        with pytest.raises(ReceiptsValidationError):
            await service.verify()
        with pytest.raises(ReceiptsValidationError):
            await service.ask("   ")
        with pytest.raises(ReceiptsValidationError):
            await service.ask("q", scope="invalid")
        with pytest.raises(ReceiptsValidationError):
            await service.ask("q", max_sources=99)

    async def test_refusal_when_answer_cannot_be_grounded(self, settings, db) -> None:
        service = ReceiptsService(
            settings,
            agent=FakeAgent(answer="Bananas orbit Jupiter."),
            orchestrator=None, db=db, store=ReceiptsStore(db),
            ledger=ProvenanceLedger(db), collections=CollectionsService(db, settings),
        )
        packet = await service.ask("When was Python first released?", scope="web")
        assert packet["status"] == "insufficient_evidence"
        assert packet["refusal"]["reason"] == "no_supported_claims"
        assert packet["answer"].startswith(REFUSAL_PREFIX)
        # A refusal is still a stored, hash-sealed, ledger-recorded packet.
        verified = await service.verify(packet_id=packet["id"])
        assert verified["status"] == "insufficient_evidence"
        assert verified["packet_hash_valid"] is True
        assert verified["counts"]["unsupported"] == packet["counts"]["claims"]

    async def test_conflicting_web_sources_mark_packet_contradicted(self, settings, db) -> None:
        agent = FakeAgent(
            answer="Python was first released in 1991.",
            sources=[
                {"title": "A", "url": "https://a.example/py",
                 "snippet": "Python was first released in 1991.",
                 "content": "Python was first released in 1991.", "scraped": True},
                {"title": "B", "url": "https://b.example/py",
                 "snippet": "Python was first released in 1989.",
                 "content": "Python was first released in 1989.", "scraped": True},
            ],
        )
        service = ReceiptsService(
            settings, agent=agent, orchestrator=None, db=db,
            store=ReceiptsStore(db), ledger=ProvenanceLedger(db),
            collections=CollectionsService(db, settings),
        )
        packet = await service.ask("When was Python first released?", scope="web")
        assert packet["has_disagreements"] is True
        assert packet["status"] == "contradicted"
        assert packet["claims"][0]["receipt"]["disagreements"]

    async def test_collection_scope_answers_with_private_receipts(self, receipts) -> None:
        service = receipts["service"]
        coll = await receipts["collections"].create_collection("Notes")
        await receipts["collections"].ingest_text(
            coll["id"],
            "Private fact: the secret launch codename is Marigold.",
            title="Launch memo",
        )
        packet = await service.ask(
            "What is the secret launch codename?", scope="collection")
        assert packet["status"] == "verified"
        assert packet["scope"] == "collection"
        assert packet["engine_requested"] == "collection"
        assert packet["engine_served"] == "sqlite-fts5"
        receipt = packet["claims"][0]["receipt"]
        assert receipt["source_label"] == "private"
        assert receipt["source_type"] == "collection"
        assert receipt["collection_id"] == coll["id"]
        assert receipt["document_id"]
        snapshot = await receipts["store"].get_snapshot(receipt["snapshot_hash"])
        assert snapshot is not None
        assert "Marigold" in snapshot["content"]
        assert content_span_ok(snapshot["content"], receipt)

        entries = await receipts["ledger"].list_entries(packet_id=packet["id"])
        ask = [e for e in entries if e["event_type"] == "ask"][0]
        assert ask["collection_ids"] == [coll["id"]]
        assert ask["document_ids"] == [receipt["document_id"]]

        verified = await service.verify(packet_id=packet["id"])
        assert verified["status"] == "verified"
        assert verified["packet_hash_valid"] is True

    async def test_collection_scope_refuses_when_nothing_matches(self, receipts) -> None:
        packet = await receipts["service"].ask(
            "zzzznonexistenttopic", scope="collection")
        assert packet["status"] == "insufficient_evidence"
        assert packet["refusal"]["reason"] == "no_collection_sources"

    async def test_both_scope_combines_private_and_web(self, receipts) -> None:
        coll = await receipts["collections"].create_collection("Notes")
        await receipts["collections"].ingest_text(
            coll["id"], "Private fact: the secret launch codename is Marigold.")
        packet = await receipts["service"].ask(
            "secret launch codename Marigold Python", scope="both", max_sources=5)
        assert packet["scope"] == "both"
        labels = {s["label"] for s in packet["sources"]}
        assert "private" in labels and "web" in labels
        assert packet["status"] in ("verified", "partial")

    async def test_verify_free_claim_against_collection(self, receipts) -> None:
        coll = await receipts["collections"].create_collection("Notes")
        await receipts["collections"].ingest_text(
            coll["id"],
            "Private fact: the secret launch codename is Marigold.")
        result = await receipts["service"].verify(
            claim="The secret launch codename is Marigold.",
            scope="collection", collection_ids=[coll["id"]],
        )
        assert result["status"] == "verified"
        assert result["receipt"]["source_label"] == "private"
        assert result["receipt"]["collection_id"] == coll["id"]


# ---------------------------------------------------------------- ledger
@pytest.mark.asyncio
class TestLedgerAndAuditPacks:
    async def test_ledger_chain_records_events_and_refuses_mutation(self, receipts) -> None:
        ledger = receipts["ledger"]
        db = receipts["db"]
        service = receipts["service"]
        await service.ask("When was Python first released?", scope="web")
        await service.verify(claim="Python was created by Guido van Rossum.", scope="web")

        chain = await ledger.verify_chain()
        assert chain["valid"] is True
        assert chain["entries"] == 2
        assert chain["head"]

        entries = await ledger.list_entries(limit=10)
        assert [e["event_type"] for e in reversed(entries)] == ["ask", "verify"]
        assert entries[0]["seq"] == 2 and entries[1]["seq"] == 1
        assert entries[0]["prev_hash"] == entries[1]["entry_hash"]

        exported = await ledger.export_jsonl()
        report = verify_jsonl(exported)
        assert report["valid"] is True
        assert report["entries"] == 2
        assert report["head"] == chain["head"]

        tampered_line = exported.splitlines()[0].replace(
            "When was Python first released?", "Tampered query", 1)
        tampered = verify_jsonl(tampered_line + "\n" + "\n".join(exported.splitlines()[1:]))
        assert tampered["valid"] is False
        assert tampered["first_broken_seq"] == 1

        with pytest.raises(Exception):
            await db.execute(
                "UPDATE retrieval_ledger SET query = 'mutated' WHERE seq = 1")
        with pytest.raises(Exception):
            await db.execute("DELETE FROM retrieval_ledger WHERE seq = 1")
        assert (await ledger.verify_chain())["valid"] is True

    async def test_audit_pack_roundtrip_and_single_bundle(self, receipts) -> None:
        service = receipts["service"]
        ledger = receipts["ledger"]
        store = receipts["store"]
        packet = await service.ask("When was Python first released?", scope="web")

        full = await ledger.build_audit_pack(
            store, version="0.6.3", settings=receipts["settings"])
        report = verify_audit_pack(full)
        assert report["valid"] is True, report["errors"]
        assert report["packets"] == 1
        assert report["ledger"]["valid"] is True
        assert report["ledger"]["entries"] == 1
        with zipfile.ZipFile(io.BytesIO(full)) as zf:
            names = set(zf.namelist())
            assert {"manifest.json", "ledger.jsonl", "ledger_a12.json",
                    "verification_report.json", "methodology.md", "version.json",
                    "config.redacted.json"} <= names
            assert f"packets/{packet['id']}.json" in names
            digest = packet["claims"][0]["receipt"]["snapshot_hash"]
            assert f"snapshots/{digest}.json" in names
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["schema"] == "jiro.audit-pack/v1"
            assert manifest["ledger_entries"] == 1
            assert manifest["packets"] == 1
            version = json.loads(zf.read("version.json").decode("utf-8"))
            assert version["jiro_version"] == "0.6.3"
            a12 = json.loads(zf.read("ledger_a12.json").decode("utf-8"))
            assert a12

        bundle = await service.build_bundle(packet["id"])
        bundle_report = verify_audit_pack(bundle)
        assert bundle_report["valid"] is True, bundle_report["errors"]
        assert bundle_report["packets"] == 1
        with zipfile.ZipFile(io.BytesIO(bundle)) as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert any(n.startswith("packets/") for n in zf.namelist())
            # Only snapshots referenced by this packet are bundled.
            referenced = set()
            for src in packet.get("sources") or []:
                if src.get("snapshot_hash"):
                    referenced.add(src["snapshot_hash"])
            for claim in packet.get("claims") or []:
                h = (claim.get("receipt") or {}).get("snapshot_hash")
                if h:
                    referenced.add(h)
            assert manifest["snapshots"] == len(referenced)

    async def test_tampering_with_audit_pack_is_detected(self, receipts) -> None:
        packet = await receipts["service"].ask(
            "When was Python first released?", scope="web")
        pack = await receipts["ledger"].build_audit_pack(
            receipts["store"], version="0.6.3")
        packet_name = f"packets/{packet['id']}.json"

        with zipfile.ZipFile(io.BytesIO(pack)) as zf:
            packet_data = zf.read(packet_name).decode("utf-8")

        # 1) Modified bytes without a manifest update → hash mismatch.
        mutated = _rewrite_pack(pack, packet_name,
                                packet_data.replace("Guido", "Nobody").encode("utf-8"))
        report = verify_audit_pack(mutated)
        assert report["valid"] is False
        assert any("hash mismatch" in e for e in report["errors"])

        # 2) Extra unlisted file → rejected.
        extra = _rewrite_pack(pack, "notes.txt", b"unexpected")
        extra_report = verify_audit_pack(extra)
        assert extra_report["valid"] is False
        assert any("unlisted file: notes.txt" in e for e in extra_report["errors"])

        # 3) Modified ledger entry with manifest re-signed → chain check fails.
        with zipfile.ZipFile(io.BytesIO(pack)) as zf:
            ledger_text = zf.read("ledger.jsonl").decode("utf-8")
        lines = ledger_text.splitlines()
        entry = json.loads(lines[0])
        entry["query"] = "tampered"
        lines[0] = json.dumps(entry, ensure_ascii=False, sort_keys=True,
                              separators=(",", ":"))
        ledger_pack = _rewrite_pack(
            pack, "ledger.jsonl", ("\n".join(lines) + "\n").encode("utf-8"),
            update_manifest=True,
        )
        ledger_report = verify_audit_pack(ledger_pack)
        assert ledger_report["valid"] is False
        assert ledger_report["ledger"]["valid"] is False
        assert any(e.startswith("ledger:") or "ledger head" in e
                   for e in ledger_report["errors"])

        # 4) Garbage bytes never verify.
        assert verify_audit_pack(b"not a zip").get("valid") is False

    async def test_single_packet_audit_pack_only_contains_that_packet(self, receipts) -> None:
        service = receipts["service"]
        first = await service.ask("When was Python first released?", scope="web")
        await service.ask("Python was created by Guido van Rossum.", scope="web")
        pack = await receipts["ledger"].build_audit_pack(
            receipts["store"], version="0.6.3", only_packet_id=first["id"])
        report = verify_audit_pack(pack)
        assert report["valid"] is True, report["errors"]
        assert report["packets"] == 1
        assert report["ledger"]["entries"] == 2
        with zipfile.ZipFile(io.BytesIO(pack)) as zf:
            packet_files = [n for n in zf.namelist() if n.startswith("packets/")]
            assert packet_files == [f"packets/{first['id']}.json"]


def _rewrite_pack(pack: bytes, name: str, data: bytes, *,
                  update_manifest: bool = False) -> bytes:
    with zipfile.ZipFile(io.BytesIO(pack)) as zf:
        items = {n: zf.read(n) for n in zf.namelist()}
    items[name] = data
    if update_manifest and "manifest.json" in items:
        manifest = json.loads(items["manifest.json"].decode("utf-8"))
        manifest.setdefault("files", {})[name] = hashlib.sha256(data).hexdigest()
        items["manifest.json"] = json.dumps(
            manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item_name, payload in items.items():
            zf.writestr(item_name, payload)
    return out.getvalue()
