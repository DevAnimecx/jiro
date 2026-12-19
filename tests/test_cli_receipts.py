"""0.6.3 Receipts CLI: collections, audit packs, verify, migrate, MCP profiles."""

from __future__ import annotations

import json
import zipfile
from urllib.parse import parse_qs, urlparse

import pytest
from typer.testing import CliRunner

from jiro import mcp_setup
from jiro.ai.tools import (
    MCP_MINIMAL_TOOLS,
    filter_mcp_tools,
    mcp_tools,
    resolve_mcp_profile,
)
from jiro.cli import app
from tests.test_receipts import FakeAgent, _rewrite_pack

NOTE_TEXT = "The secret launch codename is Marigold and ships in 2026.\n"
CSE_FILE = (
    "CUSTOM_SEARCH_URL = 'https://www.googleapis.com/customsearch/v1?key=abc&cx=123'\n"
)


def _pure_json(text: str):
    text = text.strip()
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    assert start >= 0, f"no JSON in output: {text[:300]!r}"
    end = max(text.rfind("}"), text.rfind("]")) + 1
    return json.loads(text[start:end])


def _run(args, **kwargs):
    return CliRunner().invoke(app, args, **kwargs)


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "note.md").write_text(NOTE_TEXT, encoding="utf-8")
    (root / "legacy_search.py").write_text(CSE_FILE, encoding="utf-8")
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "\n".join([
            "db:",
            f"  path: {json.dumps(str(tmp_path / 'jiro.db'))}",
            "cache:",
            "  type: memory",
            "auth:",
            "  enabled: false",
            "logging:",
            "  level: critical",
            f"  file: {json.dumps(str(tmp_path / 'jiro.log'))}",
            "collections:",
            "  roots:",
            f"    - {json.dumps(str(root))}",
            "",
        ]),
        encoding="utf-8",
    )
    monkeypatch.setenv("JIRO_CONFIG", str(cfg))
    return {"cfg": cfg, "root": root, "tmp": tmp_path}


@pytest.fixture
def fake_agent(monkeypatch):
    class _Agent(FakeAgent):
        def __init__(self, *args, **kwargs):
            super().__init__()

    monkeypatch.setattr("jiro.ai.agent.Agent", _Agent)
    return _Agent


