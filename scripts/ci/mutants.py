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
        "TestConcurrency.test_two_approvers_accept_the_same_loss",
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
        "Hold follows the price of a corrected bill",
        "models/account_move.py",
        '        allocations.modified(["quantity"])\n',
        "",
        "TestPayments.test_a_corrected_bill_price_moves_the_hold",
    ),
    (
        "Draft credit note follows the price of a corrected bill",
        "models/account_move.py",
        "            draft_lines.write(allocation._prepare_credit_note_price_vals())\n",
        "",
        "TestPayments.test_a_corrected_bill_price_reaches_the_draft_credit_note",
    ),
    (
        "A settled claim keeps its value",
        "models/account_move.py",
        '                    ("is_resolved", "=", False),\n',
        "",
        "TestPayments.test_a_settled_claim_keeps_its_value_when_the_bill_changes",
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
        "if allocation.uom_id.compare(credited, claimed) > 0:",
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
        "models/dock_claim_documents.py",
        "if location != self.picking_id.location_dest_id:",
        "if False:",
        "TestReceiptSteps.test_two_steps_goods_already_in_stock",
    ),
    (
        "Release of units the next receipt step has reserved",
        "models/dock_claim_documents.py",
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
    (
        "Conflict between a new claim and a payment of its bill",
        "models/dock_claim_line.py",
        "        allocations.bill_id._dock_claim_lock()\n",
        "",
        "TestConcurrency.test_claim_and_full_payment_at_the_same_time_claim_first",
    ),
    (
        "Payment hold without a journal entry",
        "models/account_payment.py",
        "if company.currency_id.compare_amounts(paid, payable) > 0:",
        "if False:",
        "TestPayments.test_payment_without_a_journal_entry_respects_the_hold",
    ),
    (
        "Undisputed amount as the proposed payment",
        "wizard/account_payment_register.py",
        "wizard.amount = max(min(wizard.amount, wizard.currency_id.round(full - on_hold)), 0.0)",
        "pass",
        "TestPayments.test_wizard_offers_the_undisputed_part",
    ),
    (
        "Hold that shrinks with every replaced unit",
        "models/dock_claim_allocation.py",
        "open_share = remaining / allocation.quantity if is_disputed and allocation.quantity else 0.0",
        "open_share = 1.0 if is_disputed else 0.0",
        "TestReplacement.test_hold_shrinks_with_every_replaced_unit",
    ),
    (
        "Replaced units left out of the credit note limit",
        "models/account_move.py",
        "claimed = allocation.quantity - allocation.qty_replaced",
        "claimed = allocation.quantity",
        "TestReplacement.test_supplier_cannot_deliver_so_the_rest_is_credited",
    ),
    (
        "Expected replacements counted as incoming goods",
        "models/dock_claim_exposure.py",
        "- stock.incoming - claim_return.to_replace - loss.accepted",
        "- stock.incoming - loss.accepted",
        "TestReplacement.test_cancelled_replacement_is_flagged_and_repaired",
    ),
    (
        "Limit on the units of a replacement or return",
        "models/stock_move.py",
        "if line.uom_id.compare(sum(move._dock_claim_active_qty(line.uom_id) for move in self), line.quantity) > 0:",
        "if False:",
        "TestReplacement.test_replacement_cannot_be_detached_or_enlarged",
    ),
    (
        "Next receipt step not counted as a second replacement",
        "models/stock_rule.py",
        '        vals["dock_claim_replaces_line_id"] = False\n',
        "",
        "TestReplacement.test_replacement_through_a_two_step_receipt",
    ),
    (
        "Missing and damaged units of one product kept apart",
        "models/stock_move.py",
        '_prepare_merge_moves_distinct_fields(), "dock_claim_line_id", "dock_claim_replaces_line_id"]',
        "_prepare_merge_moves_distinct_fields()]",
        "TestReceiptSteps.test_two_problems_of_one_product_stay_apart",
    ),
    (
        "Limit: never credit an unbilled surplus",
        "models/dock_claim.py",
        "if line.requires_return and uom.compare(balance.surplus_balance, 0) < 0:",
        "if False:",
        "TestScenarios.test_unbilled_surplus_goes_back_without_a_credit",
    ),
    (
        "Check of the claimed serial numbers",
        "models/dock_claim.py",
        "        self.line_ids._check_lots()\n",
        "",
        "TestTrackedGoods.test_serial_numbers_are_required_and_must_match",
    ),
    (
        "Return of the claimed serial numbers instead of any",
        "models/dock_claim_documents.py",
        "                move._dock_claim_reserve_lots(move.dock_claim_line_id.lot_ids)\n",
        "                pass\n",
        "TestTrackedGoods.test_the_claimed_serial_numbers_go_back",
    ),
    (
        "Notice to the approver when credited goods arrive",
        "models/stock_picking.py",
        '        self.filtered(lambda picking: picking.picking_type_code == "incoming")'
        "._dock_claim_report_late_arrival()\n",
        "",
        "TestScenarios.test_approver_is_told_when_credited_goods_arrive",
    ),
    (
        "Evidence limited to files of the claim",
        "models/dock_claim.py",
        "if attachment.res_model != self._name or not (is_new or attachment.res_id == claim.id):",
        "if False:",
        "TestStatements.test_evidence_of_somebody_else_is_refused",
    ),
    (
        "Role check of the exposure statement",
        "models/dock_claim_statements.py",
        "if not self.env.user.has_groups(MONEY_GROUPS):",
        "if False:",
        "TestStatements.test_exposure_statement_is_refused_without_the_role_or_the_company",
    ),
    (
        "Company check of the exposure statement",
        "models/dock_claim_statements.py",
        "if companies - self.env.user.company_ids:",
        "if False:",
        "TestStatements.test_exposure_statement_is_refused_without_the_role_or_the_company",
    ),
    (
        "Discrepancy rate weighted by value",
        "models/dock_claim_supplier_report.py",
        'if aggregate_spec != "discrepancy_rate:avg":',
        "if True:",
        "TestStatements.test_supplier_rate_is_weighted_by_value",
    ),
    (
        "Company rule on the supplier analysis",
        "security/dock_claim_rules.xml",
        '<field name="model_id" ref="model_dock_claim_supplier_report"/>\n'
        "        <field name=\"domain_force\">[('company_id', 'in', company_ids)]</field>",
        '<field name="model_id" ref="model_dock_claim_supplier_report"/>\n'
        "        <field name=\"domain_force\">[(1, '=', 1)]</field>",
        "TestStatements.test_supplier_analysis_is_for_money_roles",
    ),
    (
        "Every open claim in one age group only",
        "models/dock_claim_overview.py",
        "            if newer_than:\n",
        "            if False:\n",
        "TestOverview.test_aging_puts_every_open_claim_in_one_bucket",
    ),
    (
        "One active credit note per claim and bill, in the database",
        "models/account_move.py",
        "WHERE dock_claim_id IS NOT NULL AND state != 'cancel'",
        "WHERE FALSE",
        "TestSettlement.test_second_credit_note_for_the_same_bill_is_refused_by_the_database",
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
    # Python is read at start. Data files and database constraints only change with a module update.
    in_database = path.endswith(".xml") or original.startswith(("WHERE ", "CHECK", "UNIQUE"))
    update = ["-u", "dock_claim"] if in_database else []
    _status, log = odoo(database, *update, "--test-tags", f"/dock_claim:{tests}", addons=addons)
    summary = SUMMARY.search(log)
    if not summary or not int(summary[3]):
        return title, None, f"no test ran for {tests}\n{log[-1500:]}"
    return title, int(summary[1]) + int(summary[2]), f"{summary[3]} tests, {tests}"


def main():
    # Without arguments all of them. Words select mutants by title, to repeat a few after a change.
    words = [word.lower() for word in sys.argv[1:]]
    mutants = [mutant for mutant in MUTANTS if not words or any(word in mutant[0].lower() for word in words)]
    shutil.rmtree(WORK, ignore_errors=True)
    status, log = install_template(TEMPLATE)
    if status:
        sys.exit("FAIL: installation\n" + log[-3000:])
    broken = 0
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        for title, failures, details in pool.map(run, range(len(mutants)), mutants):
            verdict = "INVALID " if failures is None else "caught  " if failures else "SURVIVED"
            broken += not failures
            print(f"{verdict}  {title} ({details})", flush=True)
    print(f"{len(mutants) - broken} of {len(mutants)} removed safeguards were caught")
    sys.exit(broken > 0 or not mutants)


main()
