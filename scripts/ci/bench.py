"""Measure the addon on growing copies of the demo data. Run by ``make bench`` through ``odoo shell``.

The copies are made in SQL and skip the ORM: they fill the tables with a realistic mix, and are only read. Every
business step works on an order of its own that went through the native buttons, runs as the user of the matching role,
and is rolled back, so each run starts from the same state.
"""

import json
import os
import pathlib
import platform
import statistics
import subprocess
import threading
import time

from odoo import Command, release
from odoo.modules import get_manifest
from odoo.tools import SQL

from odoo.addons.dock_claim.models.dock_claim_exposure import SHORTAGE_DOMAIN

VOLUMES = sorted({int(lines) for lines in os.environ["BENCH_LINES"].split()})
ARTIFACTS = pathlib.Path("/artifacts")
RUNS = 7
ENOUGH_MS = 6000  # after this much time three runs have to do
MEMORY_FOR_LARGE_GB = 3  # below this, volumes above 100,000 lines are left out
MB = 1024 * 1024

# Parents first. In copies, every foreign key between these tables points to the copy of the same round.
COPIED = [
    "purchase_order",
    "purchase_order_line",
    "stock_picking",
    "stock_move",
    "account_move",
    "account_move_line",
    "dock_claim",
    "dock_claim_line",
    "dock_claim_allocation",
    "dock_claim_loss",
]
STEP = 1000  # the copy of row 7 made in round 3 has the id 3007
FIRST_NEW_ID = 1_000_000_000  # records made through the ORM stay clear of the copies
# One round in fifty keeps the problems and the claims of the demo. In all others everything billed arrived.
USUAL = "MOD(n, 50) != 0"
ONLY_IF_USUAL = {
    ("purchase_order_line", "qty_received"): "src.qty_invoiced",
    ("stock_move", "state"): "'done'",
}
UNIQUE_NAMES = {"purchase_order", "stock_picking", "account_move", "dock_claim"}
# Copied bills must not influence the numbering of new ones.
FIXED = {("account_move", "sequence_prefix"): "NULL", ("account_move", "sequence_number"): "0"}

cr = env.cr


def rows(query, *params):
    cr.execute(query, params)
    return cr.fetchall()


def value(query, *params):
    return rows(query, *params)[0][0]


# ----------------------------------------------------------------------
# Volume
# ----------------------------------------------------------------------


def references(table):
    """Columns with a foreign key to a copied table, and that table."""
    return dict(
        rows(
            """SELECT att.attname, con.confrelid::regclass::text
                 FROM pg_constraint con
                 JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = con.conkey[1]
                WHERE con.contype = 'f' AND con.conrelid = %s::regclass AND con.confrelid::regclass::text = ANY(%s)""",
            table,
            COPIED,
        )
    )


def copy_rows(table, first_round, last_round):
    names = [
        name
        for (name,) in rows(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s AND is_generated = 'NEVER'", table
        )
    ]
    targets = references(table)

    def expression(name):
        source = f'src."{name}"'
        if (table, name) in FIXED:
            return FIXED[table, name]
        if (table, name) in ONLY_IF_USUAL:
            return f"CASE WHEN {USUAL} THEN {ONLY_IF_USUAL[table, name]} ELSE {source} END"
        if name == "name" and table in UNIQUE_NAMES:
            return f"{source} || '-' || n"
        if name == "id" or name in targets:
            moved = f"{source} + n * {STEP}"
            # Usual rounds have no claims to point to.
            to_claim = targets.get(name, "").startswith("dock_claim")
            return f"CASE WHEN {USUAL} THEN NULL ELSE {moved} END" if to_claim else moved
        return source

    kept = f"AND NOT ({USUAL})" if table.startswith("dock_claim") else ""
    cr.execute(
        f'INSERT INTO "{table}" ({", ".join(f"{chr(34)}{name}{chr(34)}" for name in names)}) '
        f"SELECT {', '.join(map(expression, names))} "
        f'FROM "{table}" src CROSS JOIN generate_series(%s, %s) n WHERE src.id < {STEP} {kept}',
        [first_round, last_round],
    )


def grow(lines):
    """Add copies until there are about ``lines`` order lines. ``rounds`` were made before."""
    global rounds  # noqa: PLW0603
    wanted = max(rounds, round(lines / original_lines) - 1)
    start = time.monotonic()
    cr.execute("SET session_replication_role = replica")
    for table in COPIED:
        copy_rows(table, rounds + 1, wanted)
    cr.execute("SET session_replication_role = origin")
    cr.commit()
    rounds = wanted
    cr.connection.autocommit = True
    cr.execute("VACUUM ANALYZE")
    cr.connection.autocommit = False
    print(f"\n{lines:,} order lines: copied in {time.monotonic() - start:.0f}s", flush=True)