# --------------------------------------------------------------------- collections
class TestCollectionsCLI:
    def test_full_collections_flow(self, cli_env) -> None:
        cfg = str(cli_env["cfg"])
        root = cli_env["root"]

        listed = _run(["collections", "list", "--json", "--config", cfg])
        assert listed.exit_code == 0, listed.output
        listing = _pure_json(listed.output)
        assert listing["count"] == 0
        assert listing["roots"][0]["path"] == str(root)
        assert listing["roots"][0]["alias"] == "docs"

        created = _run([
            "collections", "create", "CLI Notes", "-d", "from tests",
            "--json", "--config", cfg,
        ])
        assert created.exit_code == 0, created.output
        coll = _pure_json(created.output)
        assert coll["name"] == "CLI Notes"
        assert coll["owner_key_id"] is None
        cid = coll["id"]

        duplicate = _run(["collections", "create", "cli notes", "--config", cfg])
        assert duplicate.exit_code != 0
        assert "already exists" in duplicate.output

        added = _run([
            "collections", "ingest", cid, str(root / "note.md"),
            "--json", "--config", cfg,
        ])
        assert added.exit_code == 0, added.output
        added_body = _pure_json(added.output)
        assert added_body["status"] == "created"
        assert added_body["ledger_seq"] >= 1
        assert added_body["document"]["source_label"] == "private"
        doc_id = added_body["document"]["id"]

        again = _run([
            "collections", "ingest", cid, "root://docs/note.md",
            "--json", "--config", cfg,
        ])
        assert again.exit_code == 0, again.output
        again_body = _pure_json(again.output)
        assert again_body["status"] == "unchanged"
        assert again_body["document"]["id"] == doc_id

        pasted = _run([
            "collections", "ingest", cid, "--text",
            "Invoices are archived in the ledger vault.",
            "--title", "Vault memo", "--json", "--config", cfg,
        ])
        assert pasted.exit_code == 0, pasted.output
        assert _pure_json(pasted.output)["status"] == "created"

        piped = _run(
            ["collections", "ingest", cid, "-", "--title", "Stdin memo",
             "--json", "--config", cfg],
            input="Refunds are processed every Friday.\n",
        )
        assert piped.exit_code == 0, piped.output
        assert _pure_json(piped.output)["document"]["title"] == "Stdin memo"

        docs = _run(["collections", "docs", cid, "--json", "--config", cfg])
        assert docs.exit_code == 0, docs.output
        assert _pure_json(docs.output)["count"] == 3

        shown = _run([
            "collections", "doc", cid, doc_id, "--json", "--config", cfg,
        ])
        assert shown.exit_code == 0, shown.output
        shown_body = _pure_json(shown.output)
        assert "Marigold" in shown_body["content"]
        assert shown_body["source_label"] == "private"

        search = _run([
            "collections", "search", "Marigold", "--collection", cid,
            "--json", "--config", cfg,
        ])
        assert search.exit_code == 0, search.output
        hits = _pure_json(search.output)
        assert hits["count"] >= 1
        assert hits["results"][0]["source_label"] == "private"
        assert "Marigold" in hits["results"][0]["snippet"]
        assert hits["ledger_seq"] is not None

        human_search = _run([
            "collections", "search", "vault", "--collection", cid,
            "--config", cfg,
        ])
        assert human_search.exit_code == 0, human_search.output
        assert "hit(s) across 1 collection(s)" in human_search.output
        assert "SQLite FTS5 / BM25" in human_search.output

        missing_coll = _run([
            "collections", "search", "vault", "--collection", "col_missing",
            "--config", cfg,
        ])
        assert missing_coll.exit_code != 0
        assert "not found" in missing_coll.output

        outside = cli_env["tmp"] / "outside.txt"
        outside.write_text("outside secret", encoding="utf-8")
        blocked = _run(["collections", "ingest", cid, str(outside), "--config", cfg])
        assert blocked.exit_code != 0
        assert "Error:" in blocked.output

        bad_shape = _run(["collections", "ingest", cid, "--config", cfg])
        assert bad_shape.exit_code == 2
        assert "provide exactly one" in bad_shape.output

        removed = _run([
            "collections", "remove-doc", cid, doc_id, "--yes", "--json",
            "--config", cfg,
        ])
        assert removed.exit_code == 0, removed.output
        assert _pure_json(removed.output)["removed"] == doc_id

        remaining = _run(["collections", "docs", cid, "--json", "--config", cfg])
        assert _pure_json(remaining.output)["count"] == 2

        roots = _run(["collections", "roots", "--json", "--config", cfg])
        assert roots.exit_code == 0, roots.output
        assert _pure_json(roots.output)["roots"]

        deleted = _run(["collections", "delete", cid, "--yes", "--config", cfg])
        assert deleted.exit_code == 0, deleted.output
        assert "Deleted collection" in deleted.output
        after = _pure_json(
            _run(["collections", "list", "--json", "--config", cfg]).output)
        assert after["count"] == 0


