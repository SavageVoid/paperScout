#!/usr/bin/env bash
# eval_gate.sh - score the running search API and fail on a retrieval regression.
#
#   make eval                        # against http://localhost:8090, the demo corpus
#   make eval EVAL_UPDATE=1          # record new baselines (a deliberate, reviewed change)
#   DOCPULSE_EVAL_PREFIX=off make eval   # a worse setting: should exit 1
#
# For each eval set in EVAL_SETS: run scripts/day8_eval.py into logs/eval/<set>.json,
# then compare it with eval/baselines/<set>.json, query by query
# (scripts/compare_eval.py --fail-on-regression). The baselines are measured on the
# demo corpus (make demo); against any other corpus the gate says "not comparable"
# instead of guessing. Demo scores are higher than full-corpus scores (fewer near
# neighbours) and are never mixed with them.
#
# Exit: 0 no regression, 1 a significant regression in some set, 2 not comparable
# (API down, request errors, different corpus or model, missing baseline).
#
# Environment:
#   EVAL_BASE      API to score (default http://localhost:8090)
#   EVAL_SETS      space-separated names under eval/ (default "golden paraphrase100")
#   EVAL_MODES     modes for every non-author query (default vector,keyword: the
#                  default mode and the exact-match arm; golden's own defaults too)
#   EVAL_UPDATE    1: write the runs as the new baselines instead of comparing
#   DOCPULSE_EVAL_PREFIX  on|off: force the query instruction (passed to day8_eval.py)
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2

BASE=${EVAL_BASE:-http://localhost:8090}
SETS=${EVAL_SETS:-golden paraphrase100}
MODES=${EVAL_MODES:-vector,keyword}
RUNS=logs/eval
mkdir -p "$RUNS" eval/baselines || exit 2

worst=0
for set in $SETS; do
    golden=eval/$set.json
    run=$RUNS/$set.json
    baseline=eval/baselines/$set.json
    [ -f "$golden" ] || { echo "eval: no $golden" >&2; exit 2; }

    echo "== $set"
    if ! python3 scripts/day8_eval.py --golden "$golden" --base "$BASE" --modes "$MODES" --json "$run" >"$RUNS/$set.log" 2>&1; then
        tail -5 "$RUNS/$set.log" >&2
        echo "eval: scoring $set failed (is the API up on $BASE?)" >&2
        exit 2
    fi
    grep '^|' "$RUNS/$set.log"

    if [ "${EVAL_UPDATE:-0}" = 1 ]; then
        cp "$run" "$baseline" && echo "eval: wrote $baseline"
        continue
    fi
    [ -f "$baseline" ] || { echo "eval: no baseline $baseline (run with EVAL_UPDATE=1 once)" >&2; exit 2; }

    python3 scripts/compare_eval.py "$baseline" "$run" --fail-on-regression --show 0 >"$RUNS/$set.compare.md"
    rc=$?
    if [ "$rc" -ne 0 ]; then
        # The paired table and, on a regression, the lost queries.
        sed -n '/^| kind | mode | n | both/,$p' "$RUNS/$set.compare.md"
    fi
    echo "eval: $set -> $(tail -1 "$RUNS/$set.compare.md" 2>/dev/null) (exit $rc)"
    [ "$rc" -gt "$worst" ] && worst=$rc
done
exit "$worst"
