#!/usr/bin/env python
"""Fail if a built Jiro image is larger than the release budget.

Usage:
    python scripts/check_image_size.py --image jirosearch:0.6.1
    python scripts/check_image_size.py --image jirosearch:0.6.1 --limit-mb 500

Exit codes:
    0  image is within budget
    1  image is over budget
    2  docker is unavailable or the image does not exist
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

DEFAULT_LIMIT_MB = 500.0


def image_size_bytes(image: str) -> int:
    docker = shutil.which("docker")
    if docker is None:
        raise RuntimeError("docker is not installed or not on PATH")
    completed = subprocess.run(
        [docker, "image", "inspect", "--format", "{{json .Size}}", image],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout).strip()
        raise RuntimeError(f"docker image inspect failed for {image}: {message}")
    return int(json.loads(completed.stdout.strip()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="jirosearch:latest")
    parser.add_argument("--limit-mb", type=float, default=DEFAULT_LIMIT_MB)
    args = parser.parse_args(argv)

    try:
        size = image_size_bytes(args.image)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    size_mb = size / (1024 * 1024)
    status = "ok" if size_mb <= args.limit_mb else "OVER BUDGET"
    print(f"{args.image}: {size_mb:.1f} MB ({status}, limit {args.limit_mb:.0f} MB)")
    return 0 if size_mb <= args.limit_mb else 1


if __name__ == "__main__":
    raise SystemExit(main())