# --------------------------------------------------------------------- ask/verify
class TestAskVerifyCLI:
    def test_default_ask_still_uses_ai_search(self, cli_env, monkeypatch) -> None:
        from jiro import cli as cli_mod

        calls = []

        def fake_ask(query, max_sources, json_output, config):
            calls.append((query, max_sources, json_output, config))
            print(json.dumps({"answer": "ok", "citations": []}))

        monkeypatch.setattr(cli_mod, "_run_ai_ask", fake_ask)
        result = _run(["ask", "what is python", "--json"])
        assert result.exit_code == 0, result.output
        payload = json.loads(result.stdout.strip())
        assert payload["answer"] == "ok"
        assert calls == [("what is python", 5, True, None)]

    def test_ask_verified_json_human_and_refusal(self, cli_env, fake_agent) -> None:
        cfg = str(cli_env["cfg"])

        asked = _run([
            "ask", "When was Python first released?", "--verified",
            "--json", "--config", cfg,
        ])
        assert asked.exit_code == 0, asked.output
        assert asked.output.lstrip().startswith("{")
        packet = _pure_json(asked.output)
        assert packet["schema"] == "jiro.receipts/v1"
        assert packet["status"] == "verified"
        assert packet["ledger_seq"] >= 1
        assert packet["engine_requested"] == "google"
        assert packet["engine_served"] == "brave"
        receipt = packet["claims"][0]["receipt"]
        assert receipt["quote"]
        assert receipt["snapshot_hash"]

        human = _run([
            "ask", "When was Python first released?", "--verified",
            "--config", cfg,
        ])
        assert human.exit_code == 0, human.output
        assert "Receipts · verified" in human.output
        assert "Answer" in human.output
        assert "Quote:" in human.output

        refused = _run([
            "ask", "zzzznonexistenttopic", "--scope", "collection",
            "--json", "--config", cfg,
        ])
        assert refused.exit_code == 0, refused.output
        refusal = _pure_json(refused.output)
        assert refusal["status"] == "insufficient_evidence"
        assert refusal["refusal"]["type"] == "insufficient_evidence"
        assert refusal["refusal"]["reason"] == "no_collection_sources"
        assert refusal["answer"].startswith("Insufficient evidence")

        bad_scope = _run(["ask", "q", "--scope", "bogus", "--config", cfg])
        assert bad_scope.exit_code == 2
        assert "Unknown scope" in bad_scope.output

        empty = _run(["ask", "   ", "--verified", "--config", cfg])
        assert empty.exit_code == 2
        assert "query is required" in empty.output

    def test_verify_claim_packet_and_usage_errors(self, cli_env, fake_agent) -> None:
        cfg = str(cli_env["cfg"])
        asked = _run([
            "ask", "When was Python first released?", "--verified",
            "--json", "--config", cfg,
        ])
        assert asked.exit_code == 0, asked.output
        packet = _pure_json(asked.output)
        packet_id = packet["id"]
        claim_id = packet["claims"][0]["id"]

        claim = _run([
            "verify", "Python was created by Guido van Rossum.", "--scope", "web",
            "--json", "--config", cfg,
        ])
        assert claim.exit_code == 0, claim.output
        claim_body = _pure_json(claim.output)
        assert claim_body["status"] == "verified"
        assert claim_body["receipt"]["quote"]
        assert claim_body["ledger_seq"] >= 1

        human = _run([
            "verify", "Python was created by Guido van Rossum.", "--scope", "web",
            "--config", cfg,
        ])
        assert human.exit_code == 0, human.output
        assert "Verification · verified" in human.output
        assert "Quote:" in human.output

        whole = _run(["verify", "--packet", packet_id, "--json", "--config", cfg])
        assert whole.exit_code == 0, whole.output
        whole_body = _pure_json(whole.output)
        assert whole_body["packet_hash_valid"] is True
        assert whole_body["status"] == "verified"
        assert whole_body["counts"]["unsupported"] == 0

        one = _run([
            "verify", "--packet", packet_id, "--claim-id", claim_id,
            "--json", "--config", cfg,
        ])
        assert one.exit_code == 0, one.output
        one_body = _pure_json(one.output)
        assert one_body["claim_id"] == claim_id
        assert one_body["quote_valid"] is True
        assert one_body["status"] == "verified"

        bogus = _run([
            "verify", "Bananas orbit Jupiter in a purple submarine.",
            "--scope", "web", "--json", "--config", cfg,
        ])
        assert bogus.exit_code == 1, bogus.output
        bogus_body = _pure_json(bogus.output)
        assert bogus_body["status"] == "unsupported"
        assert bogus_body["refusal"]["type"] == "insufficient_evidence"

        missing = _run(["verify", "--packet", "pkt_missing", "--config", cfg])
        assert missing.exit_code == 1
        assert "Error:" in missing.output

        no_target = _run(["verify", "--json", "--config", cfg])
        assert no_target.exit_code == 2
        assert "provide a claim" in no_target.output

        both = _run(["verify", "a claim", "--packet", "pkt_x", "--config", cfg])
        assert both.exit_code == 2
        assert "not both" in both.output

        orphan = _run([
            "verify", "some claim", "--claim-id", "clm_x", "--config", cfg,
        ])
        assert orphan.exit_code == 2
        assert "--claim-id requires --packet" in orphan.output

        bad_scope = _run(["verify", "x", "--scope", "weird", "--config", cfg])
        assert bad_scope.exit_code == 2
        assert "Unknown scope" in bad_scope.output


