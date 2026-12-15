#!/usr/bin/env bash
set -euo pipefail

case "$PF_SERVICE" in
    catalog) target=(--target sqlserver_runtime) ;;
    storefront) target=() ;;
    identity|inventory|order|support) target=(--target runtime) ;;
    *) echo "Unsupported service" >&2; exit 1 ;;
esac

directory="services/$PF_SERVICE-service"
chart="$directory/helm/$PF_SERVICE"
docker build "${target[@]}" -f "$directory/Dockerfile" -t "$PF_REPO:$PF_TAG" .
for profile in dev prod; do
    options=(--values "$chart/values-$profile.yaml"
             --set-string "image.repository=$PF_REPO" --set-string "image.tag=$PF_TAG")
    helm lint "$chart" --strict "${options[@]}"
    helm template "$PF_SERVICE" "$chart" "${options[@]}" > /dev/null
done
