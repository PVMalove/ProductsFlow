#!/usr/bin/env bash
set -euo pipefail
case "${PF_SERVICE:?}" in
  catalog|identity|inventory|order|storefront|support) ;;
  *) echo "Unknown service" >&2; exit 2 ;;
esac
report="loadtest-$PF_SERVICE.json"
rm -f "$report"
: "${BASE_URL:?}" "${BEARER_TOKEN:?}"
export LOAD_WRITES=false
exec k6 run --summary-export "$report" "loadtests/k6/$PF_SERVICE.js"
