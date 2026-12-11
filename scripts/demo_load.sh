#!/usr/bin/env bash
# demo_load.sh - load the demo corpus into a fresh stack and start the search API.
#
#   make init && make demo
#
# Downloads the demo dump named in demo/manifest.json (a GitHub release asset),
# checks its sha256, starts Postgres, loads the dump into docpulse_embed, starts
# the search API and waits for /readyz. Minutes, not the days a full harvest takes.
#
# It refuses to touch a database that already holds vectors: compose.env pins the
# project name, so on a machine that also runs the real stack this would otherwise
# address the real corpus. Loading the demo twice is a no-op.
#
# Exit: 0 ready, 1 refused (database not empty) or not ready in time, 2 setup
# problem (no .env, download or checksum failed, load failed).
#
# Environment:
#   DEMO_DUMP        use this local file instead of downloading (still checksummed)
#   SEARCH_PUBLISH   host port of the API (default 8090)
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2

say() { printf 'demo: %s\n' "$*"; }
die() { printf 'demo: error: %s\n' "$1" >&2; exit "${2:-2}"; }

[ -f .env ] || die "no .env - run 'make init' first"
[ -f demo/manifest.json ] || die "demo/manifest.json is missing"

field() { python3 -c 'import json,sys; print(json.load(open("demo/manifest.json"))[sys.argv[1]])' "$1"; }
ASSET=$(field asset) URL=$(field url) SHA=$(field sha256) N_PAPERS=$(field n_papers) FP=$(field model_fp)
DUMP=${DEMO_DUMP:-data/demo/$ASSET}
PORT=${SEARCH_PUBLISH:-8090}

pg_user=$(sed -n 's/^POSTGRES_USER=//p' .env | tail -1)
pg_user=${pg_user:-postgres}

# -- 1. the dump ------------------------------------------------------------
if [ ! -f "$DUMP" ]; then
    say "downloading $ASSET"
    mkdir -p "$(dirname -- "$DUMP")" || exit 2
    curl -fL --retry 3 -o "$DUMP.part" "$URL" || { rm -f "$DUMP.part"; die "download failed: $URL"; }
    mv "$DUMP.part" "$DUMP"
fi
got=$(sha256sum "$DUMP" | cut -d' ' -f1)
[ "$got" = "$SHA" ] || die "checksum mismatch for $DUMP (got ${got:0:16}, manifest ${SHA:0:16}); delete it and retry"
say "dump ok: $DUMP ($N_PAPERS papers)"

# -- 2. postgres ------------------------------------------------------------
docker compose up -d postgres >/dev/null || die "could not start postgres"
for _ in $(seq 1 60); do
    docker compose exec -T postgres pg_isready -U "$pg_user" -q 2>/dev/null && break
    sleep 2
done
docker compose exec -T postgres pg_isready -U "$pg_user" -q || die "postgres did not become ready"

pg() { docker compose exec -T postgres psql -U "$pg_user" -X -A -t -v ON_ERROR_STOP=1 "$@"; }

if [ "$(pg -d postgres -c "SELECT 1 FROM pg_database WHERE datname = 'docpulse_embed'")" != "1" ]; then
    pg -d postgres -c 'CREATE DATABASE docpulse_embed' >/dev/null || die "could not create docpulse_embed"
fi

# -- 3. load, unless something is already there ---------------------------------
existing=$(pg -d docpulse_embed -c "SELECT CASE WHEN to_regclass('public.paper_embeddings') IS NULL THEN '' ELSE (SELECT count(*) || ' ' || coalesce(min(model_fp), '') FROM paper_embeddings) END")
if [ -z "$existing" ]; then
    say "loading into docpulse_embed"
    gunzip -c "$DUMP" | pg -d docpulse_embed -q >/dev/null || die "load failed"
elif [ "$existing" = "$N_PAPERS $FP" ]; then
    say "demo corpus already loaded"
else
    die "docpulse_embed already holds data (${existing% *} vectors) - not the demo corpus.
      Refusing to load over it. For a separate demo stack on this machine use another
      project and ports: make demo COMPOSE_PROJECT_NAME=docpulse-demo POSTGRES_PORT=5442 SEARCH_PUBLISH=8095" 1
fi

# -- 4. the API -------------------------------------------------------------
say "starting the search API (the first build downloads torch, a few minutes)"
SEARCH_PUBLISH=$PORT docker compose up -d --build searchapi || die "could not start searchapi"
code=000
for _ in $(seq 1 150); do
    code=$(curl -s -o /dev/null -m 3 -w '%{http_code}' "http://localhost:$PORT/readyz" 2>/dev/null || echo 000)
    [ "$code" = 200 ] && break
    sleep 2
done
if [ "$code" != 200 ]; then
    curl -s "http://localhost:$PORT/readyz" 2>/dev/null | head -c 400; echo
    die "API not ready on :$PORT (last status $code)" 1
fi
curl -s "http://localhost:$PORT/health" | python3 -c 'import json, sys
d = json.load(sys.stdin)
print("demo: ready -", d["n_vectors"], "vectors, model_matches=" + str(d["model_matches"]).lower())'
say "try: curl 'http://localhost:$PORT/v1/search?q=sparse+attention&limit=3'"
say "scores on this corpus are higher than full-corpus scores (fewer near neighbours)"
