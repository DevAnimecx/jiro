"""Tests for the AEO visibility example script."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "examples" / "aeo_visibility.py"


@pytest.fixture(scope="module")
def aeo():
    spec = importlib.util.spec_from_file_location("aeo_visibility", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_owned_matches_domain_and_subdomain(aeo):
    assert aeo._owned("https://acme.com/pricing", ["acme.com"])
    assert aeo._owned("https://blog.acme.com/post", ["acme.com"])
    assert not aeo._owned("https://notacme.com/post", ["acme.com"])
    assert not aeo._owned("", ["acme.com"])


def test_summarize_counts_mentions_and_owned(aeo):
    payload = {
        "organic_results": [
            {"title": "Acme review", "link": "https://acme.com/a", "snippet": "Acme wins"},
            {"title": "Other tool", "link": "https://other.test/b", "snippet": "no match"},
            {"title": "Best tools", "link": "https://news.test/c", "snippet": "acme is listed"},
        ]
    }
    out = aeo.summarize_engine("google", payload, "Acme", ["acme.com"], limit=2)
    assert out["results"] == 3
    assert out["brand_mentions"] == 2
    assert out["owned_results"] == 1
    assert out["ok"] is True
    assert len(out["top_urls"]) == 2


def test_render_includes_share_of_voice(aeo):
    report = {
        "query": "q",
        "brand": "Acme",
        "domains": ["acme.com"],
        "engines": [
            {"engine": "google", "ok": True, "results": 2, "brand_mentions": 1,
             "owned_results": 1, "top_urls": [], "error": None},
            {"engine": "bing", "ok": False, "results": 0, "brand_mentions": 0,
             "owned_results": 0, "top_urls": [], "error": "HTTP 500"},
        ],
    }
    text = aeo.render(report)
    assert "| google |" in text
    assert "HTTP 500" in text
    assert "Share of voice: 50.0%" in text
