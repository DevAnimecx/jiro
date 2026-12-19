"""Receipts Engine: verified answers, claim verification and evidence packs."""

from __future__ import annotations

import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from jiro import __version__
from jiro.errors import JiroError

from .claims import evaluate_claim
from .ledger import ProvenanceLedger
from .packet import (
    build_evidence_packet,
    build_refusal_packet,
    finalize_packet,
    verify_packet_hash,
)
from .store import ReceiptsStore
from .util import (
    PACKET_DISCLAIMER,
    RECEIPTS_SCHEMA,
    REFUSAL_PREFIX,
    sha256_text,
    unique_preserving,
)


class ReceiptsError(JiroError):
    code = "receipts_error"
    status_code = 400


class ReceiptsNotFound(ReceiptsError):
    code = "not_found"
    status_code = 404


class ReceiptsValidationError(ReceiptsError):
    code = "validation_error"
    status_code = 422


class ReceiptsService:
    """High-level verified-answer service shared by REST, CLI, MCP and Workbench.

    Web answers reuse :class:`jiro.ai.agent.Agent` (search → scrape → synthesize);
    collection answers reuse the FTS5 service and the agent's synthesizer. Every
    answer is converted into an evidence packet, hashed, and appended to the
    provenance ledger.
    """

    def __init__(self, settings: Any, *, agent: Any, orchestrator: Any,
                 db: Any, store: ReceiptsStore, ledger: ProvenanceLedger,
                 collections: Any) -> None:
        self.settings = settings
        self.agent = agent
        self.orchestrator = orchestrator
        self.db = db
        self.store = store
        self.ledger = ledger
        self.collections = collections
        cfg = getattr(settings, "receipts", None) or {}
        self.default_scope = str(cfg.get("default_scope") or "web")
        self.retention = str(cfg.get("ledger_retention") or "indefinite")
        self.max_claims = int(cfg.get("max_claims") or 60)

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _normalize_scope(scope: Optional[str]) -> str:
        value = (scope or "web").strip().lower()
        aliases = {"collections": "collection", "private": "collection"}
        value = aliases.get(value, value)
        if value not in ("web", "collection", "both"):
            raise ReceiptsValidationError(
                "scope must be one of: web, collection, both")
        return value

    @staticmethod
    def _engine_meta(result: Dict[str, Any]) -> Dict[str, Any]:
        search_results = result.get("search_results") or []
        requested = ""
        served = ""
        skipped: List[Any] = []
        url_engine: Dict[str, str] = {}
        for sr in search_results:
            md = sr.get("search_metadata") or {}
            if not requested:
                requested = str(
                    md.get("engine_requested") or md.get("requested_engine") or "")
            engine = str(md.get("engine") or md.get("engine_served") or "")
            if engine and not served:
                served = engine
            skipped.extend(md.get("skipped_engines") or [])
            for item in sr.get("organic_results") or []:
                link = item.get("link") or item.get("url")
                if link and engine:
                    url_engine.setdefault(str(link), engine)
        if not served:
            for step in result.get("reasoning_steps") or []:
                if isinstance(step, dict) and step.get("step") == "search" and step.get("engine"):
                    served = str(step["engine"])
                    break
        if not requested and search_results:
            requested = "auto"
        return {"requested": requested, "served": served, "skipped": skipped,
                "url_engine": url_engine}

    async def _normalize_web_sources(self, result: Dict[str, Any]) -> Tuple[
            List[Dict[str, Any]], Dict[str, Any]]:
        meta = self._engine_meta(result)
        raw_sources = list(result.get("sources_used") or [])
        if not raw_sources:
            for cit in result.get("citations") or []:
                if isinstance(cit, dict) and (cit.get("url") or cit.get("link")):
                    raw_sources.append({
                        "title": cit.get("title") or cit.get("url") or "",
                        "url": cit.get("url") or cit.get("link") or "",
                        "snippet": cit.get("snippet") or "",
                        "content": "",
                        "scraped": False,
                    })
        fetched_at = time.time()
        sources: List[Dict[str, Any]] = []
        for idx, raw in enumerate(raw_sources, start=1):
            url = str(raw.get("url") or "")
            title = str(raw.get("title") or url)
            snippet = str(raw.get("snippet") or "")
            content = str(raw.get("content") or "")
            fetched = bool(raw.get("scraped")) and bool(content.strip())
            snapshot_text = content.strip() if fetched else (snippet or content).strip()
            digest = sha256_text(snapshot_text) if snapshot_text else ""
            engine_served = meta["url_engine"].get(url) or meta["served"]
            if digest:
                await self.store.save_snapshot({
                    "hash": digest, "url": url, "title": title, "fetched": fetched,
                    "fetched_at": fetched_at,
                    "engine_requested": meta["requested"] or "auto",
                    "engine_served": engine_served,
                    "content": snapshot_text,
                    "meta": {"field": "content" if fetched else "snippet"},
                })
            sources.append({
                "index": idx, "title": title, "url": url, "label": "web",
                "source_type": "web", "collection_id": "", "document_id": "",
                "snippet": snippet, "content": content, "fetched": fetched,
                "fetched_at": fetched_at,
                "engine_requested": meta["requested"] or "auto",
                "engine_served": engine_served,
                "snapshot_hash": digest,
            })
        return sources, meta

    async def _collection_sources(self, query: str,
                                  collection_ids: Optional[List[str]],
                                  *, limit: int = 8) -> List[Dict[str, Any]]:
        if self.collections is None:
            return []
        hits = await self.collections.search(
            query, collection_ids=collection_ids, limit=max(limit * 2, 10))
        sources: List[Dict[str, Any]] = []
        seen_docs: set = set()
        for hit in hits:
            key = (hit.get("collection_id"), hit.get("document_id"))
            if key in seen_docs:
                continue
            seen_docs.add(key)
            if len(sources) >= limit:
                break
            try:
                doc = await self.collections.get_document(
                    hit["collection_id"], hit["document_id"])
            except Exception:
                continue
            content = str(doc.get("content") or "")
            if not content.strip():
                continue
            digest = str(doc.get("content_sha256") or sha256_text(content))
            await self.store.save_snapshot({
                "hash": digest, "url": doc.get("uri", ""),
                "title": doc.get("title") or doc.get("uri", ""),
                "fetched": True,
                "fetched_at": doc.get("fetched_at") or time.time(),
                "engine_requested": "collection",
                "engine_served": "sqlite-fts5",
                "content": content,
                "meta": {"collection_id": doc.get("collection_id", ""),
                         "document_id": doc.get("id", ""), "field": "document"},
            })
            sources.append({
                "index": len(sources) + 1,
                "title": doc.get("title") or doc.get("uri", ""),
                "url": doc.get("uri", ""),
                "label": "private",
                "source_type": "collection",
                "collection_id": doc.get("collection_id", ""),
                "document_id": doc.get("id", ""),
                "snippet": str(hit.get("snippet") or hit.get("text") or "")[:600],
                "content": content,
                "fetched": True,
                "fetched_at": doc.get("fetched_at") or time.time(),
                "engine_requested": "collection",
                "engine_served": "sqlite-fts5",
                "snapshot_hash": digest,
            })
        return sources

    @staticmethod
    def _reindex(sources: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for idx, src in enumerate(sources, start=1):
            item = dict(src)
            item["index"] = idx
            out.append(item)
        return out

    async def _synthesize(self, query: str, sources: List[Dict[str, Any]], *,
                          provider: Optional[str] = None,
                          model: Optional[str] = None) -> Tuple[str, str, Optional[str]]:
        if hasattr(self.agent, "_synthesize"):
            answer, provider_used, model_used = await self.agent._synthesize(
                query, sources, provider=provider, model=model,
                used_llm_flag=[False],
            )
            return answer, provider_used, model_used
        from jiro.ai.llm import LLM

        return LLM.synthesize_without_llm(query, sources), "extractive-fallback", None

    async def _append_packet_ledger(
        self, packet: Dict[str, Any], *, principal: str,
        event_type: str = "ask", details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        sources = packet.get("sources") or []
        receipts = [c.get("receipt") for c in packet.get("claims") or []
                    if c.get("receipt")]
        urls = unique_preserving(
            [str(s.get("url") or "") for s in sources]
            + [str(r.get("url") or "") for r in receipts])
        snapshot_hashes = unique_preserving(
            [str(s.get("snapshot_hash") or "") for s in sources]
            + [str(r.get("snapshot_hash") or "") for r in receipts])
        document_ids = unique_preserving(
            [str(s.get("document_id") or "") for s in sources
             if s.get("source_type") == "collection"])
        collection_ids = unique_preserving(
            [str(s.get("collection_id") or "") for s in sources
             if s.get("source_type") == "collection"])
        quote_spans = [
            {
                "claim_id": c.get("id", ""),
                "url": r.get("url", ""),
                "snapshot_hash": r.get("snapshot_hash", ""),
                "quote_start": r.get("quote_start", 0),
                "quote_end": r.get("quote_end", 0),
            }
            for c in packet.get("claims") or []
            if (r := c.get("receipt"))
        ]
        model_version = "/".join(x for x in [packet.get("provider") or "",
                                             packet.get("model") or ""] if x)
        ledger_details = {
            "status": packet.get("status", ""),
            "claims": packet.get("counts", {}),
            "packet_hash": packet.get("packet_hash", ""),
            "provider": packet.get("provider", ""),
            "model": packet.get("model", ""),
        }
        if packet.get("refusal"):
            ledger_details["refusal_reason"] = packet["refusal"].get("reason", "")
        if details:
            ledger_details.update(details)
        return await self.ledger.append(
            event_type=event_type, principal=principal, query=packet.get("query", ""),
            scope=packet.get("scope", "web"),
            engine_requested=packet.get("engine_requested", ""),
            engine_served=packet.get("engine_served", ""),
            skipped_reasons=packet.get("skipped_reasons") or [],
            collection_ids=collection_ids, document_ids=document_ids,
            urls=urls, snapshot_hashes=snapshot_hashes, quote_spans=quote_spans,
            model_version=model_version, retention=self.retention,
            packet_id=packet.get("id", ""), details=ledger_details,
        )

    async def _seal_packet(self, packet: Dict[str, Any], *, principal: str,
                           owner_key_id: Optional[str]) -> Dict[str, Any]:
        # The packet body (everything except ledger_seq) is already sealed.
        # Append the ledger entry first so the stored packet carries its seq.
        entry = await self._append_packet_ledger(packet, principal=principal)
        packet["ledger_seq"] = entry["seq"]
        finalize_packet(packet)
        await self.store.save_packet(packet, owner_key_id=owner_key_id)
        return packet

    # ---------------------------------------------------------------- ask
    async def ask(self, query: str, *, max_sources: int = 5,
                  scope: Optional[str] = None,
                  collection_ids: Optional[List[str]] = None,
                  provider: Optional[str] = None, model: Optional[str] = None,
                  principal: str = "anonymous",
                  owner_key_id: Optional[str] = None) -> Dict[str, Any]:
        q = (query or "").strip()
        if not q:
            raise ReceiptsValidationError("query is required")
        if len(q) > 2000:
            raise ReceiptsValidationError("query is too long (max 2000 characters)")
        try:
            max_sources = int(max_sources if max_sources is not None else 5)
        except Exception as exc:
            raise ReceiptsValidationError("max_sources must be an integer") from exc
        if max_sources < 1 or max_sources > 20:
            raise ReceiptsValidationError("max_sources must be between 1 and 20")
        resolved_scope = self._normalize_scope(scope or self.default_scope)
        started = time.perf_counter()
        created_at = time.time()

        web_result: Optional[Dict[str, Any]] = None
        web_error = ""
        if resolved_scope in ("web", "both"):
            try:
                web_result = await self.agent.research(
                    q, max_sources=max_sources, provider=provider, model=model)
            except Exception as exc:
                if resolved_scope == "web":
                    raise
                web_error = str(exc)[:300]

        collection_sources: List[Dict[str, Any]] = []
        if resolved_scope in ("collection", "both"):
            collection_sources = await self._collection_sources(
                q, collection_ids, limit=min(max_sources, 8))

        sources: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {"requested": "", "served": "", "skipped": []}
        steps: List[Dict[str, Any]] = []
        provider_used = ""
        model_used: Optional[str] = None
        refusal_reason = ""
        answer = ""

        if resolved_scope == "collection":
            if not collection_sources:
                refusal_reason = "no_collection_sources"
            else:
                answer, provider_used, model_used = await self._synthesize(
                    q, collection_sources, provider=provider, model=model)
                sources = self._reindex(collection_sources)
                meta = {"requested": "collection", "served": "sqlite-fts5", "skipped": []}
                steps = [{"step": "collection_search", "sources": len(sources)}]
        elif resolved_scope == "both":
            web_sources: List[Dict[str, Any]] = []
            if web_result is not None:
                web_sources, web_meta = await self._normalize_web_sources(web_result)
                meta = web_meta
                steps = list(web_result.get("reasoning_steps") or [])
                provider_used = str(web_result.get("provider") or "")
                model_used = web_result.get("model")
                answer = str(web_result.get("answer") or "")
            if collection_sources:
                sources = self._reindex(collection_sources + web_sources)
                answer, provider_used, model_used = await self._synthesize(
                    q, sources, provider=provider, model=model)
                steps = steps + [{"step": "collection_search",
                                  "sources": len(collection_sources)}]
            elif web_result is not None:
                sources = web_sources
            else:
                refusal_reason = "no_sources"
            if web_error and not sources:
                refusal_reason = "web_retrieval_failed"
        else:  # web
            assert web_result is not None
            web_sources, meta = await self._normalize_web_sources(web_result)
            sources = web_sources
            steps = list(web_result.get("reasoning_steps") or [])
            provider_used = str(web_result.get("provider") or "")
            model_used = web_result.get("model")
            answer = str(web_result.get("answer") or "")
            if not sources:
                refusal_reason = "no_sources"

        if refusal_reason:
            packet = build_refusal_packet(
                query=q, reason=refusal_reason, sources=sources,
                scope=resolved_scope, provider=provider_used, model=model_used or "",
                reasoning_steps=steps, engine_requested=meta.get("requested", ""),
                engine_served=meta.get("served", ""),
                skipped_reasons=meta.get("skipped") or [],
                max_claims=self.max_claims, created_at=created_at,
            )
        else:
            packet = build_evidence_packet(
                query=q, answer=answer, sources=sources, scope=resolved_scope,
                provider=provider_used, model=model_used or "",
                reasoning_steps=steps, engine_requested=meta.get("requested", ""),
                engine_served=meta.get("served", ""),
                skipped_reasons=meta.get("skipped") or [],
                max_claims=self.max_claims, created_at=created_at,
                refusal_reason=refusal_reason,
            )
        packet["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        # Body changed (latency_ms), so seal hash before ledger append.
        finalize_packet(packet)
        return await self._seal_packet(
            packet, principal=principal, owner_key_id=owner_key_id)

    # -------------------------------------------------------------- verify
    async def _verify_claim_against_packet(self, packet: Dict[str, Any],
                                           claim: Dict[str, Any]) -> Dict[str, Any]:
        receipt = claim.get("receipt")
        claim_id = claim.get("id", "")
        if not receipt:
            return {
                "claim_id": claim_id, "status": "unsupported",
                "confidence": 0.0, "quote_valid": False, "receipt": None,
                "flags": ["no_receipt"],
            }
        digest = str(receipt.get("snapshot_hash") or "")
        snapshot = await self.store.get_snapshot(digest) if digest else None
        if snapshot is None:
            return {
                "claim_id": claim_id, "status": "unsupported",
                "confidence": 0.0, "quote_valid": False, "receipt": receipt,
                "flags": ["snapshot_missing"],
            }
        content = str(snapshot.get("content") or "")
        quote = str(receipt.get("quote") or "")
        start = int(receipt.get("quote_start") or 0)
        end = int(receipt.get("quote_end") or 0)
        span_ok = (
            bool(quote) and 0 <= start < end <= len(content)
            and content[start:end].strip() == quote.strip()
        )
        source = {
            "index": 1, "title": snapshot.get("title") or "",
            "url": snapshot.get("url") or receipt.get("url", ""),
            "label": receipt.get("source_label", "web"),
            "source_type": receipt.get("source_type", "web"),
            "collection_id": receipt.get("collection_id", ""),
            "document_id": receipt.get("document_id", ""),
            "snippet": content[:2000], "content": content,
            "fetched": bool(snapshot.get("fetched")),
            "fetched_at": snapshot.get("fetched_at"),
            "engine_requested": snapshot.get("engine_requested", ""),
            "engine_served": snapshot.get("engine_served", ""),
            "snapshot_hash": digest,
        }
        evaluated = evaluate_claim(
            {"text": claim.get("text", ""), "cited_indices": [1]}, [source])
        flags = list(evaluated.get("flags") or [])
        status = evaluated.get("status", "unsupported")
        if not span_ok:
            status = "unsupported"
            if "quote_span_mismatch" not in flags:
                flags.append("quote_span_mismatch")
        return {
            "claim_id": claim_id, "status": status,
            "confidence": evaluated.get("confidence", 0.0),
            "quote_valid": span_ok,
            "receipt": evaluated.get("receipt") or receipt,
            "flags": flags,
        }

    async def verify(self, *, claim: Optional[str] = None,
                     packet_id: Optional[str] = None,
                     claim_id: Optional[str] = None,
                     scope: Optional[str] = None,
                     collection_ids: Optional[List[str]] = None,
                     max_sources: int = 4, provider: Optional[str] = None,
                     model: Optional[str] = None,
                     principal: str = "anonymous") -> Dict[str, Any]:
        """Verify an existing packet or check a free-standing claim."""
        if packet_id:
            return await self._verify_packet(
                packet_id, claim_id=claim_id, principal=principal)
        text = (claim or "").strip()
        if not text:
            raise ReceiptsValidationError(
                "provide either claim text or packet_id (with optional claim_id)")
        if len(text) > 2000:
            raise ReceiptsValidationError("claim is too long (max 2000 characters)")
        return await self._verify_free_claim(
            text, scope=scope, collection_ids=collection_ids,
            max_sources=max_sources, provider=provider, model=model,
            principal=principal)

    async def _verify_packet(self, packet_id: str, *, claim_id: Optional[str] = None,
                             principal: str = "anonymous") -> Dict[str, Any]:
        packet = await self.store.get_packet(packet_id)
        if packet is None:
            raise ReceiptsNotFound(f"packet not found: {packet_id}")
        now = time.time()
        packet_hash_valid = verify_packet_hash(packet)
        claims = list(packet.get("claims") or [])
        ledger_details: Dict[str, Any] = {
            "target": "packet_claim" if claim_id else "packet",
            "packet_hash_valid": packet_hash_valid,
        }
        if claim_id:
            match = None
            for idx, item in enumerate(claims):
                if item.get("id") == claim_id or str(idx) == str(claim_id):
                    match = item
                    break
            if match is None:
                raise ReceiptsNotFound(f"claim not found: {claim_id}")
            result = await self._verify_claim_against_packet(packet, match)
            status = result["status"]
            receipt = result.get("receipt") or {}
            entry = await self.ledger.append(
                event_type="verify", principal=principal, query=packet.get("query", ""),
                scope=packet.get("scope", "web"),
                engine_requested=packet.get("engine_requested", ""),
                engine_served=packet.get("engine_served", ""),
                collection_ids=[],
                urls=[receipt.get("url", "")] if receipt.get("url") else [],
                snapshot_hashes=[receipt.get("snapshot_hash", "")] if receipt.get("snapshot_hash") else [],
                quote_spans=[{
                    "claim_id": result.get("claim_id", ""),
                    "url": receipt.get("url", ""),
                    "snapshot_hash": receipt.get("snapshot_hash", ""),
                    "quote_start": receipt.get("quote_start", 0),
                    "quote_end": receipt.get("quote_end", 0),
                }] if receipt else [],
                model_version="/".join(x for x in [packet.get("provider") or "",
                                                  packet.get("model") or ""] if x),
                retention=self.retention, packet_id=packet_id,
                details={**ledger_details, "status": status,
                         "claim_id": result.get("claim_id", "")},
            )
            return {
                "schema": RECEIPTS_SCHEMA,
                "claim": next((c.get("text", "") for c in claims
                               if c.get("id") == result.get("claim_id")), ""),
                "claim_id": result.get("claim_id", ""),
                "packet_id": packet_id,
                "status": status,
                "confidence": result.get("confidence", 0.0),
                "quote_valid": result.get("quote_valid", False),
                "receipt": result.get("receipt"),
                "flags": result.get("flags") or [],
                "packet_hash_valid": packet_hash_valid,
                "checked_at": now,
                "ledger_seq": entry["seq"],
                "disclaimer": PACKET_DISCLAIMER,
            }

        # Whole-packet verification against stored snapshots.
        claim_results: List[Dict[str, Any]] = []
        for item in claims:
            res = await self._verify_claim_against_packet(packet, item)
            res["text"] = item.get("text", "")
            claim_results.append(res)
        supported = [r for r in claim_results
                     if r["status"] in ("verified", "partial")]
        if packet.get("refusal"):
            overall = "insufficient_evidence"
        elif claims and len(supported) == len(claims) and all(
                r["status"] == "verified" for r in supported):
            overall = "verified"
        elif supported:
            overall = "partial"
        else:
            overall = "unsupported"
        entry = await self.ledger.append(
            event_type="verify", principal=principal, query=packet.get("query", ""),
            scope=packet.get("scope", "web"),
            engine_requested=packet.get("engine_requested", ""),
            engine_served=packet.get("engine_served", ""),
            model_version="/".join(x for x in [packet.get("provider") or "",
                                              packet.get("model") or ""] if x),
            retention=self.retention, packet_id=packet_id,
            details={**ledger_details, "status": overall},
        )
        return {
            "schema": RECEIPTS_SCHEMA,
            "packet_id": packet_id,
            "status": overall,
            "packet_status": packet.get("status", ""),
            "packet_hash_valid": packet_hash_valid,
            "claims": claim_results,
            "counts": {
                "claims": len(claim_results),
                "verified": sum(1 for r in claim_results if r["status"] == "verified"),
                "partial": sum(1 for r in claim_results if r["status"] == "partial"),
                "unsupported": sum(1 for r in claim_results if r["status"] == "unsupported"),
            },
            "checked_at": now,
            "ledger_seq": entry["seq"],
            "disclaimer": PACKET_DISCLAIMER,
        }

    async def _sources_for_scope(self, query: str, scope: str,
                                 collection_ids: Optional[List[str]], *,
                                 max_sources: int, provider: Optional[str],
                                 model: Optional[str],
                                 web_cache: Optional[Dict[str, Any]] = None
                                 ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        sources: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {"requested": "", "served": "", "skipped": []}
        if scope in ("collection", "both"):
            col = await self._collection_sources(
                query, collection_ids, limit=min(max_sources, 6))
            sources.extend(col)
        if scope in ("web", "both"):
            reached_web = web_cache is not None and web_cache.get("done")
            result: Optional[Dict[str, Any]] = None
            if not reached_web:
                try:
                    result = await self.agent.research(
                        query, max_sources=max_sources, provider=provider, model=model)
                except Exception:
                    result = None
                if web_cache is not None:
                    web_cache["done"] = True
                    web_cache["result"] = result
            else:
                result = web_cache.get("result") if web_cache else None
            if result is not None:
                web_sources, web_meta = await self._normalize_web_sources(result)
                sources.extend(web_sources)
                if web_meta.get("served") or web_meta.get("requested"):
                    meta = web_meta
        return self._reindex(sources), meta

    async def _verify_free_claim(self, text: str, *, scope: Optional[str],
                                 collection_ids: Optional[List[str]],
                                 max_sources: int, provider: Optional[str],
                                 model: Optional[str], principal: str
                                 ) -> Dict[str, Any]:
        resolved_scope = self._normalize_scope(scope or "web")
        started = time.perf_counter()
        sources, meta = await self._sources_for_scope(
            text, resolved_scope, collection_ids, max_sources=max_sources,
            provider=provider, model=model)
        evaluated = evaluate_claim({"text": text, "cited_indices": []}, sources)
        receipt = evaluated.get("receipt")
        if receipt is not None:
            receipt["id"] = f"rcpt_verify_{secrets.token_hex(6)}"
        flags = list(evaluated.get("flags") or [])
        status = evaluated.get("status", "unsupported")
        if "conflict:numeric" in flags or "conflict:negation" in flags:
            status = "contradicted"
        refusal = None
        if not receipt:
            refusal = {
                "type": "insufficient_evidence",
                "reason": "no_sources" if not sources else "no_supporting_quote",
                "message": f"{REFUSAL_PREFIX}: no retrieved source directly supports this claim.",
            }
        urls = unique_preserving(
            [str(s.get("url") or "") for s in sources]
            + ([str(receipt.get("url") or "")] if receipt else []))
        snapshot_hashes = unique_preserving(
            [str(s.get("snapshot_hash") or "") for s in sources]
            + ([str(receipt.get("snapshot_hash") or "")] if receipt else []))
        quote_spans = [{
            "claim": text[:200],
            "url": receipt.get("url", ""),
            "snapshot_hash": receipt.get("snapshot_hash", ""),
            "quote_start": receipt.get("quote_start", 0),
            "quote_end": receipt.get("quote_end", 0),
        }] if receipt else []
        entry = await self.ledger.append(
            event_type="verify", principal=principal, query=text,
            scope=resolved_scope, engine_requested=meta.get("requested", ""),
            engine_served=meta.get("served", ""),
            skipped_reasons=meta.get("skipped") or [],
            collection_ids=unique_preserving(
                [str(s.get("collection_id") or "") for s in sources
                 if s.get("source_type") == "collection"]),
            document_ids=unique_preserving(
                [str(s.get("document_id") or "") for s in sources
                 if s.get("source_type") == "collection"]),
            urls=urls, snapshot_hashes=snapshot_hashes, quote_spans=quote_spans,
            model_version="/".join(x for x in [provider or "", model or ""] if x),
            retention=self.retention,
            details={"target": "claim", "status": status,
                     "confidence": evaluated.get("confidence", 0.0)},
        )
        return {
            "schema": RECEIPTS_SCHEMA,
            "claim": text,
            "status": status,
            "confidence": evaluated.get("confidence", 0.0),
            "receipt": receipt,
            "flags": flags,
            "refusal": refusal,
            "scope": resolved_scope,
            "sources_checked": len(sources),
            "checked_at": time.time(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            "ledger_seq": entry["seq"],
            "disclaimer": PACKET_DISCLAIMER,
        }

    # --------------------------------------------------------------- bundle
    async def build_bundle(self, packet_id: str) -> bytes:
        packet = await self.store.get_packet(packet_id)
        if packet is None:
            raise ReceiptsNotFound(f"packet not found: {packet_id}")
        return await self.ledger.build_audit_pack(
            self.store, version=__version__, settings=self.settings,
            only_packet_id=packet_id)
