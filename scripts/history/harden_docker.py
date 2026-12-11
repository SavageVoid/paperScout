#!/usr/bin/env python3
"""Harden the DocPulse compose stack without reformatting it.

    python3 scripts/harden_docker.py            # dry run: print a unified diff, write nothing
    python3 scripts/harden_docker.py --apply    # write the changes

What it does, per file:

  * prepends an ``x-logging`` anchor (json-file, 10 MB x 3) if absent
  * adds ``logging: *default-logging`` to every service in that file
  * on ``searchapi`` only: adds a healthcheck that probes /health on port 8080
    *inside* the container, and — if the service has no ``depends_on`` yet —
    makes it wait for a *healthy* postgres rather than a merely started one

It is deliberately line-based: YAML round-tripping through a parser would
reflow your file and destroy the comments that document why each choice exists.
Anything it cannot insert safely (e.g. a searchapi block that already has its
own depends_on) is reported and left alone.
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

FILES = [
    "docker-compose.yml",
    "docker/compose/docker-compose.day3.yml",
    "docker/compose/docker-compose.day4.yml",
]

ANCHOR = """x-logging: &default-logging
  driver: json-file
  options:
    max-size: "10m"
    max-file: "3"

"""

LOGGING_LINE = "    logging: *default-logging\n"

HEALTHCHECK = """    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=5)"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s
"""

DEPENDS = """    depends_on:
      postgres:
        condition: service_healthy
"""

SERVICE_RE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*$")
TOP_RE = re.compile(r"^\S")


def service_blocks(lines: list[str]) -> dict[str, tuple[int, int]]:
    """Map service name -> (start, end) line indices, within the services: mapping."""
    start = None
    for i, ln in enumerate(lines):
        if ln.rstrip() == "services:":
            start = i
            break
    if start is None:
        return {}

    end = len(lines)
    for j in range(start + 1, len(lines)):
        if TOP_RE.match(lines[j]) and lines[j].strip():
            end = j
            break

    blocks: dict[str, tuple[int, int]] = {}
    cur = None
    cur_start = None
    for j in range(start + 1, end):
        m = SERVICE_RE.match(lines[j])
        if m:
            if cur is not None:
                blocks[cur] = (cur_start, j)
            cur, cur_start = m.group(1), j
    if cur is not None:
        blocks[cur] = (cur_start, end)
    return blocks


def patch(path: Path) -> tuple[str, str, list[str]]:
    text = path.read_text()
    lines = text.splitlines(keepends=True)
    notes: list[str] = []

    if "x-logging:" not in text:
        # keep the file's own header comments at the top
        at = 0
        while at < len(lines) and (lines[at].lstrip().startswith("#") or not lines[at].strip()):
            at += 1
        lines.insert(at, ANCHOR)
        notes.append("+ x-logging anchor")

    blocks = service_blocks(lines)
    if not blocks:
        return text, text, [f"! {path}: no services: block found, skipped"]

    # insert from the bottom so earlier line numbers stay valid
    for name in sorted(blocks, key=lambda n: blocks[n][0], reverse=True):
        start, end = blocks[name]
        body = "".join(lines[start:end])

        if "logging:" not in body:
            lines.insert(start + 1, LOGGING_LINE)
            end += 1
            body = "".join(lines[start:end])
            notes.append(f"+ logging -> {name}")

        if name != "searchapi":
            continue

        if "healthcheck:" not in body:
            lines.insert(start + 1, HEALTHCHECK)
            end += len(HEALTHCHECK.splitlines(keepends=True))
            body = "".join(lines[start:end])
            notes.append("+ healthcheck -> searchapi")
        else:
            notes.append("= searchapi already has a healthcheck")

        if "depends_on:" not in body:
            lines.insert(start + 1, DEPENDS)
            notes.append("+ depends_on: postgres(service_healthy) -> searchapi")
        else:
            notes.append(
                "! searchapi already declares depends_on: left untouched - "
                "add `condition: service_healthy` under its postgres entry by hand"
            )

    return text, "".join(lines), notes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write the changes")
    ap.add_argument("--root", default=".", help="repo root (default: .)")
    args = ap.parse_args()

    root = Path(args.root)
    changed = 0
    for rel in FILES:
        p = root / rel
        if not p.exists():
            print(f"skip   {rel}  (not found)")
            continue
        old, new, notes = patch(p)
        if old == new:
            print(f"ok     {rel}  (nothing to do)")
            continue
        changed += 1
        print(f"\n=== {rel}")
        for n in notes:
            print(f"  {n}")
        diff = difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
            n=3,
        )
        sys.stdout.writelines(diff)
        if args.apply:
            p.write_text(new)

    if args.apply and changed:
        print(f"\n{changed} file(s) written. Now run:")
        print("  docker compose config -q && echo 'config valid'")
    elif not args.apply:
        print(f"\n{changed} file(s) would change. Nothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
