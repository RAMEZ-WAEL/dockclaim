# shellcheck shell=bash
# Shared by the scripts that run inside the test container.
export LANG=C.UTF-8
# Artifacts belong to the container user. Let the user on the host delete them.
umask 000
# shellcheck disable=SC2153 # set by compose.test.yaml
export PGHOST=$HOST PGUSER=$USER PGPASSWORD=$PASSWORD

run_odoo() {
    odoo --addons-path=/mnt/extra-addons --db_host="$HOST" --db_user="$USER" --db_password="$PASSWORD" \
        --http-interface=0.0.0.0 "$@"
}

odoo_shell() {
    odoo shell --addons-path=/mnt/extra-addons --db_host="$HOST" --db_user="$USER" --db_password="$PASSWORD" \
        --no-http --log-level=warn "$@"
}

fresh_database() {
    dropdb --if-exists "$1"
    createdb "$1"
}

# Install, seed and serve a database for a check that needs a browser. Sets ROOT, BASE_URL and DEMO_PASSWORD.
start_seeded_server() {
    ROOT=$(cd "$(dirname "$0")/../.." && pwd)
    export DEMO_PASSWORD=browser-check BASE_URL=http://localhost:8069
    fresh_database "$1"
    run_odoo -d "$1" -i dock_claim --without-demo=True --stop-after-init --log-level=error
    odoo_shell -d "$1" < "$ROOT/demo/seed.py"
    run_odoo -d "$1" --max-cron-threads=0 --log-level=warn &
    # shellcheck disable=SC2064 # the process id is known now
    trap "kill $!" EXIT
    curl --silent --fail --retry 60 --retry-delay 1 --retry-all-errors "$BASE_URL/web/health" >/dev/null
}
