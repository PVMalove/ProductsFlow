#!/usr/bin/env bash
# No network or credentials: route Git to a local bare repository and stub gh.
set -euo pipefail
script="$(pwd)/ci/gitops-pr.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export PF_SERVICE=catalog PF_ENV=dev BRANCH_NAME=master CHANGE_ID='' PF_TAG=sha-test PF_REPO=example/catalog
cd "$tmp"
git init --quiet --bare -b master remote
git init --quiet -b master checkout
printf '#!/bin/sh\necho "$@" > "%s/pr"\n' "$tmp" >gh
chmod +x gh
export PATH="$tmp:$PATH"
cd checkout
git config "url.file://$tmp/remote.insteadOf" https://github.com/PVMalove/ProductsFlow.git
git config user.name tester
git config user.email test@example.org
mkdir -p backend/services/catalog-service/helm/catalog
cd backend
file=services/catalog-service/helm/catalog/values-dev.yaml
echo before > "$file"
git add "$file"
git commit -qm initial
git push -q "$tmp/remote" HEAD:master
base=$(git rev-parse HEAD)
bash "$script"
test ! -e "$tmp/pr"
echo after > "$file"
echo unrelated > local
git add local
CHANGE_ID=123 bash "$script" && exit 1
bash "$script"
grep -q -- "--base master --head gitops/catalog-dev-$base" "$tmp/pr"
test "$(git rev-parse HEAD)" = "$base"
test "$(git --git-dir="$tmp/remote" diff --name-only master "gitops/catalog-dev-$base")" = "backend/$file"
git commit -qm stale
if bash "$script"; then exit 1; fi
