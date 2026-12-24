"""Check that the tests can fail: remove one safeguard at a time and expect the suite to notice.

Coverage tells which lines ran. This tells whether anything would go red if a safeguard disappeared.
"""

import concurrent.futures
import pathlib
import shutil
import sys

from odoo_runner import ADDONS, SUMMARY, WORKERS, install_template, odoo, recreate_database

WORK = pathlib.Path("/tmp/mutants")
TEMPLATE = "mutant_template"

# (what is removed, file, original, replacement, test that must fail)
MUTANTS = [
    (
        "Row version bump that turns a lock wait into a retry",
        "models/purchase_order_line.py",
        '"UPDATE purchase_order_line SET dock_claim_revision = COALESCE(dock_claim_revision, 0) + 1 "\n'
        '                "WHERE id IN %s",',
        '"SELECT id FROM purchase_order_line WHERE id IN %s",',
        "TestConcurrency",
    ),
    (
        "Limit: never credit more than was billed",
        "models/dock_claim.py",
        "uom.compare(balance.credit_balance, 0) < 0",
        "False",
        "TestWorkflow.test_manual_credit_note_between_submission_and_approval_blocks_a_double_credit",
    ),
    (
        "Limit: never claim goods as missing that arrived",
        "models/dock_claim.py",
        'line.kind == "shortage" and uom.compare(balance.shortage_balance, 0) < 0',
        "False",
        "TestWorkflow.test_shortage_boundary",
    ),
    (
        "Limit: never return more than was received",
        "models/dock_claim.py",
        "uom.compare(returnable[line.move_id.id], 0) < 0",
        "False",
        "TestWorkflow.test_damaged_units_cannot_exceed_what_was_received",
    ),
    (
        "Quantity check repeated at approval",
        "models/dock_claim.py",
        "        # Goods or credit notes may have arrived since submission.\n        self._check_quantities()\n",
        "",
        "TestWorkflow.test_goods_arriving_between_submission_and_approval_block_the_credit",
    ),
    (
        "Nobody approves their own claim",
        "models/dock_claim.py",
        "if claim.requester_id == self.env.user:",
        "if False:",
        "TestAccess.test_nobody_approves_their_own_claim",
    ),
    (
        "Role check of transitions",
        "models/dock_claim.py",
        "if not self.env.user.has_group(group):",
        "if False:",
        "TestAccess.test_clerk_cannot_decide",
    ),
    (
        "Protection of workflow fields against direct writes",
        "models/guards.py",
        "    if forbidden:",
        "    if False:",
        "TestAccess.test_workflow_fields_cannot_be_written",
    ),
    (
        "Removal of forged default_* context keys",
        "models/guards.py",
        "return model.with_context(context) if len(context) != len(model.env.context) else model",
        "return model",
        "TestAccess.test_context_defaults_cannot_forge_a_state",
    ),
    (
        "Company rule on claims",
        "security/dock_claim_rules.xml",
        '<field name="model_id" ref="model_dock_claim"/>\n'
        "        <field name=\"domain_force\">[('company_id', 'in', company_ids)]</field>",
        '<field name="model_id" ref="model_dock_claim"/>\n        <field name="domain_force">[(1, \'=\', 1)]</field>',
        "TestMultiCompany.test_claims_of_another_company_are_invisible",
    ),
    (
        "Payment hold on disputed amounts",
        "models/account_partial_reconcile.py",
        "        partials._check_dock_claim_hold()\n",
        "",
        "TestSettlement.test_payment_entered_by_hand_cannot_settle_the_disputed_amount",
    ),
    (
        "Limit on the posted credit note",
        "models/account_move.py",
        "if allocation.uom_id.compare(credited, allocation.quantity) > 0:",
        "if False:",
        "TestSettlement.test_credit_note_cannot_exceed_the_claim",
    ),
    (
        "Quantity check repeated when the credit note is posted",
        "models/account_move.py",
        "            move.dock_claim_id._check_quantities()\n",
        "",
        "TestSettlement.test_bill_corrected_after_approval_blocks_the_credit_note",
    ),
    (
        "Return from where the goods are after a multi-step receipt",
        "models/dock_claim.py",
        "if location != self.picking_id.location_dest_id:",
        "if False:",
        "TestReceiptSteps.test_two_steps_goods_already_in_stock",
    ),
    (
        "Release of units the next receipt step has reserved",
        "models/dock_claim.py",
        '                next_moves.filtered(lambda move: move.state not in ("done", "cancel"))._do_unreserve()\n',
        "",
        "TestReceiptSteps.test_three_steps_goods_in_quality_control",
    ),
    (
        "Conversion of bills in another currency than the order",
        "models/dock_claim_allocation.py",
        "        return self.currency_id._convert(\n            amount, self.claim_id.currency_id, self.company_id, "
        "self.bill_id.invoice_date or self.bill_id.date\n        )",
        "        return amount",
        "TestWorkflow.test_bill_in_another_currency_than_the_order",
    ),
    (
        "Exclusion of kits from the balances",
        "models/dock_claim_exposure.py",
        "AND component.product_id != pol.product_id",
        "AND FALSE",
        "TestWorkflow.test_kit_is_refused_instead_of_miscounted",
    ),
    (
        "Prefilter that keeps received goods on their way back",
        "models/dock_claim_exposure.py",
        "AND dest.usage = 'supplier')",
        "AND FALSE)",
        "TestOverview.test_prefilter_never_hides_a_shortage",
    ),
    (
        "Flush before the late filter reads the table",
        "models/dock_claim.py",
        '        self.flush_model(["submitted_on", "deadline_date"])\n',
        "",
        "TestWorkflow.test_late_filter_sees_changes_that_are_not_in_the_database_yet",
    ),
    (
        "Cancelled returns left out of the claim notice",
        "report/claim_notice_templates.xml",
        "picking.state != 'cancel'",
        "True",
        "TestClaimNotice.test_notice_does_not_announce_a_cancelled_return",
    ),
    (
        "One reminder per deadline",
        "models/dock_claim.py",
        ".filtered(lambda claim: claim.reminded_deadline != claim.deadline_date)",
        "",
        "TestDeadlineCron.test_reminder_is_sent_once_per_deadline_to_the_right_person",
    ),
    (
        "Reason required after the supplier deadline",
        "models/dock_claim.py",
        'if claim.is_late and not (reason or "").strip():',
        "if False:",
        "TestWorkflow.test_late_claim_is_only_approved_as_a_reasoned_exception",
    ),
]