# --------------------------------------------------------------------- audit
class TestAuditCLI:
    def test_export_pack_verify_and_tamper(self, cli_env, fake_agent) -> None:
        from jiro.receipts import verify_jsonl

        cfg = str(cli_env["cfg"])
        asked = _run([
            "ask", "When was Python first released?", "--verified",
            "--json", "--config", cfg,
        ])
        assert asked.exit_code == 0, asked.output
        packet = _pure_json(asked.output)

        chain = _run(["audit", "verify", "--json", "--config", cfg])
        assert chain.exit_code == 0, chain.output
        chain_body = _pure_json(chain.output)
        assert chain_body["valid"] is True
        assert chain_body["entries"] == 1
        assert chain_body["head"]

        human_chain = _run(["audit", "verify", "--config", cfg])
        assert human_chain.exit_code == 0, human_chain.output
        assert "Ledger chain valid" in human_chain.output

        export = _run(["audit", "export", "--format", "jsonl", "--config", cfg])
        assert export.exit_code == 0, export.output
        report = verify_jsonl(export.output)
        assert report["valid"] is True
        assert report["entries"] == 1
        assert report["head"] == chain_body["head"]

        a12 = _run(["audit", "export", "--format", "a12", "--config", cfg])
        assert a12.exit_code == 0, a12.output
        assert _pure_json(a12.output)

        out_file = cli_env["tmp"] / "export.jsonl"
        to_file = _run([
            "audit", "export", "--format", "jsonl", "--out", str(out_file),
            "--config", cfg,
        ])
        assert to_file.exit_code == 0, to_file.output
        assert verify_jsonl(out_file.read_text(encoding="utf-8"))["valid"] is True

        bad_fmt = _run(["audit", "export", "--format", "xml", "--config", cfg])
        assert bad_fmt.exit_code == 2
        assert "jsonl" in bad_fmt.output and "a12" in bad_fmt.output

        pack_path = cli_env["tmp"] / "audit.zip"
        pack = _run(["audit", "pack", "--out", str(pack_path), "--config", cfg])
        assert pack.exit_code == 0, pack.output
        assert pack_path.exists()
        assert "Verify with: jiro audit verify" in pack.output
        assert "not legal certification" in pack.output

        verified = _run([
            "audit", "verify", str(pack_path), "--json", "--config", cfg,
        ])
        assert verified.exit_code == 0, verified.output
        verified_body = _pure_json(verified.output)
        assert verified_body["valid"] is True
        assert verified_body["packets"] == 1
        assert verified_body["ledger"]["valid"] is True

        human_pack = _run(["audit", "verify", str(pack_path), "--config", cfg])
        assert human_pack.exit_code == 0, human_pack.output
        assert "Audit pack valid" in human_pack.output
        assert "Ledger head:" in human_pack.output

        via_top = _run([
            "verify", "--pack", str(pack_path), "--json", "--config", cfg,
        ])
        assert via_top.exit_code == 0, via_top.output
        assert _pure_json(via_top.output)["valid"] is True

        pack_conflict = _run([
            "verify", "a claim", "--pack", str(pack_path), "--config", cfg,
        ])
        assert pack_conflict.exit_code == 2
        assert "Pass --pack on its own" in pack_conflict.output

        raw = pack_path.read_bytes()
        packet_name = f"packets/{packet['id']}.json"
        with zipfile.ZipFile(pack_path) as zf:
            original = zf.read(packet_name)
        tampered_path = cli_env["tmp"] / "tampered.zip"
        tampered_path.write_bytes(
            _rewrite_pack(raw, packet_name, original.replace(b"Guido", b"Mallory")))

        bad = _run([
            "audit", "verify", str(tampered_path), "--json", "--config", cfg,
        ])
        assert bad.exit_code == 1, bad.output
        bad_body = _pure_json(bad.output)
        assert bad_body["valid"] is False
        assert any("hash mismatch" in error for error in bad_body["errors"])

        bad_human = _run(["audit", "verify", str(tampered_path), "--config", cfg])
        assert bad_human.exit_code == 1
        assert "Audit pack INVALID" in bad_human.output

        garbage = cli_env["tmp"] / "garbage.zip"
        garbage.write_bytes(b"not a zip")
        bad_garbage = _run([
            "audit", "verify", str(garbage), "--json", "--config", cfg,
        ])
        assert bad_garbage.exit_code == 1
        assert _pure_json(bad_garbage.output)["valid"] is False

    def test_single_packet_bundle(self, cli_env, fake_agent) -> None:
        cfg = str(cli_env["cfg"])
        first = _pure_json(_run([
            "ask", "When was Python first released?", "--verified",
            "--json", "--config", cfg,
        ]).output)
        _run([
            "ask", "Python was created by Guido van Rossum.", "--verified",
            "--json", "--config", cfg,
        ])
        bundle = cli_env["tmp"] / "bundle.zip"
        result = _run([
            "audit", "pack", "--packet", first["id"], "--out", str(bundle),
            "--config", cfg,
        ])
        assert result.exit_code == 0, result.output
        assert "packet " + first["id"] in result.output
        with zipfile.ZipFile(bundle) as zf:
            names = zf.namelist()
        assert f"packets/{first['id']}.json" in names
        assert len([n for n in names if n.startswith("packets/")]) == 1


