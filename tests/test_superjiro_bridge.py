"""SuperJiro bridge regressions (UI 0.6.3).

Covers:
- Agent search-filter forwarding from SuperJiro Pro options to SearchRequest
- Live step callbacks in Agent.run_agent and SSE ``step`` events on /ai/agent/stream
- ``filters`` forwarding through /ai/search, /ai/agent, /ai/search/stream, /ai/agent/stream
- /admin/llm runtime config: bridge-token guard, masked keys, hot-swap, key reuse, test endpoint
"""

from __future__ import annotations

import inspect
import json
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from starlette.testclient import TestClient

from jiro.ai.agent import Agent
from jiro.server import create_app
from jiro.server import deps
from jiro.server.routers import llm_config

BRIDGE_TOKEN = "bridge-test-token-0.6.3"
BRIDGE_HEADERS = {"X-SuperJiro-Token": BRIDGE_TOKEN}

FILTERS = {
    "time_range": "week",
    "region": "US",
    "language": "EN",
    "safe": "high",
    "include_domains": ["Example.com", "docs.python.org"],
    "exclude_domains": "pinterest.com, quora.com",
    "engines": ["Brave"],
    "category": "news",
    "type": "web",
}


def _parse_sse(body: str) -> List[tuple]:
    events: List[tuple] = []
    for block in body.split("\n\n"):
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: "):].strip()
            elif line.startswith("data: "):
                data = json.loads(line[len("data: "):])
        if name:
            events.append((name, data))
    return events


@pytest.fixture
def bridge_api(tmp_path, settings, monkeypatch):
    monkeypatch.setenv("JIRO_SUPERJIRO_TOKEN", BRIDGE_TOKEN)
    monkeypatch.delenv("SUPERJIRO_TOKEN_FILE", raising=False)
    app = create_app(settings)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, app=app, settings=settings)


class _FakeLLM:
    """Offline stand-in for Agent.llm (extractive path)."""

    available = False
    provider_name = "extractive-fallback"
    model = None


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.requests: List[Any] = []

    async def search(self, req: Any) -> Any:
        self.requests.append(req)
        organic = [
            SimpleNamespace(
                title="Python (programming language)",
                link="https://example.com/python",
                snippet="Python was created by Guido van Rossum and released in 1991.",
            )
        ]
        return SimpleNamespace(
            organic_results=organic,
            search_metadata={"engine": "fake"},
            model_dump=lambda: {
                "search_metadata": {"engine": "fake"},
                "organic_results": [{"link": "https://example.com/python"}],
            },
        )


async def _fake_scrape(url: str) -> Dict[str, Any]:
    return {
        "title": "Python (programming language)",
        "content": "Python was created by Guido van Rossum and first released in 1991.",
    }


class TestSearchFilterForwarding:
    def test_valid_filters_reach_search_request(self) -> None:
        req = Agent._search_request("python history", 5, FILTERS)
        assert req.q == "python history"
        assert req.num == 5
        assert req.time_range == "week"
        assert req.gl == "us" and req.location == "us"
        assert req.hl == "en" and req.language == "en"
        assert req.safe == "high"
        assert req.include_domains == ["example.com", "docs.python.org"]
        assert req.exclude_domains == ["pinterest.com", "quora.com"]
        assert req.engine == "brave"
        assert req.category == "news"
        assert req.type == "web"

    def test_invalid_filters_are_dropped(self) -> None:
        req = Agent._search_request("q", 5, {
            "time_range": "decade",
            "region": "this-region-code-is-too-long",
            "language": "",
            "safe": "paranoid",
            "engines": ["brave", "google"],
            "category": "astrology",
            "type": "holograms",
        })
        assert req.time_range == "any"
        assert req.gl == "us" and req.location == "us"
        assert req.hl == "en" and req.language == "en"
        assert req.safe == "off"
        assert req.engine == "auto"  # multi-engine list is left to auto routing
        assert req.category is None
        assert req.type == "web"

    def test_single_engine_and_csv_domains_are_accepted(self) -> None:
        req = Agent._search_request("q", 3, {
            "engines": "duckduckgo",
            "include_domains": "a.com, b.com",
        })
        assert req.engine == "duckduckgo"
        assert req.include_domains == ["a.com", "b.com"]

    def test_no_filters_keeps_defaults(self) -> None:
        req = Agent._search_request("q", 5, None)
        assert req.engine == "auto"
        assert req.time_range == "any"
        assert req.include_domains is None


