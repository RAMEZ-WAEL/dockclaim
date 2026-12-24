"""Check that the tests can fail: remove one safeguard at a time and expect the suite to notice.

Coverage tells which lines ran. This tells whether anything would go red if a safeguard disappeared.
"""

import os
import pathlib
import re
import shutil
import subprocess
import sys

SOURCE = pathlib.Path("/mnt/extra-addons")
WORK = pathlib.Path("/tmp/mutant")
TEMPLATE, DATABASE = "mutant_template", "mutant"

# (what is removed, file, original, replacement, test tags)
MUTANTS = [
    (
        "Row version bump that turns a lock wait into a retry",
        "models/purchase_order_line.py",
        '"UPDATE purchase_order_line SET dock_claim_revision = COALESCE(dock_claim_revision, 0) + 1 "\n'
        '                "WHERE id IN %s",',
        '"SELECT id FROM purchase_order_line WHERE id IN %s",',
        "/dock_claim:TestConcurrency",
    ),
    (
        "Limit: never credit more than was billed",
        "models/dock_claim.py",
        "uom.compare(balance.credit_balance, 0) < 0",
        "False",
        "/dock_claim:TestWorkflow",
    ),
    (
        "Limit: never claim goods as missing that arrived",
        "models/dock_claim.py",
        'line.kind == "shortage" and uom.compare(balance.shortage_balance, 0) < 0',
        "False",
        "/dock_claim:TestWorkflow",
    ),
    (
        "Limit: never return more than was received",
        "models/dock_claim.py",
        "uom.compare(returnable[line.move_id.id], 0) < 0",
        "False",
        "/dock_claim:TestWorkflow",
    ),
    (
        "Quantity check repeated at approval",
        "models/dock_claim.py",
        "        # Goods or credit notes may have arrived since submission.\n        self._check_quantities()\n",
        "",
        "/dock_claim:TestWorkflow",
    ),
    (
        "Nobody approves their own claim",
        "models/dock_claim.py",
        "if claim.requester_id == self.env.user:",
        "if False:",
        "/dock_claim:TestAccess",
    ),
    (
        "Role check of transitions",
        "models/dock_claim.py",
        "if not self.env.user.has_group(group):",
        "if False:",
        "/dock_claim:TestAccess",
    ),
    (
        "Protection of workflow fields against direct writes",
        "models/guards.py",
        "    if forbidden:",
        "    if False:",
        "/dock_claim:TestAccess",
    ),
    (
        "Removal of forged default_* context keys",
        "models/guards.py",
        "return model.with_context(context) if len(context) != len(model.env.context) else model",
        "return model",
        "/dock_claim:TestAccess",
    ),
    (
        "Company rule on claims",
        "security/dock_claim_rules.xml",
        '<field name="model_id" ref="model_dock_claim"/>\n'
        "        <field name=\"domain_force\">[('company_id', 'in', company_ids)]</field>",
        '<field name="model_id" ref="model_dock_claim"/>\n        <field name="domain_force">[(1, \'=\', 1)]</field>',
        "/dock_claim:TestMultiCompany",
    ),
    (
        "Payment hold on disputed amounts",
        "models/account_payment_register.py",
        "        self._check_dock_claim_hold()\n",
        "",
        "/dock_claim:TestSettlement",
    ),
    (
        "Limit on the posted credit note",
        "models/account_move.py",
        "if allocation.uom_id.compare(credited, allocation.quantity) > 0:",
        "if False:",
        "/dock_claim:TestSettlement",
    ),
    (
        "One reminder per deadline",
        "models/dock_claim.py",
        ".filtered(lambda claim: claim.reminded_deadline != claim.deadline_date)",
        "",
        "/dock_claim:TestDeadlineCron",
    ),
    (
        "Reason required after the supplier deadline",
        "models/dock_claim.py",
        'if claim.is_late and not (reason or "").strip():',
        "if False:",
        "/dock_claim:TestWorkflow",
    ),
]


def odoo(*arguments, addons=SOURCE):
    command = [
        "odoo",
        f"--addons-path={addons}",
        f"--db_host={os.environ['PGHOST']}",
        f"--db_user={os.environ['PGUSER']}",
        f"--db_password={os.environ['PGPASSWORD']}",
        "--http-interface=0.0.0.0",
        "--without-demo=True",
        "--stop-after-init",
        *arguments,
    ]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def run(path, original, replacement, tags):
    """Return the test summary of a run with ``original`` replaced."""
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.copytree(SOURCE, WORK)
    target = WORK / "dock_claim" / path
    code = target.read_text()
    if code.count(original) != 1:
        sys.exit(f"{path}: the code to replace was found {code.count(original)} times, update scripts/ci/mutants.py")
    target.write_text(code.replace(original, replacement))
    subprocess.run(["dropdb", "--if-exists", DATABASE], check=True)
    subprocess.run(["createdb", "-T", TEMPLATE, DATABASE], check=True)
    result = odoo("-d", DATABASE, "-i", "dock_claim", "--test-tags", tags, addons=WORK)
    return re.search(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests when loading", result.stderr)


def main():
    subprocess.run(["dropdb", "--if-exists", TEMPLATE], check=True)
    subprocess.run(["createdb", TEMPLATE], check=True)
    if odoo("-d", TEMPLATE, "-i", "purchase_stock", "--log-level=error").returncode:
        sys.exit("FAIL: the template database could not be created")
    survivors = 0
    for title, *mutant in MUTANTS:
        summary = run(*mutant)
        if not summary or not int(summary[3]):
            sys.exit(f"FAIL: no test ran for: {title}")
        failures = int(summary[1]) + int(summary[2])
        survivors += not failures
        print(
            f"{'caught  ' if failures else 'SURVIVED'}  {title} ({failures} of {summary[3]} tests failed)", flush=True
        )
    print(f"{len(MUTANTS) - survivors} of {len(MUTANTS)} removed safeguards were caught")
    sys.exit(survivors > 0)


main()