# --------------------------------------------------------------------- migrate
class TestMigrateCLI:
    def test_mapping_table(self) -> None:
        result = _run(["migrate", "mapping", "--json"])
        assert result.exit_code == 0, result.output
        data = _pure_json(result.output)
        assert data["cse_shutdown"] == "2027-01-01"
        mapping = {item["cse"]: item for item in data["mapping"]}
        assert mapping["q"]["jiro"] == "q"
        assert mapping["start"]["status"] == "translated"
        assert mapping["cx"]["status"] == "not portable"

        human = _run(["migrate", "mapping"])
        assert human.exit_code == 0, human.output
        assert "2027-01-01" in human.output
        assert "siteSearch" in human.output

    def test_cse_scan_and_translation(self, cli_env) -> None:
        root = cli_env["root"]
        params = (
            "q=ai+act&cx=abc123&num=5&start=2&gl=us&lr=lang_de"
            "&searchType=image&safe=active"
        )
        result = _run([
            "migrate", "cse", "--path", str(root), "--params", params, "--json",
        ])
        assert result.exit_code == 0, result.output
        data = _pure_json(result.output)
        assert data["schema"] == "jiro.cse-migration/v1"
        assert data["scan"]["detected"] is True
        assert data["scan"]["findings_count"] >= 1
        assert any(
            f["file"].endswith("legacy_search.py") for f in data["scan"]["findings"]
        )

        translation = data["translation"]
        assert translation["input"]["q"] == "ai act"
        mapped = translation["mapped_params"]
        assert mapped["q"] == "ai act"
        assert mapped["num"] == 5
        assert mapped["start"] == 1
        assert mapped["location"] == "us"
        assert mapped["language"] == "de"
        assert mapped["type"] == "images"
        assert mapped["safe"] == "high"
        assert "cx" not in mapped
        deviations = {item["param"]: item for item in translation["deviations"]}
        assert "cx" in deviations
        parsed = urlparse(translation["url"])
        assert parsed.path == "/search.json"
        query = parse_qs(parsed.query)
        assert query["q"] == ["ai act"]
        assert query["num"] == ["5"]
        assert query["start"] == ["1"]
        assert query["type"] == ["images"]
        assert query["safe"] == ["high"]
        assert query["location"] == ["us"]
        assert query["language"] == ["de"]

        human = _run([
            "migrate", "cse", "--path", str(root),
            "--params", "q=ai+act&cx=abc&num=5&start=1",
        ])
        assert human.exit_code == 0, human.output
        assert "Google CSE" in human.output
        assert "Scanned" in human.output
        assert "Translated parameters" in human.output
        assert "Deviations to review" in human.output
        assert "Jiro request:" in human.output

    def test_cse_missing_path_and_no_params(self, cli_env) -> None:
        missing = cli_env["tmp"] / "no-such-dir"
        bad = _run(["migrate", "cse", "--path", str(missing)])
        assert bad.exit_code == 2
        assert "path not found" in bad.output

        ok = _run([
            "migrate", "cse", "--path", str(missing), "--params", "q=hello", "--json",
        ])
        assert ok.exit_code == 0, ok.output
        data = _pure_json(ok.output)
        assert data["scan"] is None
        assert data["translation"]["mapped_params"]["q"] == "hello"
        assert data["translation"]["url"].startswith("http://127.0.0.1:8000/search.json?")

        custom = _run([
            "migrate", "cse", "--path", str(missing), "--params",
            "q=hello&siteSearch=example.com&siteSearchFilter=e",
            "--base-url", "http://box:9000", "--json",
        ])
        assert custom.exit_code == 0, custom.output
        custom_data = _pure_json(custom.output)
        mapped = custom_data["translation"]["mapped_params"]
        assert mapped["exclude_domains"] == "example.com"
        assert "include_domains" not in mapped
        assert custom_data["translation"]["url"].startswith("http://box:9000/search.json?")


