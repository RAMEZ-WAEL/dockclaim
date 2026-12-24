#!/usr/bin/env bash
# Static checks. Runs every check and fails at the end if one of them failed.
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
failed=0

check() {
    local title=$1
    shift
    if output=$("$@" 2>&1); then
        echo "PASS  $title"
    else
        printf 'FAIL  %s\n%s\n' "$title" "$output"
        failed=1
    fi
}

export RUFF_CACHE_DIR=/tmp/ruff PYTHONDONTWRITEBYTECODE=1 PYLINTHOME=/tmp/pylint

check "ruff lint" ruff check .
check "ruff format" ruff format --check .
check "pylint-odoo" pylint --rcfile=.pylintrc addons/dock_claim
check "well-formed XML" python3 -c '
import pathlib
from lxml import etree
files = sorted(pathlib.Path("addons").rglob("*.xml"))
assert files, "no XML file found"
for path in files:
    etree.parse(path)
'
check "shellcheck" shellcheck -x scripts/dockclaim scripts/ci/*.sh
check "actionlint" actionlint .github/workflows/ci.yml
check "no secrets or personal paths" python3 scripts/ci/check_public_files.py
exit $failed
