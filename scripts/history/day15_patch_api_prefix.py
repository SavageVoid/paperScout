#!/usr/bin/env python3
"""Make the bge query instruction a measured choice instead of a constant.

    python3 scripts/day15_patch_api_prefix.py --dry-run
    python3 scripts/day15_patch_api_prefix.py --apply

Why: the hybrid branch encoded `text` while the vector branch encoded
`QUERY_PREFIX + text`, so two arms were quietly running different searches. On
"trust among disagreeing models" the un-prefixed embedding put the target at
rank 2 and the prefixed one at rank 16 - a 14-place difference on the exact paper
we were trying to rescue. `EVAL.md` records the instruction as a null result on
paraphrases; this is a counter-example, and an accident is not evidence. So the
instruction becomes a parameter, echoed in the response, and both arms encode the
same way by default.

Four anchored edits. Each is applied only if its result is absent, so a second
run is a no-op:

  1. a `prefix` query parameter, default true
  2. the hybrid arm honours it (this is the bug: it ignored the prefix entirely)
  3. the vector arm honours it
  4. the echo reports what was actually sent to the encoder
"""

from __future__ import annotations

import argparse
import ast
import difflib
import pathlib

TARGET = pathlib.Path("src/docpulse/search/api.py")

HUNKS: list[tuple[str, str, str]] = [
    # 1. the parameter
    (
        "prefix: bool = Query(",
        """        rerank: bool = Query(
            False, description="re-score the top candidates with a cross-encoder"
        ),""",
        """        rerank: bool = Query(
            False, description="re-score the top candidates with a cross-encoder"
        ),
        prefix: bool = Query(
            True, description="apply the bge query instruction before encoding"
        ),""",
    ),
    # 2. the hybrid arm -- the actual bug
    (
        """                vector = query_encoder.encode(
                    f"{QUERY_PREFIX}{text}" if prefix else text
                )
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(
                    status_code=503, detail=f"encoder failed: {exc}"
                ) from exc
            # Both arms get the same width""",
        """                vector = query_encoder.encode(text)
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(
                    status_code=503, detail=f"encoder failed: {exc}"
                ) from exc
            # Both arms get the same width""",
        """                vector = query_encoder.encode(
                    f"{QUERY_PREFIX}{text}" if prefix else text
                )
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(
                    status_code=503, detail=f"encoder failed: {exc}"
                ) from exc
            # Both arms get the same width""",
    ),
    # 3. the vector arm
    (
        """                vector = query_encoder.encode(
                    f"{QUERY_PREFIX}{text}" if prefix else text
                )
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(
                    status_code=503, detail=f"encoder failed: {exc}"
                ) from exc
            # sort=updated re-orders""",
        """                vector = query_encoder.encode(f"{QUERY_PREFIX}{text}")
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(
                    status_code=503, detail=f"encoder failed: {exc}"
                ) from exc
            # sort=updated re-orders""",
        """                vector = query_encoder.encode(
                    f"{QUERY_PREFIX}{text}" if prefix else text
                )
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(
                    status_code=503, detail=f"encoder failed: {exc}"
                ) from exc
            # sort=updated re-orders""",
    ),
    # 4. the echo
    (
        '"query_prefix": {',
        """            "fusion": fusion_info,""",
        """            "fusion": fusion_info,
            "query_prefix": {
                "applied": bool(prefix),
                "text": QUERY_PREFIX if prefix else "",
            },""",
    ),
]

# if the hybrid patch was never applied, hang the echo off min_score instead
FALLBACK = (
    '"query_prefix": {',
    """            "min_score": min_score,""",
    """            "min_score": min_score,
            "query_prefix": {
                "applied": bool(prefix),
                "text": QUERY_PREFIX if prefix else "",
            },""",
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--path", default=str(TARGET))
    args = ap.parse_args()
    apply = args.apply and not args.dry_run

    p = pathlib.Path(args.path)
    if not p.exists():
        print(f"not found: {p}")
        return 1
    original = p.read_text()
    text = original

    for marker, old, new in HUNKS:
        if marker in text:
            print(f". already applied: {marker.splitlines()[0][:58]}")
            continue
        if text.count(old) == 1:
            text = text.replace(old, new, 1)
            print(f"+ {marker.splitlines()[0][:58]}")
            continue
        if marker == '"query_prefix": {' and text.count(FALLBACK[1]) == 1:
            text = text.replace(FALLBACK[1], FALLBACK[2], 1)
            print("+ echo (min_score anchor)")
            continue
        print(f"! anchor appears {text.count(old)}x, expected 1: {old.strip()[:70]!r}")
        print("  nothing written.")
        return 1

    if text == original:
        print("\nnothing to do.")
        return 0

    try:
        ast.parse(text)
    except SyntaxError as exc:
        print(f"\n! patched file does not parse: {exc}\n  nothing written.")
        return 1

    assert text.count("if prefix else text") == 2, "both arms must honour the flag"

    print()
    for line in difflib.unified_diff(
        original.splitlines(), text.splitlines(), "api.py", "api.py (patched)", lineterm="", n=1
    ):
        print(line)

    if apply:
        p.write_text(text)
        print(f"\nwritten: {p}")
    else:
        print("\nnothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