# --------------------------------------------------------------------- setup/MCP
class TestMCPProfileSetup:
    def test_apply_mcp_profile_shapes(self) -> None:
        base = {"command": "jiro", "args": ["mcp"]}
        assert mcp_setup._apply_mcp_profile(base, "full") == base
        minimal = mcp_setup._apply_mcp_profile(base, "minimal")
        assert minimal == {"command": "jiro", "args": ["mcp", "--profile", "minimal"]}
        assert base["args"] == ["mcp"]  # original not mutated
        already = {"command": "jiro", "args": ["mcp", "--profile", "minimal"]}
        assert mcp_setup._apply_mcp_profile(already, "minimal") == already
        command_list = {"command": ["jiro", "mcp"]}
        assert mcp_setup._apply_mcp_profile(command_list, "minimal") == {
            "command": ["jiro", "mcp", "--profile", "minimal"]}
        no_args = {"command": "jiro"}
        assert mcp_setup._apply_mcp_profile(no_args, "minimal") == {
            "command": "jiro", "args": ["--profile", "minimal"]}

    def test_setup_client_rejects_unknown_profile(self, tmp_path) -> None:
        result = mcp_setup.setup_client("cursor", dry_run=True, profile="bogus")
        assert result["ok"] is False
        assert "Unknown profile" in result["error"]

    def test_setup_client_threads_profile_for_cli_clients(self) -> None:
        result = mcp_setup.setup_client("claude_code", dry_run=True, profile="minimal")
        assert result["ok"] is True
        assert result.get("guided") is True

    def test_connect_writes_minimal_profile_flag(self, tmp_path, monkeypatch) -> None:
        target = tmp_path / "mcp.json"
        manifest = tmp_path / "manifest.json"
        monkeypatch.setattr(mcp_setup, "_get_system", lambda: "win32")
        monkeypatch.setattr(mcp_setup, "_candidate_paths", lambda client: [target])
        monkeypatch.setattr(mcp_setup, "_manifest_path", lambda: manifest)

        result = _run(["connect", "cursor", "--profile", "minimal"])
        assert result.exit_code == 0, result.output
        data = json.loads(target.read_text(encoding="utf-8"))
        entry = data["servers"]["jiro"]
        assert entry["args"][-2:] == ["--profile", "minimal"]

        target_full = tmp_path / "mcp-full.json"
        monkeypatch.setattr(mcp_setup, "_candidate_paths", lambda client: [target_full])
        full = _run(["connect", "cursor"])
        assert full.exit_code == 0, full.output
        full_entry = json.loads(target_full.read_text(encoding="utf-8"))["servers"]["jiro"]
        assert "--profile" not in full_entry.get("args", [])

        bad = _run(["connect", "cursor", "--dry-run", "--profile", "tiny"])
        assert bad.exit_code == 2
        assert "Unknown MCP profile" in bad.output

    def test_mcp_command_rejects_unknown_profile(self, cli_env) -> None:
        result = _run([
            "mcp", "--profile", "bogus", "--config", str(cli_env["cfg"]),
        ])
        assert result.exit_code == 2
        assert "Unknown MCP profile" in result.output


