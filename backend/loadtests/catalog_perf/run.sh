#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
bench="$PWD/loadtests/catalog_perf"
src="${CATALOG_SRC:-$PWD/services/catalog-service/src}"
obs="${OBS_SRC:-$PWD/libs/observability/src}"
out="${1:?output directory required}"
if [[ -e "$out" ]]; then
  echo "Use a new output directory to avoid mixing runs" >&2
  exit 2
fi
mkdir -p "$out"
image=${CATALOG_IMAGE:-pf-catalog-perf:local}
k6=grafana/k6:1.4.2
net="pf-bench-$$"
export POSTGRES_PASSWORD=$(openssl rand -hex 20)
export CATALOG_DATABASE_URL="postgresql+asyncpg://postgres:$POSTGRES_PASSWORD@db/postgres"
export CATALOG_READ_MODEL_DATABASE_URL=$CATALOG_DATABASE_URL
docker network create --internal "$net" >/dev/null
cleanup() {
  docker rm -f "$net-api" "$net-db" "$net-k6" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null
}
trap cleanup EXIT
docker run -d --network "$net" --network-alias db --name "$net-db" -e POSTGRES_PASSWORD \
  postgres:18-alpine -c shared_preload_libraries=pg_stat_statements >/dev/null
for i in {1..40}; do
  docker exec "$net-db" pg_isready -U postgres -h 127.0.0.1 >/dev/null && break
  sleep 1
done
db() { docker exec -i "$net-db" psql -X -At -U postgres -v ON_ERROR_STOP=1 "$@"; }
base=(--network "$net" -e CATALOG_DATABASE_URL -e CATALOG_READ_MODEL_DATABASE_URL
  -v "$obs:/srv/libs/observability/src:ro" -v "$src:/srv/services/catalog-service/src:ro" -v "$bench:/bench:ro")
docker run --rm "${base[@]}" "$image" python -m hosts.card_projector_migrator
db <"$bench/seed.sql"
control() {
  docker exec "$net-api" python -c 'import sys,urllib.request as u;print(u.urlopen("http://127.0.0.1:8000/_bench/"+sys.argv[1],data=b"",timeout=30).read().decode())' "$1"
}
load_cards() {
  docker run --rm --name "$net-k6" --network "$net" -v "$bench:/bench:ro" "$k6" \
    run --quiet --no-usage-report --vus "$1" --duration "$2" --summary-trend-stats "avg,p(50),p(95),p(99),max" \
    /bench/cards.js
}
for mode in ${MODES:-normal cpu heap}; do
  [[ $mode =~ ^(normal|heap|cpu)(-[a-zA-Z0-9_]+)?$ ]] || exit 2
  echo "Running $mode"
  docker run -d "${base[@]}" --name "$net-api" --network-alias api -e MODE="${mode%%-*}" \
    "$image" python /bench/server.py >/dev/null
  for i in {1..30}; do
    if docker exec "$net-api" python -c 'import urllib.request as u;u.urlopen("http://localhost:8000/health/ready",timeout=2)' 2>/dev/null; then break; fi
    if [[ "$i" == 30 ]]; then docker logs "$net-api" --tail 15; exit 1; fi
    sleep 1
  done
  load_cards 4 4s >"$out/$mode-warmup.json"
  db -c 'select pg_stat_statements_reset()' >/dev/null
  control start >/dev/null
  duration=${DURATION:-20s}
  if [[ $mode != normal* ]]; then duration=8s; fi
  load_cards "${VUS:-12}" "$duration" >"$out/$mode-k6.json"
  control stop >"$out/$mode.json"
  db -c "select calls,round(mean_exec_time::numeric,3),rows,left(query,80) from pg_stat_statements where query like '%FROM catalog_product_cards%' order by calls desc" >"$out/$mode-sql.txt"
  docker rm -f "$net-api" >/dev/null
done
