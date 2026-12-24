"""Clone the seeded order lines with their bill lines and receipt moves in SQL, then time the queries users wait for.

The clones are for reading only: they skip the ORM and are not meant to be valid business documents.
"""

import os
import statistics
import time

from odoo.tools import SQL

from odoo.addons.dock_claim.models.dock_claim_exposure import SHORTAGE_DOMAIN

LINES = int(os.environ["BENCH_LINES"])
RUNS = 5
cr = env.cr


def columns(table):
    cr.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = %s AND is_generated = 'NEVER'", [table]
    )
    return [name for (name,) in cr.fetchall()]


def clone(table, where, replace):
    """Insert ``factor`` copies of the matching rows. ``replace`` maps columns to SQL using ``src`` and ``n``."""
    names = columns(table)
    values = [replace.get(name, f'src."{name}"') for name in names]
    cr.execute(
        f'INSERT INTO {table} ({", ".join(chr(34) + name + chr(34) for name in names)}) '
        f"SELECT {', '.join(values)} FROM {table} src CROSS JOIN generate_series(1, %s) n WHERE {where}",
        [factor],
    )
    return cr.rowcount


def measure(label, function):
    durations = []
    # Three runs are enough for a query that takes seconds.
    while len(durations) < 3 or (len(durations) < RUNS and sum(durations) < 5000):
        env.invalidate_all()
        start = time.perf_counter()
        function()
        durations.append((time.perf_counter() - start) * 1000)
    print(f"{label:<58} median {statistics.median(durations):8.1f} ms   max {max(durations):8.1f} ms")


STEP = 1000  # a clone of row 7 made in round 3 has the id 3007
for table in ("purchase_order_line", "account_move_line", "stock_move"):
    cr.execute(f"SELECT max(id) FROM {table}")
    assert cr.fetchone()[0] < STEP, f"{table}: ids of clones would collide"
lines = env["purchase.order.line"].search([("order_id.state", "=", "purchase")])
factor = LINES // len(lines)
with_offset = {"id": f"src.id + n * {STEP}", "purchase_line_id": f"src.purchase_line_id + n * {STEP}"}
matching = f"src.purchase_line_id IN ({', '.join(map(str, lines.ids))})"
cr.execute("SET session_replication_role = replica")
# One order in fifty keeps its problem. In all others everything billed arrived.
usual = "MOD(n, 50) != 0"
clone(
    "purchase_order_line",
    f"src.id IN ({', '.join(map(str, lines.ids))})",
    {
        "id": f"src.id + n * {STEP}",
        "qty_received": f"CASE WHEN {usual} THEN src.qty_invoiced ELSE src.qty_received END",
    },
)
clone("account_move_line", matching, {**with_offset, "dock_claim_allocation_id": "NULL"})
clone(
    "stock_move",
    matching,
    {**with_offset, "dock_claim_line_id": "NULL", "state": f"CASE WHEN {usual} THEN 'done' ELSE src.state END"},
)
cr.execute("SET session_replication_role = origin")
cr.commit()
cr.connection.autocommit = True
cr.execute("VACUUM ANALYZE")
cr.connection.autocommit = False

for table in ("purchase_order_line", "account_move_line", "stock_move"):
    cr.execute(f"SELECT count(*) FROM {table}")
    print(f"{table:<30} {cr.fetchone()[0]:>10,} rows")

Exposure = env["dock.claim.exposure"]
some_lines = lines[:3]
claim = env["dock.claim"].search([("state", "=", "submitted")], limit=1)
companies = env["res.company"].search([]).ids
Claim = env["dock.claim"].with_context(allowed_company_ids=companies)

print()
measure("Workflow guard: balances of 3 order lines", lambda: Exposure._get_balances(some_lines))
measure("Complete quantity check of one claim", claim._check_quantities)
complete = [("shortage_balance", ">", 0)]
assert Exposure.search_count(complete) == Exposure.search_count(SHORTAGE_DOMAIN), "the prefilter hides shortages"
cr.execute("SHOW jit")
print(f"PostgreSQL JIT is {cr.fetchone()[0]}, as in both Compose files")
print(f"{Exposure.search_count(SHORTAGE_DOMAIN):,} lines are short")
measure("Shortage list without the prefilter: count", lambda: Exposure.search_count(complete))
cr.execute("SET jit = on")
measure("Shortage list with JIT, the PostgreSQL default: count", lambda: Exposure.search_count(SHORTAGE_DOMAIN))
cr.execute("SET jit = off")
measure("Shortage list: count", lambda: Exposure.search_count(SHORTAGE_DOMAIN))
measure("Shortage list: first page", lambda: Exposure.search(SHORTAGE_DOMAIN, limit=80).mapped("shortage_balance"))
measure("Complete overview", Claim.get_overview)

query = Exposure._search([("id", "in", some_lines.ids)])
cr.execute(SQL("EXPLAIN (ANALYZE, COSTS OFF) %s", query.select()))
print("\nPlan of the guard lookup")
print("\n".join(row[0] for row in cr.fetchall()))
