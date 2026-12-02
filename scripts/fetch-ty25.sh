#!/usr/bin/env bash
# Populate a cache with only the pinned federal and California TY25 fixtures.
set -euo pipefail
cd "$(dirname "$0")/.."
cache=.cache/tax-calc-bench-ty25
revision=$(sed -nE 's/^REVISION = "([[:xdigit:]]{40})"$/\1/p' taxcalcbench_pe/corpus.py)
test -n "$revision"
if [[ ! -e "$cache" ]]; then
  mkdir -p .cache
  staging=$(mktemp -d .cache/fetch.XXXXXX)
  trap 'rm -rf -- "$staging"' EXIT
  git -C "$staging" init --quiet
  git -C "$staging" remote add origin https://github.com/column-tax/tax-calc-bench.git
  git -C "$staging" config remote.origin.promisor true
  git -C "$staging" config remote.origin.partialclonefilter blob:none
  git -C "$staging" sparse-checkout set --no-cone --stdin <<'PATTERNS'
/LICENSE
/tax_calc_bench/*.py
/tax_calc_bench/ty25/test_data/ty25-us-*/
/tax_calc_bench/ty25/test_data/ty25-ca-*/
PATTERNS
  git -C "$staging" fetch --depth 1 --filter=blob:none origin "$revision"
  git -C "$staging" checkout --quiet --detach FETCH_HEAD
  mv "$staging" "$cache"
fi
test "$(git -C "$cache" rev-parse HEAD)" = "$revision"
