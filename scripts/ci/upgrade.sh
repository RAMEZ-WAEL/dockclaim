#!/usr/bin/env bash
# Installs and seeds the previous release, replaces the addon by the current code, updates it, and compares every record.
# Argument: the ZIP of the previous release inside the container.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DB=dockclaim_upgrade
WORK=$(mktemp -d)
CURRENT=/mnt/extra-addons
PREVIOUS=$WORK/release/dockclaim/addons
export DEMO_PASSWORD=upgrade-check

step() { echo "==> $*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
query() { psql -qtAX -d "$DB" -c "$1"; }
# The later --addons-path wins over the one in run_odoo.
with_addons() { local path=$1; shift; "$@" --addons-path="$path" -d "$DB"; }
version_in() { sed -n 's/.*"version": "\(.*\)".*/\1/p' "$1/dock_claim/__manifest__.py"; }
installed_version() { query "SELECT latest_version FROM ir_module_module WHERE name = 'dock_claim'"; }

# Tables of the addon and the native documents it works with.
tables() {
    query "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND (tablename LIKE 'dock_claim%' OR tablename IN
        ('purchase_order', 'purchase_order_line', 'stock_picking', 'stock_move', 'stock_move_line', 'account_move',
         'account_move_line', 'account_partial_reconcile', 'mail_activity')) ORDER BY 1"
}

# One file per table with the columns the previous release had. New columns are not a change, a lost one is.
save_columns() {
    local table
    for table in $(tables); do
        query "SELECT string_agg(quote_ident(column_name), ', ' ORDER BY ordinal_position)
                 FROM information_schema.columns
                WHERE table_name = '$table' AND column_name NOT IN ('write_date', 'write_uid')" > "$WORK/columns/$table"
    done
}
save_records() {
    local file table
    mkdir -p "$1"
    for file in "$WORK"/columns/*; do
        table=$(basename "$file")
        psql -qX -v ON_ERROR_STOP=1 -d "$DB" \
            -c "COPY (SELECT $(cat "$file") FROM $table ORDER BY 1, 2) TO STDOUT CSV HEADER" > "$1/$table.csv" \
            || fail "$table lost a column or was removed"
    done
}
# What users see, read through the ORM: calculated states, amounts and balances.
save_figures() { with_addons "$1" odoo_shell < "$ROOT/scripts/ci/upgrade_figures.py" > "$2/figures.txt"; }

[ -f "${1:-}" ] || fail "the ZIP of the previous release is missing"
mkdir -p "$WORK/release" "$WORK/columns"
python3 -I -m zipfile -e "$1" "$WORK/release"
[ -f "$PREVIOUS/dock_claim/__manifest__.py" ] || fail "the ZIP holds no dockclaim/addons/dock_claim"

step "Install and seed release $(version_in "$PREVIOUS")"
fresh_database "$DB"
with_addons "$PREVIOUS" run_odoo -i dock_claim --without-demo=True --stop-after-init --log-level=warn
with_addons "$PREVIOUS" odoo_shell < "$WORK/release/dockclaim/demo/seed.py"
save_columns
save_records "$WORK/before"
save_figures "$PREVIOUS" "$WORK/before"
[ "$(wc -l < "$WORK/before/dock_claim.csv")" -gt 1 ] || fail "the previous release was seeded without claims"
echo "version $(installed_version): $(($(cat "$WORK"/before/dock_claim*.csv | wc -l))) rows of claim data"

step "Update to version $(version_in "$CURRENT")"
with_addons "$CURRENT" run_odoo -u dock_claim --stop-after-init --log-level=info > /artifacts/upgrade.log 2>&1 \
    || { tail -30 /artifacts/upgrade.log; fail "the update stopped"; }
! grep -E ' (WARNING|ERROR|CRITICAL) ' /artifacts/upgrade.log || fail "the update logged a problem"
echo "ok: updated to $(installed_version) without a warning"

save_records "$WORK/after"
save_figures "$CURRENT" "$WORK/after"
diff -r "$WORK/before" "$WORK/after" || fail "the update changed existing records"
echo "ok: unchanged: $(cd "$WORK/before" && for file in *.csv; do echo -n "$(($(wc -l < "$file") - 1)) ${file%.csv}, "; done)and all figures"

with_addons "$CURRENT" odoo_shell <<'EOF_PYTHON'
approved = env["dock.claim"].search([("workflow_state", "=", "approved")])
complete = approved.filtered(lambda claim: claim.document_state != "missing")
assert complete, "no approved claim to check"
tables = ["stock.picking", "stock.move", "account.move", "account.move.line"]
count = lambda: [env[model].search_count([]) for model in tables]
before = count()
complete._ensure_documents()
env.flush_all()
assert count() == before, f"the repair created documents: {before} became {count()}"
env.cr.rollback()
print(f"ok: the repair creates nothing for {len(complete)} approved claims with complete documents")
EOF_PYTHON
echo "PASS"
