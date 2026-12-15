#!/usr/bin/env bash
# Run from backend/ after rendering and linting the selected values file.
set -euo pipefail
case "${PF_SERVICE:?}" in
    catalog|identity|inventory|order|storefront|support) ;;
    *) exit 2 ;;
esac
case "${PF_ENV:?}" in dev|prod) ;; *) exit 2 ;; esac
[[ "${BRANCH_NAME:-}" == master && -z "${CHANGE_ID:-}" ]] || exit 2
[[ "${PF_TAG:?}" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || exit 2
file="services/$PF_SERVICE-service/helm/$PF_SERVICE/values-$PF_ENV.yaml"
git ls-files --error-unmatch -- "$file" >/dev/null
git diff --quiet HEAD -- "$file" && exit 0
repo=PVMalove/ProductsFlow
remote="https://github.com/$repo.git"
base=$(git rev-parse HEAD)
branch="gitops/$PF_SERVICE-$PF_ENV-$base"
title="chore($PF_SERVICE): update $PF_ENV image to $PF_TAG"
auth=(-c credential.helper= -c 'credential.helper=!gh auth git-credential')
export GIT_TERMINAL_PROMPT=0
latest=$(git "${auth[@]}" ls-remote --exit-code "$remote" refs/heads/master)
if [[ "${latest%%[[:space:]]*}" != "$base" ]]; then
    echo 'Stale build: master changed, rebuild before opening a GitOps PR' >&2
    exit 1
fi
# Use an isolated index. Leave the Jenkins checkout and its staged files intact.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export GIT_INDEX_FILE="$tmp/index"
git read-tree "$base"
git add -- "$file"
tree=$(git write-tree)
commit=$(git -c user.name=jenkins-ci -c user.email=jenkins-ci@productsflow.local \
    commit-tree "$tree" -p "$base" -m "$title")
git "${auth[@]}" push "$remote" "$commit:refs/heads/$branch"
gh pr create --repo "$repo" --base master --head "$branch" --title "$title" \
    --body "Image $PF_REPO:$PF_TAG built from $base. Review the rendered values before merging."
