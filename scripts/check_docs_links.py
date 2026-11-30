#!/usr/bin/env python3
"""Fail on broken relative links in tracked Markdown files.

External links are not fetched: CI should not depend on the network. The check
covers relative file links, root-relative links, images and HTML href/src.

    python scripts/check_docs_links.py
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

SKIP_PARTS = {
    ".git", "node_modules", ".next", "dist", "build", ".hypothesis",
    ".pytest_cache", ".ruff_cache", ".mypy_cache", "docs/v0.4.0", "blog",
}
EXTERNAL_PREFIXES = ("http://", "https://", "mailto:", "tel:", "data:", "#")
MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HTML_LINK = re.compile(r"(?:href|src)=\"([^\"]+)\"")
FENCE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE = re.compile(r"`[^`]*`")


def tracked_markdown(root: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--", "*.md"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8")
        files = [root / p for p in out.split("\0") if p]
        return [p for p in files if p.exists()]
    except Exception:
        return sorted(root.rglob("*.md"))


def should_skip(path: Path, root: Path) -> bool:
    rel = path.relative_to(root).as_posix()
    return any(part in rel for part in SKIP_PARTS)


def clean_target(target: str) -> str:
    target = target.strip().strip("<>")
    target = unquote(target.split("#", 1)[0].split("?", 1)[0])
    return target


def check_file(path: Path, root: Path) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = FENCE.sub("", text)
    text = INLINE_CODE.sub("", text)
    missing: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        targets = MARKDOWN_LINK.findall(line) + HTML_LINK.findall(line)
        for raw in targets:
            target = clean_target(raw)
            if not target or target.startswith(EXTERNAL_PREFIXES):
                continue
            if target.startswith("{") or target.startswith("$"):
                continue
            base = root if target.startswith("/") else path.parent
            candidate = (base / target.lstrip("/")).resolve()
            try:
                candidate.relative_to(root.resolve())
            except ValueError:
                continue
            if not candidate.exists():
                missing.append((lineno, raw))
    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    broken = 0
    for path in tracked_markdown(root):
        if should_skip(path, root):
            continue
        for lineno, target in check_file(path, root):
            print(f"{path.relative_to(root).as_posix()}:{lineno}: missing {target}")
            broken += 1
    if broken:
        print(f"\n{broken} broken link(s)")
        return 1
    print("all relative links resolve")
    return 0


if __name__ == "__main__":
    sys.exit(main())
