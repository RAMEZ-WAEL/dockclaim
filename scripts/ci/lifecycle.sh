#!/usr/bin/env bash
# Checks what a test suite inside one installed database cannot see: seeding twice, updating the module with data in
# it, translation template, and a clean uninstall.
set -euo pipefail
# shellcheck source=scripts/ci/common.sh
. "$(dirname "$0")/common.sh"
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
DB=dockclaim_lifecycle
export DEMO_PASSWORD=lifecycle-check

step() { echo "==> $*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
query() { psql -qtAX -d "$DB" -c "$1"; }

# Everything a second run could duplicate or overwrite.
snapshot() {
    query "SELECT 'claim', name, state, document_state, amount_company, amount_recovered FROM dock_claim ORDER BY id"
    query "SELECT 'order', name, state FROM purchase_order ORDER BY id"
    query "SELECT 'transfer', name, state FROM stock_picking ORDER BY id"
    query "SELECT 'journal entry', id, name, state, amount_total FROM account_move ORDER BY id"
    query "SELECT 'loss', quantity, reason FROM dock_claim_loss ORDER BY id"
    query "SELECT 'user', login, active FROM res_users ORDER BY id"
    query "SELECT 'activities', count(*) FROM mail_activity"
}

fresh_database "$DB"
step "Install"
run_odoo -d "$DB" -i dock_claim --without-demo=True --stop-after-init --log-level=warn

step "Seed"
odoo_shell -d "$DB" < "$ROOT/demo/seed.py"
query "UPDATE dock_claim SET description = 'edited by a user' WHERE id = (SELECT min(id) FROM dock_claim)"
snapshot > /tmp/before

step "Seed again"
odoo_shell -d "$DB" < "$ROOT/demo/seed.py"
snapshot > /tmp/after
diff /tmp/before /tmp/after || fail "seeding twice changed the data"

step "Update the module with data in it"
run_odoo -d "$DB" -u dock_claim --stop-after-init --log-level=warn
snapshot > /tmp/after
diff /tmp/before /tmp/after || fail "the module update changed the data"
[ "$(query "SELECT count(*) FROM dock_claim WHERE description = 'edited by a user'")" = 1 ] || fail "a user edit was lost"

step "Compare the translation template"
run_odoo -d "$DB" --modules=dock_claim --i18n-export=/tmp/dock_claim.pot --log-level=warn 2>/dev/null \
    || odoo i18n export -d "$DB" --addons-path=/mnt/extra-addons --db_host="$HOST" --db_user="$USER" \
        --db_password="$PASSWORD" -l pot -o /tmp/dock_claim.pot dock_claim
cp /tmp/dock_claim.pot /artifacts/dock_claim.pot
strip_dates() { grep -v -E '^"(POT-Creation-Date|PO-Revision-Date)' "$1"; }
diff <(strip_dates "$ROOT/addons/dock_claim/i18n/dock_claim.pot") <(strip_dates /tmp/dock_claim.pot) >/dev/null \
    || fail "i18n/dock_claim.pot is outdated, copy .artifacts/dock_claim.pot over it"

step "Uninstall"
orders=$(query "SELECT count(*) FROM purchase_order")
echo "env['ir.module.module'].search([('name', '=', 'dock_claim')]).button_immediate_uninstall()" | odoo_shell -d "$DB"
[ "$(query "SELECT state FROM ir_module_module WHERE name = 'dock_claim'")" = uninstalled ] || fail "still installed"
[ -z "$(query "SELECT tablename FROM pg_tables WHERE tablename LIKE 'dock_claim%'")" ] || fail "tables were left behind"
[ -z "$(query "SELECT column_name FROM information_schema.columns WHERE column_name LIKE 'dock_claim%'")" ] \
    || fail "columns were left behind"
[ "$(query "SELECT count(*) FROM purchase_order")" = "$orders" ] || fail "native documents were deleted"
echo "PASS"
