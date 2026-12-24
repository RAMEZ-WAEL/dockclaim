#!/usr/bin/env bash
# Accessibility check of a seeded demo in a disposable stack.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
start_seeded_server dockclaim_a11y
python3 -u "$ROOT/scripts/ci/a11y.py"
