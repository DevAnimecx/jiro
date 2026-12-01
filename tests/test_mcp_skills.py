"""Tests for the six shipped MCP skills and their HTTP views.

The skills are embedded documents, so these tests verify the content contract
(YAML frontmatter + markdown), the SHA-256 manifest, URI resolution, and the
read-only endpoints that let a client poll for changes.
"""

from __future__ import annotations

import hashlib

import pytest
import yaml
from fastapi import FastAPI
from starlette.testclient import TestClient

from jiro.mcp import skills_extension as skills
from jiro.mcp.skills_extension import (
    create_skills_router,
    get_skill,
    list_skills,
    manifest,
    manifest_document,
    read_skill,
)

EXPECTED = {"research", "social", "stealth", "freshness", "citation", "memory"}


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(create_skills_router())
    return TestClient(app)


def test_all_six_skills_are_discoverable():
    result = list_skills()
    names = {skill["name"] for skill in result["skills"]}
    assert names == EXPECTED
    assert len(result["skills"]) == 6


def test_manifest_hashes_match_content():
    for name in EXPECTED:
        content = skills._SKILLS[name]["content"]
        expected = "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()
        meta = next(s for s in list_skills()["skills"] if s["name"] == name)
        assert meta["manifest"] == expected
        assert meta["uri"] == f"skill://jiro/{name}"


def test_every_skill_has_valid_yaml_frontmatter():
    for name in EXPECTED:
        content = skills._SKILLS[name]["content"]
        assert content.startswith("---\n")
        _, frontmatter, body = content.split("---", 2)
        parsed = yaml.safe_load(frontmatter)
        assert isinstance(parsed, dict)
        assert parsed["name"] == name
        assert parsed["description"]
        assert parsed["version"] == "1.0.0"
        assert body.lstrip().startswith("#")


def test_manifest_document_lists_all_digests():
    document = manifest_document()
    assert document["manifestVersion"] == skills.MANIFEST_VERSION
    assert document["algorithm"] == "sha256"
    names = {entry["name"] for entry in document["skills"]}
    assert names == EXPECTED
    for entry in document["skills"]:
        assert entry["manifest"] == manifest(skills._SKILLS[entry["name"]]["content"])


def test_get_skill_accepts_name_and_uri():
    by_name = get_skill({"name": "research"})
    by_uri = get_skill({"uri": "skill://jiro/research"})
    assert by_name["content"] == by_uri["content"]
    assert by_name["manifest"] == by_uri["manifest"]


def test_resource_read_accepts_uri_aliases():
    for uri in (
        "skill://jiro/research",
        "skill://jiro/research/SKILL.md",
        "skill://research/SKILL.md",  # legacy T2 form
    ):
        result = read_skill(uri)
        assert result is not None
        assert "# Research playbook" in result["contents"][0]["text"]


def test_unknown_uri_is_not_readable():
    assert read_skill("skill://jiro/nope") is None
    assert read_skill("skill://jiro/research/other.md") is None


def test_digest_changes_when_content_changes(monkeypatch):
    before = manifest(skills._SKILLS["research"]["content"])
    monkeypatch.setitem(
        skills._SKILLS["research"], "content",
        skills._SKILLS["research"]["content"] + "\nOne more rule.\n")
    after = manifest(skills._SKILLS["research"]["content"])
    assert before != after
    changed = manifest_document()
    entry = next(e for e in changed["skills"] if e["name"] == "research")
    assert entry["manifest"] == after


# --------------------------------------------------------------------- REST

def test_rest_index_returns_all_skills(client):
    response = client.get("/mcp/skills")
    assert response.status_code == 200
    body = response.json()
    assert len(body["skills"]) == 6
    assert {s["name"] for s in body["skills"]} == EXPECTED
    assert all(s["manifest"].startswith("sha256:") for s in body["skills"])


def test_rest_manifest_route_is_not_shadowed_by_skill_name(client):
    response = client.get("/mcp/skills/manifest")
    assert response.status_code == 200
    assert response.json()["manifestVersion"] == skills.MANIFEST_VERSION


def test_rest_raw_markdown_has_etag(client):
    response = client.get("/mcp/skills/research/SKILL.md")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text.startswith("---\n")
    assert response.headers["etag"] == f'"{manifest(response.text)}"'


def test_rest_unknown_skill_is_404(client):
    response = client.get("/mcp/skills/nope")
    assert response.status_code == 404
    assert response.json()["error"] == "unknown_skill"
    assert "research" in response.json()["available"]