# ----------------------------------------------------------------------
# Measuring
# ----------------------------------------------------------------------


def finish_request():
    """What a web request does before its commit."""
    env.flush_all()
    cr.precommit.run()


def measure(name, function, prepare=lambda: None):
    """Time ``function(prepare())`` several times and add the result to the current volume.

    Every run begins without records in the ORM cache, as a web request does, and ends with a rollback.
    """
    env.registry.clear_all_caches()
    thread = threading.current_thread()
    durations, sql_ms = [], []
    while len(durations) < 3 or (len(durations) < RUNS and sum(durations) < ENOUGH_MS):
        argument = prepare()
        finish_request()
        env.invalidate_all()
        cr.execute("SELECT pg_stat_statements_reset()")
        queries, thread.query_count, thread.query_time = cr.sql_log_count, 0, 0
        start = time.perf_counter()
        function(argument)
        finish_request()
        durations.append((time.perf_counter() - start) * 1000)
        sql_ms.append(thread.query_time * 1000)
        queries = cr.sql_log_count - queries
        cr.rollback()
        env.invalidate_all()
    slowest = rows(
        """SELECT total_exec_time, calls, left(regexp_replace(query, '\\s+', ' ', 'g'), 300) FROM pg_stat_statements
            WHERE dbid = (SELECT oid FROM pg_database WHERE datname = current_database())
            ORDER BY total_exec_time DESC LIMIT 3"""
    )
    result = {
        "name": name,
        "runs": len(durations),
        "first_ms": round(durations[0], 1),
        "median_ms": round(statistics.median(durations), 1),
        "max_ms": round(max(durations), 1),
        "sql_ms": round(statistics.median(sql_ms), 1),
        "queries": queries,
        "slowest_statements": [{"ms": round(ms, 1), "calls": calls, "sql": sql} for ms, calls, sql in slowest],
    }
    volume["measures"].append(result)
    print(f"  {name:<48}{result['median_ms']:>10,.1f} ms{result['queries']:>6} queries", flush=True)


def with_setting(setting, new, function):
    """``function`` with a PostgreSQL setting that ends with the transaction, so with the run."""

    def run(argument):
        cr.execute(f"SET LOCAL {setting} = {new}")
        function(argument)

    return run


def reset_peak_memory():
    pathlib.Path("/proc/self/clear_refs").write_text("5")


def memory_mb(path, field):
    line = next(line for line in pathlib.Path(path).read_text().splitlines() if line.startswith(field))
    return int(line.split()[1]) // 1024


# ----------------------------------------------------------------------
# The records the business steps work on
# ----------------------------------------------------------------------


def demo(key):
    return env.ref(f"dock_claim_demo.{key}")


north = demo("company_north")
env = env(context={**env.context, "allowed_company_ids": [north.id]})
clerk, approver = demo("user_clerk"), demo("user_approver")


def as_user(user, records):
    return records.with_user(user).with_context(allowed_company_ids=[north.id])


def purchase_short(line_count=5):
    """100 billed, 90 received on every line, through the native buttons."""
    products = env["product.product"].create(
        [{"name": f"Bench part {index}", "is_storable": True, "standard_price": 10} for index in range(line_count)]
    )
    order = env["purchase.order"].create(
        {
            "partner_id": demo("supplier_delta").id,
            "company_id": north.id,
            "order_line": [
                Command.create({"product_id": product.id, "product_qty": 100, "price_unit": 10, "tax_ids": False})
                for product in products
            ],
        }
    )
    order.button_confirm()
    receipt = order.picking_ids
    receipt.move_ids.write({"quantity": 90, "picked": True})
    receipt.with_context(skip_backorder=True, picking_ids_not_to_backorder=receipt.ids).button_validate()
    bill = env["account.move"].create(
        {
            "move_type": "in_invoice",
            "partner_id": order.partner_id.id,
            "invoice_date": "2026-01-15",
            "invoice_line_ids": [
                Command.create(
                    {"product_id": line.product_id.id, "purchase_line_id": line.id, "quantity": 100, "price_unit": 10}
                )
                for line in order.order_line
            ],
        }
    )
    bill.action_post()
    return receipt


def draft_claim(receipt):
    """Ten missing and five damaged units of every product."""
    return as_user(clerk, env["dock.claim"]).create(
        {
            "picking_id": receipt.id,
            "line_ids": [
                Command.create({"purchase_line_id": line.id, "kind": kind, "quantity": quantity})
                for line in receipt.purchase_id.order_line
                for kind, quantity in (("shortage", 10), ("damaged", 5))
            ],
        }
    )