class TestAgentLiveSteps:
    @pytest.mark.asyncio
    async def test_run_agent_emits_steps_and_forwards_filters(self, settings) -> None:
        steps: List[Dict[str, Any]] = []

        async def on_step(step: Dict[str, Any]) -> None:
            steps.append(dict(step))

        orch = _FakeOrchestrator()
        agent = Agent(settings, orch, _fake_scrape, llm=_FakeLLM())
        result = await agent.run_agent(
            "Who created Python?",
            max_steps=1,
            max_sources=1,
            max_sources_per_step=1,
            refine=False,
            filters=FILTERS,
            step_callback=on_step,
        )
        names = [s["step"] for s in steps]
        assert names[0] == "plan"
        assert "search" in names and "scrape" in names
        assert names[-1] == "synthesize"
        # The callback receives the same progression the result reports.
        assert [s["step"] for s in result["reasoning_steps"]] == names
        assert result["answer"]
        assert result["citations"]
        assert orch.requests, "agent never called the orchestrator"
        for req in orch.requests:
            assert req.time_range == "week"
            assert req.gl == "us"
            assert req.include_domains == ["example.com", "docs.python.org"]
            assert req.engine == "brave"


def _override_agent(api: SimpleNamespace, agent: Any) -> None:
    api.app.dependency_overrides[deps.get_agent] = lambda: agent


class _StreamingAgent:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def run_agent(self, goal: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"goal": goal, **kwargs})
        callback = kwargs.get("step_callback")
        for step in (
            {"step": "plan", "goal": goal},
            {"step": "search", "iteration": 1, "results": 1},
            {"step": "synthesize", "sources_used": 1},
        ):
            if callback is not None:
                out = callback(step)
                if inspect.isawaitable(out):
                    await out
        return {
            "answer": "Python was created by Guido van Rossum [1].",
            "citations": [{"title": "Python", "url": "https://example.com/python"}],
            "provider": "fake",
            "model": "fake-model",
            "sources_used": [{"url": "https://example.com/python"}],
            "reasoning_steps": [{"step": "synthesize"}],
        }

    async def research(self, query: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"query": query, **kwargs})
        return {
            "answer": "Answer [1].",
            "citations": [{"title": "Python", "url": "https://example.com/python"}],
            "search_results": [],
            "sources_used": [],
            "reasoning_steps": [{"step": "search"}],
        }

    async def research_stream(self, query: str, **kwargs: Any):
        self.calls.append({"query": query, **kwargs})
        yield {"type": "plan", "queries": [query]}
        yield {"type": "answer", "answer": "Answer [1].", "citations": []}


