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

clone_database() {
    createdb -T "$DB" "$1"
    cp -r "/var/lib/odoo/filestore/$DB" "/var/lib/odoo/filestore/$1"
}

check_reseed_and_update() {
    DB=$1
    snapshot > /tmp/before
    odoo_shell -d "$DB" < "$ROOT/demo/seed.py"
    snapshot > /tmp/after
    diff /tmp/before /tmp/after || fail "seeding twice changed the data"
    echo "ok: seeding twice changes nothing"

    run_odoo -d "$DB" -u dock_claim --stop-after-init --log-level=warn
    snapshot > /tmp/after
    diff /tmp/before /tmp/after || fail "the module update changed the data"
    [ "$(query "SELECT count(*) FROM dock_claim WHERE description = 'edited by a user'")" = 1 ] \
        || fail "a user edit was lost"
    echo "ok: a module update keeps the data"
}

check_translation_template() {
    cat > /tmp/i18n.conf <<EOF
[options]
addons_path = /mnt/extra-addons
db_host = $PGHOST
db_user = $PGUSER
db_password = $PGPASSWORD
log_level = warn
EOF
    odoo i18n export -c /tmp/i18n.conf -d "$1" -l pot -o /tmp/dock_claim.pot dock_claim
    cp /tmp/dock_claim.pot /artifacts/dock_claim.pot
    diff <(strip_dates "$ROOT/addons/dock_claim/i18n/dock_claim.pot") <(strip_dates /tmp/dock_claim.pot) >/dev/null \
        || fail "i18n/dock_claim.pot is outdated, copy .artifacts/dock_claim.pot over it"
    echo "ok: the translation template is current"
}

strip_dates() { grep -v -E '^"(POT-Creation-Date|PO-Revision-Date)' "$1"; }

check_uninstall() {
    DB=$1
    local orders
    orders=$(query "SELECT count(*) FROM purchase_order")
    echo "env['ir.module.module'].search([('name', '=', 'dock_claim')]).button_immediate_uninstall()" \
        | odoo_shell -d "$DB"
    [ "$(query "SELECT state FROM ir_module_module WHERE name = 'dock_claim'")" = uninstalled ] \
        || fail "still installed"
    [ -z "$(query "SELECT tablename FROM pg_tables WHERE tablename LIKE 'dock_claim%'")" ] \
        || fail "tables were left behind"
    [ -z "$(query "SELECT column_name FROM information_schema.columns WHERE column_name LIKE 'dock_claim%'")" ] \
        || fail "columns were left behind"
    [ "$(query "SELECT count(*) FROM purchase_order")" = "$orders" ] || fail "native documents were deleted"
    echo "ok: uninstalling removes the addon and keeps native documents"
}

fresh_database "$DB"
step "Install and seed"
run_odoo -d "$DB" -i dock_claim --without-demo=True --stop-after-init --log-level=warn
odoo_shell -d "$DB" < "$ROOT/demo/seed.py"
query "UPDATE dock_claim SET description = 'edited by a user' WHERE id = (SELECT min(id) FROM dock_claim)"

step "Independent checks on copies of that database"
pids=()
for check in reseed_and_update translation_template uninstall; do
    clone_database "${DB}_$check"
    "check_$check" "${DB}_$check" &
    pids+=($!)
done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
[ "$failed" = 0 ] || fail "see above"
echo "PASS"