def submitted_claim(receipt):
    claim = draft_claim(receipt)
    claim.action_submit()
    return as_user(approver, claim)


def approved_claim(receipt):
    claim = submitted_claim(receipt)
    claim.action_approve()
    return claim


def measure_volume():
    exposure = as_user(approver, env["dock.claim.exposure"])
    overview = as_user(approver, env["dock.claim"])
    report = as_user(approver, env["ir.actions.report"])
    analysis = as_user(approver, env["dock.claim.supplier.report"])
    notice, settlement = "dock_claim.report_claim_notice", "dock_claim.report_claim_settlement"
    exposure_statement = "dock_claim.report_exposure"
    everything = [("shortage_balance", ">", 0)]
    fast_and_complete = exposure.search_count(SHORTAGE_DOMAIN), exposure.search_count(everything)
    assert len(set(fast_and_complete)) == 1, f"the prefilter hides shortages: {fast_and_complete}"
    volume["short_lines"] = fast_and_complete[0]

    def count(_):
        exposure.search_count(SHORTAGE_DOMAIN)

    # One line per measurement: what it is, what to time, and what has to exist before.
    measure("Quantity guard, claim with 10 lines", lambda c: c._check_quantities(), lambda: submitted_claim(receipt))
    measure("Shortage list, count", count)
    measure("Shortage list, first page", lambda _: exposure.search(SHORTAGE_DOMAIN, limit=80).mapped("exposure_amount"))
    measure("Overview", lambda _: overview.get_overview())
    measure("Supplier analysis, first page", lambda _: analysis.search([], limit=80).mapped("discrepancy_rate"))
    measure("Create a claim with 10 lines", lambda _: draft_claim(receipt))
    measure("Submit it", lambda c: c.action_submit(), lambda: draft_claim(receipt))
    measure("Approve it", lambda c: c.action_approve(), lambda: submitted_claim(receipt))
    measure("Claim notice, HTML", lambda c: report._render_qweb_html(notice, c.ids), lambda: approved_claim(receipt))
    measure("Claim notice, PDF", lambda c: report._render_qweb_pdf(notice, c.ids), lambda: approved_claim(receipt))
    measure(
        "Claim settlement, PDF", lambda c: report._render_qweb_pdf(settlement, c.ids), lambda: approved_claim(receipt)
    )
    measure("Exposure statement, HTML", lambda _: report._render_qweb_html(exposure_statement, north.ids))
    measure("Exposure statement, PDF", lambda _: report._render_qweb_pdf(exposure_statement, north.ids))
    # For comparison: what the prefilter and the setting in the Compose files are worth.
    measure("Shortage list, count, without prefilter", lambda _: exposure.search_count(everything))
    measure("Shortage list, count, with JIT", with_setting("jit", "on", count))


# ----------------------------------------------------------------------
# Results
# ----------------------------------------------------------------------


def explain(title, model, domain):
    cr.execute(SQL("EXPLAIN (ANALYZE, COSTS OFF) %s", model._search(domain).select()))
    return f"{title}\n" + "\n".join(row[0] for row in cr.fetchall())


def environment():
    cpu = next(
        line.split(":", 1)[1].strip()
        for line in pathlib.Path("/proc/cpuinfo").read_text().splitlines()
        if line.startswith("model name")
    )
    wkhtmltopdf = subprocess.run(
        ["wkhtmltopdf", "--version"], capture_output=True, text=True, check=False
    ).stdout.split()
    return {
        "cpu": cpu,
        "threads": os.cpu_count(),
        "memory_gb": round(memory_mb("/proc/meminfo", "MemTotal") / 1024, 1),
        "load_before": round(os.getloadavg()[0], 1),
        "limits": "database and Odoo: 4 processors and 3 GB each (compose.bench.yaml)",
        "odoo": release.version,
        "dock_claim": get_manifest("dock_claim")["version"],
        "postgresql": value("SHOW server_version"),
        "python": platform.python_version(),
        "wkhtmltopdf": wkhtmltopdf[1] if len(wkhtmltopdf) > 1 else "unknown",
        "jit": value("SHOW jit"),
        "shared_buffers": value("SHOW shared_buffers"),
    }


METHOD = f"""\
Every figure is the median of 3 to {RUNS} runs after one another in one Odoo process, max is the slowest of them. Before
each run the ORM record cache is emptied. The registry caches are emptied before the first run only, which is why the
first run is often the slowest. The caches of PostgreSQL and of the operating system are warm: the data was written and
analyzed just before. Reading from a cold disk was not measured. Queries: SQL statements of the last run. Business steps
run as the clerk or the approver on an order with 5 lines that went through the native buttons, include the flush and
the chatter, and are rolled back. The volume consists of copies of the demo documents, 1 round in 50 with its problems
and claims."""


