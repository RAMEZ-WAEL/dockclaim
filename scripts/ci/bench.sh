#!/usr/bin/env bash
# Measures the addon on growing synthetic volumes. Arguments: the numbers of order lines, smallest first.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
export BENCH_LINES=${*:-10000 100000 500000}

# The server stays up during the measurements: wkhtmltopdf fetches the stylesheet of the claim notice from it.
start_seeded_server dockclaim_bench
psql -qd dockclaim_bench -c 'CREATE EXTENSION pg_stat_statements'
odoo_shell -d dockclaim_bench < "$ROOT/scripts/ci/bench.py"
python3 "$ROOT/scripts/ci/bench_charts.py"