def run(number, mutant):
    title, path, original, replacement, tests = mutant
    addons = WORK / str(number)
    shutil.copytree(ADDONS, addons)
    target = addons / "dock_claim" / path
    code = target.read_text()
    if code.count(original) != 1:
        return title, None, f"the code to replace was found {code.count(original)} times in {path}"
    target.write_text(code.replace(original, replacement))
    database = f"mutant_{number}"
    recreate_database(database, TEMPLATE)
    # Python is read at start. Data files need a module update.
    update = ["-u", "dock_claim"] if path.endswith(".xml") else []
    _status, log = odoo(database, *update, "--test-tags", f"/dock_claim:{tests}", addons=addons)
    summary = SUMMARY.search(log)
    if not summary or not int(summary[3]):
        return title, None, f"no test ran for {tests}\n{log[-1500:]}"
    return title, int(summary[1]) + int(summary[2]), f"{summary[3]} tests, {tests}"


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    status, log = install_template(TEMPLATE)
    if status:
        sys.exit("FAIL: installation\n" + log[-3000:])
    broken = 0
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        for title, failures, details in pool.map(run, range(len(MUTANTS)), MUTANTS):
            verdict = "INVALID " if failures is None else "caught  " if failures else "SURVIVED"
            broken += not failures
            print(f"{verdict}  {title} ({details})", flush=True)
    print(f"{len(MUTANTS) - broken} of {len(MUTANTS)} removed safeguards were caught")
    sys.exit(broken > 0)


main()
