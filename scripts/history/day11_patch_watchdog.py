#!/usr/bin/env python3
"""Make the watchdog notice a timer that RUNS but FAILS.

    python3 scripts/day11_patch_watchdog.py            # dry run
    python3 scripts/day11_patch_watchdog.py --apply

Why: `logs/embed_new.log` on Zoro contains a dozen runs that each appended
`error: could not read row counts from the database`. Every one of them refreshed
the file's mtime, so a freshness check alone called that timer healthy while it
had embedded nothing for days. Fresh is not the same as working.

Two new signals, both cheap:

  * `logs/embed_new.status` - written by the cron line (`echo "exit=$? ..."`), so
    the exit code survives; a log line cannot be rewritten after the fact.
  * the last non-empty log line, for installations that predate the status file.

Idempotent: refuses if the marker is already present, refuses if the anchor is
missing, and prints every line it changes before writing.
"""

from __future__ import annotations

import argparse
import pathlib

TARGET = pathlib.Path("scripts/watchdog.sh")

OLD = """if [ ! -f "$EMBED_LOG" ]; then
    p+=("timer-never-ran")
else
    age_m=$(( ($(date +%s) - $(stat -c %Y "$EMBED_LOG")) / 60 ))
    [ "$age_m" -ge "$TIMER_M" ] && p+=("timer-stale: last write ${age_m}m ago")
fi"""

NEW = """STATUS=${DOCPULSE_TIMER_STATUS:-logs/embed_new.status}
if [ ! -f "$EMBED_LOG" ]; then
    p+=("timer-never-ran")
else
    age_m=$(( ($(date +%s) - $(stat -c %Y "$EMBED_LOG")) / 60 ))
    [ "$age_m" -ge "$TIMER_M" ] && p+=("timer-stale: last write ${age_m}m ago")

    # Freshness is not success. A timer that errors still appends a line, which
    # refreshes mtime -- so the log's age says nothing about whether anything was
    # embedded. Trust the recorded exit code first, the last log line second.
    if [ -f "$STATUS" ]; then
        if ! grep -q '^exit=0' "$STATUS" 2>/dev/null; then
            p+=("timer-failing: $STATUS says $(tail -1 "$STATUS")")
        fi
    else
        last=$(grep -v '^[[:space:]]*$' "$EMBED_LOG" 2>/dev/null | tail -1)
        case "$last" in
            *[Ee]rror*|*Traceback*) p+=("timer-failing: ${last:0:120}") ;;
        esac
    fi
fi"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--path", default=str(TARGET))
    args = ap.parse_args()

    p = pathlib.Path(args.path)
    if not p.exists():
        print(f"not found: {p}")
        return 1
    text = p.read_text()

    if "timer-failing:" in text:
        print(". already applied")
        return 0
    if OLD not in text:
        print("anchor not found - is this the watchdog that was pasted on Zoro?")
        print('looked for the block beginning: if [ ! -f "$EMBED_LOG" ]; then')
        return 1

    print("- old timer block:")
    for line in OLD.splitlines():
        print("   " + line)
    print("+ new timer block:")
    for line in NEW.splitlines():
        print("   " + line)

    if args.apply:
        p.write_text(text.replace(OLD, NEW, 1))
        print(f"\nwritten: {p}")
    else:
        print("\nnothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
