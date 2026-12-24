#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
python3 -u "$(dirname "$0")/mutants.py" | tee /artifacts/mutants.txt
