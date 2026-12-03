#!/usr/bin/env bash
# Populate a cache with only the pinned federal and California TY25 fixtures,
# plus the upstream README and CANARY.txt, which carry the evaluation notice.
set -euo pipefail
cd "$(dirname "$0")/.."
cache=.cache/tax-calc-bench-ty25
revision=$(sed -nE 's/^REVISION = "([[:xdigit:]]{40})"$/\1/p' taxcalcbench_pe/corpus.py)
test -n "$revision"
patterns() {
  cat <<'PATTERNS'
/CANARY.txt
/LICENSE
/README.md
/tax_calc_bench/*.py
/tax_calc_bench/ty25/test_data/ty25-us-*/
/tax_calc_bench/ty25/test_data/ty25-ca-*/
PATTERNS
}
if [[ ! -e "$cache" ]]; then
  mkdir -p .cache
  staging=$(mktemp -d .cache/fetch.XXXXXX)
  trap 'rm -rf -- "$staging"' EXIT
  git -C "$staging" init --quiet
  git -C "$staging" remote add origin https://github.com/column-tax/tax-calc-bench.git
  git -C "$staging" config remote.origin.promisor true
  git -C "$staging" config remote.origin.partialclonefilter blob:none
  patterns | git -C "$staging" sparse-checkout set --no-cone --stdin
  git -C "$staging" fetch --depth 1 --filter=blob:none origin "$revision"
  git -C "$staging" checkout --quiet --detach FETCH_HEAD
  mv "$staging" "$cache"
fi
test "$(git -C "$cache" rev-parse HEAD)" = "$revision"
# A cache made before the notice files joined the patterns gains them here.
if [[ ! -f "$cache/README.md" || ! -f "$cache/CANARY.txt" ]]; then
  patterns | git -C "$cache" sparse-checkout set --no-cone --stdin
fi
test -f "$cache/README.md" && test -f "$cache/CANARY.txt"