class TestStreamingEndpoints:
    def test_agent_stream_emits_live_step_events_and_filters(self, bridge_api) -> None:
        fake = _StreamingAgent()
        _override_agent(bridge_api, fake)
        with bridge_api.client.stream(
            "GET",
            "/ai/agent/stream",
            params={
                "goal": "Who created Python?",
                "max_steps": 2,
                "max_sources": 4,
                "max_sources_per_step": 2,
                "refine": "false",
                "filters": json.dumps(FILTERS),
            },
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            body = "".join(resp.iter_text())
        events = _parse_sse(body)
        names = [name for name, _ in events]
        assert names[0] == "start"
        assert names.count("step") == 3
        assert names.index("step") < names.index("answer") < names.index("done")
        steps = [data for name, data in events if name == "step"]
        assert [s["step"] for s in steps] == ["plan", "search", "synthesize"]
        answer = dict(events)["answer"]
        assert answer["answer"].startswith("Python was created")
        assert answer["sources_used"] == 1
        assert answer["provider"] == "fake"

        assert len(fake.calls) == 1
        call = fake.calls[0]
        assert call["goal"] == "Who created Python?"
        assert call["max_steps"] == 2
        assert call["max_sources"] == 4
        assert call["max_sources_per_step"] == 2
        assert call["refine"] is False
        assert call["filters"]["time_range"] == "week"
        assert call["filters"]["include_domains"] == ["Example.com", "docs.python.org"]
        assert callable(call["step_callback"])

    def test_agent_stream_malformed_filters_are_ignored(self, bridge_api) -> None:
        fake = _StreamingAgent()
        _override_agent(bridge_api, fake)
        with bridge_api.client.stream(
            "GET", "/ai/agent/stream",
            params={"goal": "x", "filters": "not-json"},
        ) as resp:
            body = "".join(resp.iter_text())
        assert "event: step" in body
        assert fake.calls[0]["filters"] is None

    def test_search_stream_forwards_filters(self, bridge_api) -> None:
        fake = _StreamingAgent()
        _override_agent(bridge_api, fake)
        with bridge_api.client.stream(
            "GET", "/ai/search/stream",
            params={"query": "python", "max_sources": 3, "filters": json.dumps(FILTERS)},
        ) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
        names = [name for name, _ in _parse_sse(body)]
        assert names == ["start", "plan", "answer", "done"]
        call = fake.calls[0]
        assert call["query"] == "python"
        assert call["max_sources"] == 3
        assert call["filters"]["region"] == "US"
        assert call["filters"]["engines"] == ["Brave"]

    def test_json_ai_endpoints_forward_filters(self, bridge_api) -> None:
        fake = _StreamingAgent()
        _override_agent(bridge_api, fake)
        client = bridge_api.client

        r = client.post("/ai/agent", json={
            "goal": "Python history", "max_steps": 2, "filters": FILTERS,
        })
        assert r.status_code == 200, r.text
        assert fake.calls[-1]["filters"] == FILTERS
        assert r.json()["answer"]

        r = client.post("/ai/search", json={
            "query": "python history", "max_sources": 2, "filters": FILTERS,
        })
        assert r.status_code == 200, r.text
        assert fake.calls[-1]["filters"] == FILTERS
        assert r.json()["answer"]


class TestAdminLLMBridge:
    def test_bridge_guard_blocks_missing_or_wrong_token(self, bridge_api) -> None:
        client = bridge_api.client
        for headers in ({}, {"X-SuperJiro-Token": "wrong-token"}):
            r = client.get("/admin/llm", headers=headers)
            assert r.status_code == 403
            assert r.json()["error_code"] == "superjiro_bridge_denied"
            r = client.put("/admin/llm", headers=headers, json={
                "provider": "openai", "api_key": "sk-should-not-apply",
            })
            assert r.status_code == 403
            r = client.post("/admin/llm/test", headers=headers, json={
                "provider": "openai", "api_key": "sk-should-not-apply",
            })
            assert r.status_code == 403
        assert not getattr(bridge_api.app.state, "runtime_llm", None)

    def test_get_llm_masks_key_and_lists_providers(self, bridge_api) -> None:
        r = bridge_api.client.get("/admin/llm", headers=BRIDGE_HEADERS)
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {
            "provider", "model", "base_url", "has_key", "key_masked",
            "available", "providers",
        }
        assert "api_key" not in body
        for name in ("openai", "anthropic", "gemini", "openrouter", "groq",
                     "mistral", "deepseek", "ollama", "custom"):
            assert name in body["providers"]

    def test_put_llm_hot_swaps_agent_and_masks_key(self, bridge_api) -> None:
        client = bridge_api.client
        app = bridge_api.app
        old_agent = app.state.agent

        r = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "openai",
            "model": "gpt-4o-mini",
            "api_key": "sk-superjiro-secret-1234",
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["provider"] == "openai"
        assert body["model"] == "gpt-4o-mini"
        assert body["has_key"] is True
        assert body["key_masked"] == "…1234"
        assert body["available"] is True
        assert "sk-superjiro-secret" not in r.text
        assert app.state.runtime_llm["api_key"] == "sk-superjiro-secret-1234"
        assert app.state.llm.provider_name == "openai"
        assert app.state.llm.model == "gpt-4o-mini"
        assert app.state.agent is old_agent
        assert app.state.agent.llm is app.state.llm

        # Masked reads stay masked afterwards.
        got = client.get("/admin/llm", headers=BRIDGE_HEADERS).json()
        assert got["key_masked"] == "…1234"
        assert "sk-superjiro-secret" not in json.dumps(got)

    def test_put_llm_reuses_key_only_for_same_provider(self, bridge_api) -> None:
        client = bridge_api.client
        app = bridge_api.app
        first = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "openai", "model": "gpt-4o-mini", "api_key": "sk-keep-me-9876",
        })
        assert first.status_code == 200, first.text

        same = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "openai", "model": "gpt-4o",
        })
        assert same.status_code == 200, same.text
        assert same.json()["key_masked"] == "…9876"
        assert same.json()["model"] == "gpt-4o"
        assert app.state.runtime_llm["api_key"] == "sk-keep-me-9876"

        other = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "anthropic", "model": "claude-3-5-sonnet-20241022",
        })
        assert other.status_code == 200, other.text
        assert other.json()["has_key"] is False
        assert other.json()["key_masked"] == ""
        assert app.state.runtime_llm["api_key"] == ""
        assert app.state.llm.provider_name == "anthropic"

    def test_put_llm_normalizes_alias_and_validates(self, bridge_api) -> None:
        client = bridge_api.client
        alias = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "google", "model": "gemini-1.5-flash", "api_key": "AIza-test-5555",
        })
        assert alias.status_code == 200, alias.text
        assert alias.json()["provider"] == "gemini"
        assert alias.json()["key_masked"] == "…5555"

        bad_provider = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "not-a-provider",
        })
        assert bad_provider.status_code == 403

        custom_missing = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "custom", "model": "local-model",
        })
        assert custom_missing.status_code == 403
        assert "base_url" in custom_missing.json().get("error", "").lower()

        bad_url = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "custom", "model": "local-model",
            "base_url": "ftp://example.com/v1",
        })
        assert bad_url.status_code == 422

        # Failed writes never replaced the active runtime config.
        assert bridge_api.app.state.llm.provider_name == "gemini"

        custom = client.put("/admin/llm", headers=BRIDGE_HEADERS, json={
            "provider": "custom", "model": "local-model",
            "api_key": "sk-custom-0001", "base_url": "http://127.0.0.1:11434/v1/",
        })
        assert custom.status_code == 200, custom.text
        assert custom.json()["base_url"] == "http://127.0.0.1:11434/v1"

    def test_llm_test_endpoint_success_and_failure(self, bridge_api, monkeypatch) -> None:
        client = bridge_api.client

        calls: List[Dict[str, Any]] = []

        class _FakeTestLLM:
            def __init__(self, settings, *, provider=None, model=None,
                         api_key=None, base_url=None) -> None:
                calls.append({
                    "provider": provider, "model": model,
                    "api_key": api_key, "base_url": base_url,
                })
                self.model = model or "fallback-model"

            async def complete(self, messages, *, system=None) -> str:
                return "OK"

        monkeypatch.setattr(llm_config, "LLM", _FakeTestLLM)
        ok = client.post("/admin/llm/test", headers=BRIDGE_HEADERS, json={
            "provider": "openai", "model": "gpt-4o-mini", "api_key": "sk-test-123456",
        })
        assert ok.status_code == 200, ok.text
        assert ok.json() == {
            "ok": True, "reply": "OK", "provider": "openai", "model": "gpt-4o-mini",
        }
        assert calls[-1]["api_key"] == "sk-test-123456"
        assert "sk-test-123456" not in ok.text

        class _FailingLLM(_FakeTestLLM):
            async def complete(self, messages, *, system=None) -> str:
                raise RuntimeError("401 invalid api key")

        monkeypatch.setattr(llm_config, "LLM", _FailingLLM)
        bad = client.post("/admin/llm/test", headers=BRIDGE_HEADERS, json={
            "provider": "openai", "model": "gpt-4o-mini", "api_key": "sk-bad-key",
        })
        assert bad.status_code == 200
        payload = bad.json()
        assert payload["ok"] is False
        assert "401" in payload["error"]
        assert "sk-bad-key" not in bad.text

        unsupported = client.post("/admin/llm/test", headers=BRIDGE_HEADERS, json={
            "provider": "not-a-provider", "api_key": "x",
        })
        assert unsupported.status_code == 200
        assert unsupported.json()["ok"] is False

        # Test never swaps the live runtime config.
        assert not getattr(bridge_api.app.state, "runtime_llm", None)