@pytest.mark.asyncio
class TestMCPProfiles:
    async def test_minimal_profile_filters_tools_and_gates_calls(
        self, settings, db, monkeypatch,
    ) -> None:
        from jiro.collections import CollectionsService
        from jiro.mcp import JiroMCPServer

        monkeypatch.setenv("JIRO_MCP_PROFILE", "minimal")
        server = JiroMCPServer(settings)

        listed = await server.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [tool["name"] for tool in listed["result"]["tools"]]
        assert set(names) == set(MCP_MINIMAL_TOOLS)
        assert len(names) == len(MCP_MINIMAL_TOOLS)

        blocked = await server.dispatch({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "ai_search", "arguments": {"query": "x"}},
        })
        assert "error" in blocked
        assert blocked["error"]["code"] == -32602
        assert "minimal" in blocked["error"]["message"]
        assert blocked["error"]["data"]["available_tools"] == list(MCP_MINIMAL_TOOLS)

        server.collections = CollectionsService(db, settings)
        created = await server.dispatch({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "collections",
                       "arguments": {"action": "create", "name": "MCP Notes"}},
        })
        assert "error" not in created, created
        coll_id = created["result"]["structuredContent"]["collection"]["id"]

        ingested = await server.dispatch({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "collections",
                       "arguments": {"action": "ingest_text", "collection_id": coll_id,
                                     "text": "The launch codename is Marigold.",
                                     "title": "Launch memo"}},
        })
        assert "error" not in ingested, ingested
        assert ingested["result"]["structuredContent"]["status"] == "created"

        searched = await server.dispatch({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "collections",
                       "arguments": {"action": "search", "query": "Marigold"}},
        })
        assert "error" not in searched, searched
        hits = searched["result"]["structuredContent"]
        assert hits["count"] >= 1
        assert hits["collections_searched"] == 1
        assert hits["results"][0]["source_label"] == "private"

        unknown_action = await server.dispatch({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": {"name": "collections",
                       "arguments": {"action": "explode"}},
        })
        assert unknown_action["error"]["code"] == -32602
        assert "unknown collections action" in unknown_action["error"]["message"]

    async def test_full_profile_exposes_all_tools(self, settings, monkeypatch) -> None:
        from jiro.mcp import JiroMCPServer

        monkeypatch.delenv("JIRO_MCP_PROFILE", raising=False)
        assert resolve_mcp_profile() == "full"
        assert resolve_mcp_profile("minimal") == "minimal"

        server = JiroMCPServer(settings)
        listed = await server.dispatch(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = [tool["name"] for tool in listed["result"]["tools"]]
        assert len(names) == len(mcp_tools())
        assert {"search", "ask", "verify", "collections", "dashboard"} <= set(names)

        minimal = mcp_tools("minimal")
        assert [tool["name"] for tool in minimal] == [
            name for name in names if name in MCP_MINIMAL_TOOLS]
        assert filter_mcp_tools(mcp_tools(), "full") == mcp_tools()

        monkeypatch.setenv("JIRO_MCP_PROFILE", "bogus")
        assert resolve_mcp_profile() == "full"
