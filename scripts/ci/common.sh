# Shared by the scripts that run inside the test container.
export PGHOST=$HOST PGUSER=$USER PGPASSWORD=$PASSWORD

run_odoo() {
    odoo --addons-path=/mnt/extra-addons --db_host="$HOST" --db_user="$USER" --db_password="$PASSWORD" "$@"
}

odoo_shell() {
    odoo shell --addons-path=/mnt/extra-addons --db_host="$HOST" --db_user="$USER" --db_password="$PASSWORD" \
        --no-http --log-level=warn "$@"
}

fresh_database() {
    dropdb --if-exists "$1"
    createdb "$1"
}
