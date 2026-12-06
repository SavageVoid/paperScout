#!/usr/bin/env bash
# watchdog.sh - shout when the corpus stops keeping up.
#
#   bash scripts/watchdog.sh              # one check, exit 1 if anything is wrong
#   bash scripts/watchdog.sh --self-test  # exercise the state machine offline
#
# Written because the system keeps *detecting* faults correctly and doing nothing
# about them: 26 days of unembedded papers, a guard that blocked after a legitimate
# model swap, a timer erroring into a log, an API that never reconnected. Each was
# visible to something; none was visible to *you*. This is the outside observer.
#
# It alerts on CHANGE, not on every run: going bad alerts once, staying bad is
# quiet, recovering alerts once. Otherwise a 30-minute cron becomes 48 messages a
# day and gets filtered, which is how the original problem hid.
#
# Exit: 0 healthy, 1 problems present, 2 could not check.
#
# Environment:
#   DOCPULSE_HEALTH_URL   default http://localhost:8090/health
#   DOCPULSE_EMBED_STATUS default logs/embed_new.status ("<utc> rc=<code>")
#   DOCPULSE_STALE_HOURS  oldest acceptable age of the newest vector (default 3)
#   DOCPULSE_TIMER_MIN    oldest acceptable finished timer run, minutes (default 90)
#   DOCPULSE_STATE        state file (default /tmp/docpulse-watchdog.state)
#   DOCPULSE_BACKUP_HOURS oldest acceptable finished backup, hours (default 26)
#   DOCPULSE_DRILL_HOURS  oldest acceptable finished restore drill, hours (default 192)
#   DOCPULSE_DAG_HOURS    oldest acceptable successful run of the ingest DAG, hours
#                         (default 50: daily at 00:00 UTC, plus a late start)
#   DOCPULSE_PG_USER      database user (default docpulse)
#   DOCPULSE_PG_DB        database (default docpulse_embed)
#   compose files and project name come from compose.env
#   DOCPULSE_ALERT_CMD    shell command; the message arrives on stdin
#   DOCPULSE_WEBHOOK      URL; the message is POSTed as {"text": ...} (a Slack
#                         incoming webhook takes exactly that)
#   DOCPULSE_WEBHOOK_FILE file holding that URL on its first line, used when
#                         DOCPULSE_WEBHOOK is unset (default
#                         ~/.config/docpulse/slack_webhook). The URL is a secret:
#                         keep it there, mode 600, not in git or the crontab.
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2

HEALTH_URL=${DOCPULSE_HEALTH_URL:-http://localhost:8090/health}
EMBED_STATUS=${DOCPULSE_EMBED_STATUS:-logs/embed_new.status}
STALE_HOURS=${DOCPULSE_STALE_HOURS:-3}
TIMER_MIN=${DOCPULSE_TIMER_MIN:-90}
BACKUP_HOURS=${DOCPULSE_BACKUP_HOURS:-26}
DRILL_HOURS=${DOCPULSE_DRILL_HOURS:-192}
DAG_HOURS=${DOCPULSE_DAG_HOURS:-50}
DAG_ID=${DOCPULSE_DAG_ID:-arxiv_bronze_ingest}
STATE=${DOCPULSE_STATE:-/tmp/docpulse-watchdog.state}
LOG=${DOCPULSE_WATCHDOG_LOG:-logs/watchdog.log}
mkdir -p "$(dirname -- "$LOG")" 2>/dev/null

log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" >>"$LOG"; }

WEBHOOK_FILE=${DOCPULSE_WEBHOOK_FILE:-$HOME/.config/docpulse/slack_webhook}
if [ -z "${DOCPULSE_WEBHOOK:-}" ] && [ -r "$WEBHOOK_FILE" ]; then
    DOCPULSE_WEBHOOK=$(head -n 1 -- "$WEBHOOK_FILE" | tr -d '[:space:]')
    case "$(stat -c %a -- "$WEBHOOK_FILE")" in
        600|400) ;;
        *) log "warning: $WEBHOOK_FILE is readable by others; chmod 600 it" ;;
    esac
fi

# --- facts ----------------------------------------------------------------
# Each check appends a problem string "<code>: <detail>", or nothing when healthy.
# Only the code is remembered between runs (see problem_key): the detail carries
# live numbers - ages, lags - that change every tick for one unchanged fault.

problems=()
facts=()

