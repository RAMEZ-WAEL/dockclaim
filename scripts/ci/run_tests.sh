#!/usr/bin/env bash
# Runs inside the test container: installs the addon in a fresh database and runs its tests.
# Fails on errors, failed assertions, zero discovered tests and skipped tests.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"

TAGS=${1:-/dock_claim}
DB=dockclaim_test
LOG=/artifacts/test.log

rm -rf /artifacts/tours
fresh_database "$DB"
echo "Running tests $TAGS (log: .artifacts/test.log)"
status=0
run_odoo -d "$DB" -i dock_claim --without-demo=True --test-tags "$TAGS" --stop-after-init \
    --screenshots=/artifacts/tours > "$LOG" 2>&1 || status=$?
grep -E " (ERROR|CRITICAL|WARNING) " -A25 "$LOG" | head -"${MAX_LINES:-150}" || true
python3 "$(dirname "$0")/check_test_log.py" "$LOG" "$status"
