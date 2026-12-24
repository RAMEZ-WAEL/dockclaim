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
