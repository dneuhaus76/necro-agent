#!/usr/bin/env python3
"""Bump the VERSION file and commit it.

Usage:
    python3 scripts/release.py            # bump PATCH (last segment) by 1
    python3 scripts/release.py --dry-run  # print only, no write/commit

Files listed in .release-sync (repo root, one path per line) also get the old
version string replaced - keeps README badges and embedded versions fresh.

The workflow .github/workflows/docker-publish.yml reacts to a VERSION change
on main: build + push Docker image and tag the release. So this script is the
whole release flow: bump -> commit -> (you) push.
"""
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def read_version() -> str:
    text = (REPO / "VERSION").read_text().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", text):
        sys.exit(f"release: unexpected VERSION content: {text!r}")
    return text


def bump(version: str) -> str:
    # PATCH stays 3-digit zero-padded (project convention, see necro.py).
    major, minor, patch = version.split(".")
    return f"{major}.{minor}.{int(patch) + 1:03d}"


def main() -> None:
    dry_run = "--dry-run" in sys.argv[1:]
    old = read_version()
    new = bump(old)

    if dry_run:
        print(f"dry-run: {old} -> {new}")
        return

    (REPO / "VERSION").write_text(new + "\n")
    # Sync every file listed in .release-sync (literal replacement of old -> new).
    sync_list = REPO / ".release-sync"
    if sync_list.exists():
        for rel in sync_list.read_text().splitlines():
            f = REPO / rel.strip()
            if not rel.strip() or not f.exists():
                continue
            text = f.read_text()
            if old not in text:
                print(f"release: WARN: {old} not found in {rel}")
                continue
            f.write_text(text.replace(old, new))

    subprocess.run(["git", "add", "VERSION"] + (
        [l.strip() for l in sync_list.read_text().splitlines() if l.strip()]
        if sync_list.exists() else []), cwd=REPO, check=True)
    subprocess.run(
        ["git", "commit", "-m", f"release v{new}"], cwd=REPO, check=True
    )
    print(f"released {old} -> {new}; push to trigger the Docker workflow")


if __name__ == "__main__":
    main()