def table_text(document):
    volumes = [entry for entry in document["volumes"] if "measures" in entry]
    lines = ["Environment"]
    lines += [f"  {key:<16}{text}" for key, text in document["environment"].items()]
    lines += ["", METHOD, ""]
    lines.append(f"{'median / max ms, queries':<44}" + "".join(f"{entry['lines']:>28,}" for entry in volumes))
    for position, first in enumerate(volumes[0]["measures"]):
        cells = [entry["measures"][position] for entry in volumes]
        lines.append(
            f"{first['name']:<44}"
            + "".join(f"{cell['median_ms']:>12,.1f} / {cell['max_ms']:>8,.1f}{cell['queries']:>5}" for cell in cells)
        )
    for label, key in (
        ("Short lines", "short_lines"),
        ("Claims", "claims"),
        ("Database size, MB", "database_mb"),
        ("Peak resident memory of Odoo, MB", "odoo_peak_mb"),
    ):
        lines.append(f"{label:<44}" + "".join(f"{entry[key]:>28,}" for entry in volumes))
    for table in COPIED:
        lines.append(f"{'Rows in ' + table:<44}" + "".join(f"{entry['rows'][table]:>28,}" for entry in volumes))
    lines += [
        f"{entry['lines']:,} lines NOT RUN: {entry['skipped']}" for entry in document["volumes"] if "skipped" in entry
    ]
    lines += ["", f"Slowest statements in the last run of every operation at {volumes[-1]['lines']:,} lines"]
    for result in volumes[-1]["measures"]:
        lines.append(f"  {result['name']}, {result['median_ms']:,.1f} ms")
        for statement in result["slowest_statements"]:
            lines.append(f"  {statement['ms']:>10,.1f} ms in {statement['calls']} calls: {statement['sql'][:180]}")
    return "\n".join([*lines, "", *document["plans"]]) + "\n"


original_lines = value("SELECT count(*) FROM purchase_order_line")
rounds = 0
for copied in COPIED:
    assert value(f"SELECT COALESCE(max(id), 0) FROM {copied}") < STEP, f"{copied}: ids of copies would collide"
    cr.execute(f"SELECT setval(pg_get_serial_sequence('{copied}', 'id'), {FIRST_NEW_ID})")
env["ir.config_parameter"].set_param("report.url", "http://localhost:8069")
receipt = purchase_short()
# The first documents of a period choose the number format, and the first PDF builds the stylesheets. Do both once, so
# that no measured run has to.
first_claim = approved_claim(receipt)
first_claim.sudo().credit_note_ids.action_post()
cr.commit()
first_claim.env["ir.actions.report"]._render_qweb_pdf("dock_claim.report_claim_notice", first_claim.ids)
receipt = purchase_short()
cr.commit()

document = {"environment": environment(), "method": METHOD, "volumes": [], "plans": []}
guarded = [("id", "in", receipt.purchase_id.order_line.ids)]
for lines in VOLUMES:
    volume = {"lines": lines}
    document["volumes"].append(volume)
    available_mb = memory_mb("/proc/meminfo", "MemAvailable")
    if lines > 100_000 and available_mb < MEMORY_FOR_LARGE_GB * 1024:
        volume["skipped"] = f"only {available_mb} MB of memory available"
        print(f"\n{lines:,} order lines: NOT RUN, {volume['skipped']}")
        continue
    grow(lines)
    volume["measures"] = []
    reset_peak_memory()
    measure_volume()
    volume["odoo_peak_mb"] = memory_mb("/proc/self/status", "VmHWM")
    volume["database_mb"] = value("SELECT pg_database_size(current_database())") // MB
    volume["claims"] = value("SELECT count(*) FROM dock_claim")
    volume["rows"] = {copied: value(f"SELECT count(*) FROM {copied}") for copied in COPIED}
    document["plans"] = [
        explain("Plan of the guard lookup", env["dock.claim.exposure"], guarded),
        explain("\nPlan of the shortage list", env["dock.claim.exposure"], SHORTAGE_DOMAIN),
    ]
    cr.rollback()
    # After every volume, so that a stop at the next one loses nothing.
    (ARTIFACTS / "bench.json").write_text(json.dumps(document, indent=1) + "\n")
    (ARTIFACTS / "bench.txt").write_text(table_text(document))
print("\n" + table_text(document))
