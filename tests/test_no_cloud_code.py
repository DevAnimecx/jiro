"""Guardrail: the self-hosted package stays free of cloud and billing code.

The literal word "cloud" cannot be banned: the Hacker News engine talks to
``firebaseio.com`` and the SSRF filter mentions cloud metadata endpoints. This
test targets the things that would actually bring a hosted SaaS path back:
cloud SDK imports, billing SDKs, hosted credential files and the old premium
package.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "jiro"

FORBIDDEN_MODULES = (
    "firebase_admin",
    "stripe",
    "supabase",
    "jiro.cloud",
    "jiro_cloud",
    "jiro_premium",
)

FORBIDDEN_TEXT = (
    "firebase_admin",
    "jiro.cloud",
    "jiro_cloud",
    "jiro_premium",
    "cloud.json",
    "Pro subscription",
)


def _python_files() -> list[Path]:
    return sorted(PACKAGE.rglob("*.py"))


def test_package_has_no_cloud_or_billing_imports() -> None:
    offenders: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in FORBIDDEN_MODULES:
                        offenders.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module in FORBIDDEN_MODULES:
                    offenders.append(f"{path}: from {node.module} import ...")
    assert not offenders, "\n".join(offenders)


def test_package_has_no_cloud_or_premium_references() -> None:
    offenders: list[str] = []
    for path in _python_files():
        text = path.read_text(encoding="utf-8")
        for needle in FORBIDDEN_TEXT:
            if needle in text:
                offenders.append(f"{path}: {needle}")
    assert not offenders, "\n".join(offenders)


def test_dependency_manifests_do_not_reintroduce_cloud_sdks() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    for package in ("firebase-admin", "stripe", "supabase"):
        assert package not in pyproject, f"{package} is a cloud dependency"

    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "CLOUD_" not in dockerfile, "Docker build arguments must not carry cloud keys"


def test_premium_package_is_gone() -> None:
    assert not (ROOT / "jiro_premium").exists()