check_health() {
    local body
    body=$(curl -sS --max-time 10 "$HEALTH_URL" 2>/dev/null)
    if [ -z "$body" ]; then
        problems+=("health-unreachable: $HEALTH_URL did not answer")
        return
    fi
    local verdict
    verdict=$(printf '%s' "$body" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    print("health-unparseable"); raise SystemExit
bits = []
if not d.get("ok"):                     bits.append("health-not-ok")
if d.get("db") not in (None, "up"):     bits.append("db-down")
if d.get("model_matches") is False:     bits.append("model-mismatch")
print(" ".join(bits))
print("vectors=%s" % d.get("n_vectors"), file=sys.stderr)
' 2>>"$LOG")
    for b in $verdict; do problems+=("$b"); done
}

check_counts() {
    local out papers vectors newest
    out=$(docker compose exec -T postgres psql -U "${DOCPULSE_PG_USER:-docpulse}" -d "${DOCPULSE_PG_DB:-docpulse_embed}" -tAc "
        select (select count(*) from paper_meta)
             , (select count(*) from paper_embeddings)
             , coalesce(extract(epoch from now() - max(embedded_at)), 1e12)::bigint
          from paper_embeddings;" 2>/dev/null)
    if [ -z "$out" ]; then
        problems+=("counts-unreadable: could not query the database")
        return
    fi
    IFS='|' read -r papers vectors age_s <<<"$out"
    facts+=("papers=$papers" "vectors=$vectors" "newest_vector_age_h=$(awk -v s="${age_s:-0}" 'BEGIN{printf "%.1f", s/3600}')")
    local lag=$((papers - vectors))
    if [ "$lag" -gt 0 ]; then
        local age_h
        age_h=$(awk -v s="${age_s:-0}" 'BEGIN{printf "%d", s/3600}')
        if [ "$age_h" -ge "$STALE_HOURS" ]; then
            problems+=("starving: $lag papers have no vector and the newest vector is ${age_h}h old (limit ${STALE_HOURS}h)")
        fi
    fi
}

check_timer() {
    # The status file, not the log: embed_new.sh logs on failure too, so a log
    # that is fresh every 30 minutes can belong to a timer failing every 30 minutes.
    if [ ! -f "$EMBED_STATUS" ]; then
        problems+=("timer-never-ran: $EMBED_STATUS does not exist")
        return
    fi
    local age_min rc
    age_min=$(( ( $(date +%s) - $(stat -c %Y "$EMBED_STATUS") ) / 60 ))
    rc=$(grep -Eo 'rc=[0-9]+' "$EMBED_STATUS" | tail -1 | cut -d= -f2)
    facts+=("timer_age_min=$age_min" "timer_rc=${rc:-?}")
    if [ "$age_min" -ge "$TIMER_MIN" ]; then
        problems+=("timer-stale: last finished timer run was ${age_min}m ago (limit ${TIMER_MIN}m)")
    fi
    if [ -z "$rc" ]; then
        problems+=("timer-status-unreadable: no rc= in $EMBED_STATUS")
    elif [ "$rc" -ne 0 ]; then
        problems+=("timer-failing: last timer run exited rc=$rc (see logs/embed_new.log)")
    fi
}

check_job() {  # check_job <name> <status file> <max age hours>: "<utc> rc=<code>" files
    local name="$1" file="$2" max_h="$3" age_h rc
    if [ ! -f "$file" ]; then
        problems+=("$name-never-ran: $file does not exist")
        return
    fi
    age_h=$(( ( $(date +%s) - $(stat -c %Y "$file") ) / 3600 ))
    rc=$(grep -Eo 'rc=[0-9]+' "$file" | tail -1 | cut -d= -f2)
    facts+=("${name}_age_h=$age_h" "${name}_rc=${rc:-?}")
    if [ "$age_h" -ge "$max_h" ]; then
        problems+=("$name-stale: last finished $name was ${age_h}h ago (limit ${max_h}h)")
    fi
    if [ -z "$rc" ]; then
        problems+=("$name-status-unreadable: no rc= in $file")
    elif [ "$rc" -ne 0 ]; then
        problems+=("$name-failing: last $name exited rc=$rc (see logs/$name.log)")
    fi
}

check_dag() {
    # papers == vectors says nothing when *both* stop growing: from 2026-11-22 the
    # ingest DAG failed ten scheduled runs in a row and every other check stayed green.
    # Airflow's own run table is the truth about whether new papers are arriving.
    local out last_state n_failed ok_age_s
    out=$(docker compose exec -T postgres psql -U "${DOCPULSE_PG_USER:-docpulse}" -d airflow -tAc "
        with r as (select state, coalesce(end_date, start_date) as t from dag_run
                    where dag_id = '$DAG_ID' and run_type = 'scheduled'),
             ok as (select max(end_date) t from dag_run
                     where dag_id = '$DAG_ID' and state = 'success')
        select coalesce((select state from r order by t desc nulls last limit 1), 'none')
             , (select count(*) from r where state = 'failed'
                  and r.t > coalesce((select t from ok), '-infinity'))
             , coalesce(extract(epoch from now() - (select t from ok))::bigint, -1);" 2>/dev/null)
    if [ -z "$out" ]; then
        problems+=("dag-unreadable: could not read $DAG_ID runs from the airflow database")
        return
    fi
    IFS='|' read -r last_state n_failed ok_age_s <<<"$out"
    local ok_age_h=$(( ok_age_s < 0 ? -1 : ok_age_s / 3600 ))
    facts+=("dag_last=$last_state" "dag_failed_since_ok=$n_failed" "dag_ok_age_h=$ok_age_h")
    if [ "$last_state" = "failed" ]; then
        problems+=("dag-failing: the last scheduled $DAG_ID run failed; $n_failed failed since the last success (airflow UI: task logs)")
    fi
    if [ "$ok_age_h" -lt 0 ] || [ "$ok_age_h" -ge "$DAG_HOURS" ]; then
        problems+=("dag-stale: no successful $DAG_ID run for ${ok_age_h}h (limit ${DAG_HOURS}h); no new papers are arriving")
    fi
}

check_backups() {
    check_job backup "${DOCPULSE_BACKUP_STATUS:-logs/backup.status}" "$BACKUP_HOURS"
    check_job restore_drill "${DOCPULSE_DRILL_STATUS:-logs/restore_drill.status}" "$DRILL_HOURS"
}

check_containers() {
    local id state
    id=$(docker compose ps -q searchapi 2>/dev/null | head -1)
    [ -n "$id" ] && state=$(docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' "$id" 2>/dev/null)
    case "${state:-}" in
        running/healthy) : ;;
        "")              problems+=("container-missing: no searchapi container in project $COMPOSE_PROJECT_NAME") ;;
        *)               problems+=("container-unhealthy: searchapi is $state") ;;
    esac
}

# --- state machine --------------------------------------------------------
# alert once when the set of problems changes, and once when it clears.

run_checks() {
    problems=(); facts=()
    check_health
    check_counts
    check_timer
    check_dag
    check_backups
    check_containers
}

emit() {   # emit <message>
    local msg="$1"
    log "ALERT $msg"
    printf '%s\n' "$msg" >&2
    if [ -n "${DOCPULSE_ALERT_CMD:-}" ]; then
        printf '%s\n' "$msg" | eval "$DOCPULSE_ALERT_CMD" || log "alert command failed"
    fi
    if [ -n "${DOCPULSE_WEBHOOK:-}" ]; then
        python3 -c 'import json,sys; print(json.dumps({"text": sys.stdin.read()}))' <<<"$msg" \
            | curl -sS --fail --max-time 10 -X POST -H 'Content-Type: application/json' \
                   --data-binary @- "$DOCPULSE_WEBHOOK" >/dev/null 2>&1 \
            || log "webhook post failed"
    fi
}

problem_key() {   # the codes of the current problems, sorted: "starving;timer-stale;"
    printf '%s\n' "${problems[@]:-}" | sed '/^$/d; s/:.*//' | sort -u | tr '\n' ';'
}

decide() {   # decide <previous-state> ; echoes: alert|recovered|quiet|ok
    local prev="$1" now
    now=$(problem_key)
    if [ -z "$now" ]; then
        [ -n "$prev" ] && echo "recovered" || echo "ok"
        return
    fi
    [ "$now" = "$prev" ] && echo "quiet" || echo "alert"
}

if [ "${1:-}" = "--self-test" ]; then
    # scripted transitions, no docker or network needed
    st=""
    fail=0
    trial() {  # trial <name> <problems...> -- <expected>
        local name="$1"; shift
        local list=()
        while [ "$1" != "--" ]; do list+=("$1"); shift; done
        shift
        problems=("${list[@]:-}")
        local got; got=$(decide "$st")
        if [ "$got" = "$1" ]; then
            printf '  PASS  %-28s -> %s\n' "$name" "$got"
        else
            printf '  FAIL  %-28s -> %s (expected %s)\n' "$name" "$got" "$1"; fail=1
        fi
        st=$(problem_key)
    }
    trial "healthy, first run"            -- ok
    trial "goes bad"       "starving: x"  -- alert
    trial "still bad"      "starving: x"  -- quiet
    trial "same code, new detail" "starving: 6548 papers, 5h old" -- quiet
    trial "detail changes again"  "starving: 6548 papers, 6h old" -- quiet
    trial "second symptom" "timer-stale"  -- alert
    trial "timer starts failing" "starving: y" "timer-stale" "timer-failing: rc=1" -- alert
    trial "failing, ages tick"   "starving: z" "timer-stale: 121m" "timer-failing: rc=1" -- quiet
    trial "heals"                         -- recovered
    trial "healthy again"                 -- ok
    exit "$fail"
fi

prev=""
[ -f "$STATE" ] && prev=$(cat "$STATE")
run_checks
verdict=$(decide "$prev")
printf '%s\n' "$(problem_key)" > "$STATE"

case "$verdict" in
    alert)
        emit "DocPulse: ${#problems[@]} problem(s) — ${problems[*]}"
        log "state=alert ${facts[*]:-}"
        exit 1
        ;;
    recovered)
        emit "DocPulse: recovered — all checks green (${facts[*]:-})"
        log "state=recovered"
        exit 0
        ;;
    quiet)
        log "state=quiet ${problems[*]}"
        log "facts ${facts[*]:-}"
        exit 1
        ;;
    *)
        log "state=ok ${facts[*]:-}"
        exit 0
        ;;
esac
