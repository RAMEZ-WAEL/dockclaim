#!/usr/bin/env bash
# Measures the balance query on a synthetic volume and prints the plan of the lookup the workflow guard does.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DB=dockclaim_bench
export DEMO_PASSWORD=bench BENCH_LINES=${1:-100000}

fresh_database "$DB"
run_odoo -d "$DB" -i dock_claim --without-demo=True --stop-after-init --log-level=error
odoo_shell -d "$DB" < "$ROOT/demo/seed.py"
odoo_shell -d "$DB" < "$ROOT/scripts/ci/bench.py" | tee /artifacts/bench.txt
