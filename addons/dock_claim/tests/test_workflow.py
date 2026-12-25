from datetime import timedelta

from freezegun import freeze_time
from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestWorkflow(DockClaimCommon):
    # ------------------------------------------------------------------
    # Success path and native integration
    # ------------------------------------------------------------------

    def test_reference_case_reaches_native_documents(self):
        """Billed 100, received 90, 5 damaged: the bill ends at 85 units and 5 units leave the warehouse."""
        order, receipt, bill, claim = self._short_and_damaged()
        line = order.order_line
        stock = self.bolt.with_company(self.company_a)
        self.assertEqual((line.qty_received, line.qty_invoiced, stock.qty_available), (90, 100, 90))
        self.assertAlmostEqual(bill.amount_residual, 220.0)

        claim.action_submit()
        self.assertEqual(claim.state, "submitted")
        claim.with_user(self.approver).action_approve()
        self.assertEqual(claim.state, "approved")

        return_picking = claim.return_picking_ids
        self.assertEqual(return_picking.return_id, receipt)
        self.assertEqual(return_picking.location_dest_id.usage, "supplier")
        self.assertEqual(return_picking.move_ids.product_uom_qty, 5)
        credit_note = claim.sudo().credit_note_ids
        self.assertEqual((credit_note.move_type, credit_note.state), ("in_refund", "draft"))
        self.assertEqual(credit_note.reversed_entry_id, bill)
        self.assertAlmostEqual(credit_note.amount_untaxed, 30.0)

        self._ship_return(return_picking)
        self.assertEqual(claim.state, "approved", "the credit note is still a draft")
        credit_note.with_user(self.accountant).action_post()

        self.assertEqual(claim.state, "settled")
        self.assertTrue(claim.settled_on)
        self.assertEqual((line.qty_received, line.qty_invoiced, stock.qty_available), (85, 85, 85))
        self.assertAlmostEqual(bill.amount_residual, 187.0, msg="reconciled natively: 220 - 33")
        self.assertAlmostEqual(claim.sudo().amount_recovered, 30.0)

    def test_shortage_only_creates_no_return(self):
        order = self._purchase([(self.bolt, 10, 3.0)])
        receipt = self._receive(order, {self.bolt: 7})
        self._bill(order)
        claim = self._claim(receipt, [(self.bolt, "shortage", 3)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self.assertFalse(claim.return_picking_ids)
        claim.sudo().credit_note_ids.with_user(self.accountant).action_post()
        self.assertEqual(claim.state, "settled")

    def test_claim_from_receipt_prefills_the_shortage(self):
        order = self._purchase([(self.bolt, 10, 3.0), (self.nut, 5, 1.0)])
        receipt = self._receive(order, {self.bolt: 7})
        self._bill(order)
        action = receipt.with_user(self.clerk).action_create_dock_claim()
        claim = self.env["dock.claim"].browse(action["res_id"])
        self.assertRecordValues(
            claim.line_ids, [{"product_id": self.bolt.id, "kind": "shortage", "quantity": 3, "claimable_qty": 3}]
        )

    def test_units_come_from_the_oldest_bill_first_at_their_own_price(self):
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 80})
        today = fields.Date.today()
        newer = self._bill(order, {self.bolt: 88}, invoice_date=today, post=False)
        newer.invoice_line_ids.price_unit = 5.0
        newer.action_post()
        older = self._bill(order, {self.bolt: 12}, invoice_date=today - timedelta(days=5))
        claim = self._claim(receipt, [(self.bolt, "shortage", 20)])
        claim.action_submit()
        self.assertRecordValues(
            claim.sudo().allocation_ids.sorted("id"),
            [
                {"bill_id": older.id, "quantity": 12, "amount_untaxed": 24.0, "amount_total": 26.4},
                {"bill_id": newer.id, "quantity": 8, "amount_untaxed": 40.0, "amount_total": 44.0},
            ],
        )
        claim.with_user(self.approver).action_approve()
        self.assertEqual(claim.sudo().credit_note_ids.reversed_entry_id, older | newer)
        self.assertAlmostEqual(sum(claim.sudo().credit_note_ids.mapped("amount_total")), 70.4)

    def test_quantities_are_converted_between_units(self):
        """Ordered and received in dozens, billed in units."""
        dozen = self.env.ref("uom.product_uom_dozen")
        order = self._purchase([(self.bolt, 10, 24.0)], uom=dozen)
        receipt = self._receive(order, {self.bolt: 8})
        bill = self._bill(order, post=False)
        bill.invoice_line_ids.write({"product_uom_id": self.bolt.uom_id.id, "quantity": 120, "price_unit": 2.0})
        bill.action_post()
        exposure = self._exposure(order.order_line)
        self.assertEqual((exposure.qty_billed, exposure.shortage_balance), (10, 2))
        claim = self._claim(receipt, [(self.bolt, "shortage", 2), (self.bolt, "damaged", 1)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        credit_lines = claim.sudo().credit_note_ids.invoice_line_ids
        self.assertEqual(sum(credit_lines.mapped("quantity")), 36)
        self.assertAlmostEqual(claim.sudo().amount_untaxed, 72.0)
        self.assertEqual(self._exposure(order.order_line).shortage_balance, 0)

    def test_foreign_currency_claim_is_valued_at_the_bill_rate(self):
        currency = self._enable_currency("EUR" if self.company_a.currency_id.name != "EUR" else "USD")
        self.env["res.currency.rate"].create(
            {"name": "2000-01-01", "rate": 0.5, "currency_id": currency.id, "company_id": self.company_a.id}
        )
        order = self._purchase([(self.bolt, 10, 3.0)], currency_id=currency.id)
        receipt = self._receive(order, {self.bolt: 6})
        self._bill(order)
        claim = self._claim(receipt, [(self.bolt, "shortage", 4)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        claim = claim.sudo()
        self.assertEqual(claim.currency_id, currency)
        self.assertAlmostEqual(claim.amount_untaxed, 12.0)
        self.assertAlmostEqual(claim.amount_company, 24.0)
        claim.credit_note_ids.with_user(self.accountant).action_post()
        self.assertAlmostEqual(claim.amount_recovered, 24.0)

    # ------------------------------------------------------------------
    # Rejection, correction, cancellation, invalid transitions
    # ------------------------------------------------------------------

    def test_bill_in_another_currency_than_the_order(self):
        """The order is in company currency, the supplier billed in euro. 10 euro must not be shown as 10 dollar."""
        euro = self.env.ref("base.EUR")
        euro.active = True
        self.env["res.currency.rate"].create(
            {"name": "2020-01-01", "rate": 0.5, "currency_id": euro.id, "company_id": self.company_a.id}
        )
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 90})
        bill = self._bill(order, post=False)
        bill.currency_id = euro
        bill.invoice_line_ids.price_unit = 1.0
        bill.action_post()
        claim = self._claim(receipt, [(self.bolt, "shortage", 10)])
        claim.action_submit()
        self.assertRecordValues(claim.sudo(), [{"amount_untaxed": 20.0, "amount_total": 22.0, "amount_company": 20.0}])
        self.assertAlmostEqual(bill.dock_claim_disputed_amount, 11.0, msg="in the currency of the bill")

    def test_rejection_needs_a_reason_and_frees_the_units(self):
        order, receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        reviewed = claim.with_user(self.approver)
        with self.assertRefused("Give a reason"):
            reviewed.action_reject("  ")
        reviewed.action_reject("Counted again: all 100 units are on shelf B4.")
        self.assertRecordValues(
            claim,
            [
                {
                    "state": "rejected",
                    "decided_by_id": self.approver.id,
                    "decision_reason": "Counted again: all 100 units are on shelf B4.",
                }
            ],
        )
        self.assertIn("shelf B4", claim.message_ids[0].body)
        self.assertFalse(claim.sudo().allocation_ids or claim.sudo().credit_note_ids or claim.return_picking_ids)
        self.assertEqual(self._exposure(order.order_line).shortage_balance, 10)
        self._claim(receipt, [(self.bolt, "shortage", 10)]).action_submit()

    def test_correction_route(self):
        order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_request_changes("Only 4 look damaged on the photo.")
        self.assertEqual(claim.state, "draft")
        self.assertFalse(claim.submitted_on)
        damaged = claim.line_ids.filtered(lambda line: line.kind == "damaged")
        claim.write({"line_ids": [Command.update(damaged.id, {"quantity": 4})]})
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self.assertEqual(claim.return_picking_ids.move_ids.product_uom_qty, 4)
        self.assertEqual(self._exposure(order.order_line).credit_balance, 86)

    def test_invalid_transitions(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        reviewed = claim.with_user(self.approver)
        with self.assertRefused("is Draft"):
            reviewed.action_approve()
        claim.action_submit()
        with self.assertRefused("is Submitted"):
            claim.action_submit()
        with self.assertRefused("is Submitted"):
            reviewed.action_repair_documents()
        reviewed.action_reject("No")
        for method in (reviewed.action_approve, reviewed.action_repair_documents):
            with self.assertRefused("is Rejected"):
                method()
        with self.assertRefused("is Rejected"):
            reviewed.action_cancel("Too late")

    def test_empty_claim_cannot_be_submitted(self):
        order = self._purchase([(self.bolt, 10, 3.0)])
        claim = self._claim(self._receive(order), [])
        with self.assertRefused("at least one line"):
            claim.action_submit()

    def test_only_drafts_can_be_edited_or_deleted(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        with self.assertRefused("is Submitted"):
            claim.line_ids[0].quantity = 1
        with self.assertRefused("is Submitted"):
            claim.line_ids[0].unlink()
        with self.assertRefused("is Submitted"):
            claim.write({"description": "changed after the fact"})
        with self.assertRefused("is Submitted"):
            claim.unlink()
        claim.supplier_reference = "RMA-778"

    def test_review_skips_a_buyer_who_left(self):
        """The buyer of the order is archived, so the approver of the company has to hear about the claim."""
        buyer = self._create_role_user("dc_former_buyer", "dock_claim.group_claim_approver")
        order, _receipt, _bill, claim = self._short_and_damaged()
        order.user_id = buyer
        self.assertEqual(claim._get_reviewer(), buyer)
        buyer.active = False
        claim.action_submit()
        self.assertEqual(claim.activity_ids.user_id, self.approver)

    def test_requester_withdraws_a_submitted_claim(self):
        order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.action_cancel("Raised on the wrong receipt.")
        self.assertEqual(claim.state, "cancelled")
        self.assertEqual(self._exposure(order.order_line).shortage_balance, 10)

    def test_cancelling_an_approved_claim_cancels_open_documents(self):
        order, _receipt, bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        return_picking, credit_note = claim.return_picking_ids, claim.sudo().credit_note_ids
        claim.with_user(self.approver).action_cancel("Supplier sent the missing goods by courier.")
        self.assertEqual(claim.state, "cancelled")
        self.assertEqual((return_picking.state, credit_note.state), ("cancel", "cancel"))
        self.assertEqual(self._exposure(order.order_line).credit_balance, 100)
        self.assertFalse(bill.dock_claim_disputed_amount)
        credit_note.with_user(self.accountant).button_draft()
        with self.assertRefused("not approved"):
            credit_note.with_user(self.accountant).action_post()

    def test_no_cancellation_once_a_document_is_final(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self._ship_return(claim.return_picking_ids)
        with self.assertRefused("Reverse those documents first"):
            claim.with_user(self.approver).action_cancel("Changed my mind")

    # ------------------------------------------------------------------
    # Quantity limits
    # ------------------------------------------------------------------

    def test_shortage_boundary(self):
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 90})
        self._bill(order)
        too_much = self._claim(receipt, [(self.bolt, "shortage", 10.01)])
        with self.assertRefused("only 10 are"):
            too_much.action_submit()
        self.assertEqual(too_much.state, "draft")
        self.assertFalse(too_much.sudo().allocation_ids)
        self._claim(receipt, [(self.bolt, "shortage", 10)]).action_submit()

    def test_second_claim_sees_the_reservation_of_the_first(self):
        _order, receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        duplicate = self._claim(receipt, [(self.bolt, "shortage", 1)], user=self.other_clerk)
        with self.assertRefused("claimed as missing, but only 0 are"):
            duplicate.action_submit()

    def test_damaged_units_cannot_exceed_what_was_received(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        receipt = self._receive(order, {self.bolt: 6})
        self._bill(order)
        claim = self._claim(receipt, [(self.bolt, "damaged", 7)])
        with self.assertRefused("only 6 of the received units"):
            claim.action_submit()

    def test_native_return_reduces_what_can_be_claimed(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        receipt = self._receive(order)
        self._bill(order)
        wizard = self.env["stock.return.picking"].create({"picking_id": receipt.id})
        wizard.product_return_moves.quantity = 4
        wizard.action_create_returns()
        claim = self._claim(receipt, [(self.bolt, "damaged", 7)])
        with self.assertRefused("only 6 of the received units"):
            claim.action_submit()

    def test_unbilled_goods_need_no_claim(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        receipt = self._receive(order)
        claim = self._claim(receipt, [(self.bolt, "damaged", 1)])
        with self.assertRefused("never billed"):
            claim.action_submit()

    def test_kit_is_refused_instead_of_miscounted(self):
        """Odoo receives a kit as its components, on moves that point to the order line of the kit."""
        order = self._purchase([(self.bolt, 10, 2.0)])
        self._bill(order)
        receipt = self._receive(order, {self.bolt: 9})
        receipt.move_ids.copy({"product_id": self.nut.id, "state": "draft", "picking_id": False})
        self.assertFalse(self.env["dock.claim.exposure"].search([("order_id", "=", order.id)]))
        claim = self._claim(receipt, [(self.bolt, "shortage", 1)])
        with self.assertRefused("received as separate components"):
            claim.action_submit()

    def test_draft_bill_does_not_count_as_billed(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        receipt = self._receive(order, {self.bolt: 8})
        self._bill(order, post=False)
        with self.assertRefused("never billed"):
            self._claim(receipt, [(self.bolt, "shortage", 2)]).action_submit()

    def test_goods_on_an_open_backorder_are_late_not_missing(self):
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 90}, backorder=True)
        self._bill(order)
        self.assertEqual(self._exposure(order.order_line).qty_incoming, 10)
        claim = self._claim(receipt, [(self.bolt, "shortage", 10)])
        with self.assertRefused("still expected 10"):
            claim.action_submit()

    def test_goods_arriving_between_submission_and_approval_block_the_credit(self):
        """The missing carton turns up while the claim waits for a decision."""
        order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        order.order_line.product_qty = 110
        self._receive(order, {self.bolt: 10})
        with self.assertRefused("claimed as missing, but only 0 are"):
            claim.with_user(self.approver).action_approve()
        self.assertEqual(claim.state, "submitted")
        self.assertFalse(claim.sudo().credit_note_ids or claim.return_picking_ids)

    def test_manual_credit_note_between_submission_and_approval_blocks_a_double_credit(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        receipt = self._receive(order, {self.bolt: 6})
        bill = self._bill(order)
        claim = self._claim(receipt, [(self.bolt, "shortage", 4)])
        claim.action_submit()
        reversal = self.env["account.move.reversal"].with_context(active_model="account.move", active_ids=bill.ids)
        reversal.create({"journal_id": bill.journal_id.id}).refund_moves()
        with self.assertRefused("more units would be credited than were billed"):
            claim.with_user(self.approver).action_approve()

    @mute_logger("odoo.sql_db")
    def test_invalid_line_values(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        receipt = self._receive(order, {self.bolt: 8})
        self._bill(order)
        for quantity in (0, -1):
            with self.assertRefused("greater than zero|quantity_positive", Exception):
                self._claim(receipt, [(self.bolt, "shortage", quantity)])
        with self.assertRefused("already listed|one_line_per_problem", Exception):
            self._claim(receipt, [(self.bolt, "shortage", 1), (self.bolt, "shortage", 1)])
        other = self._purchase([(self.nut, 10, 2.0)])
        with self.assertRefused("does not belong to purchase order", ValidationError):
            self.env["dock.claim"].with_user(self.clerk).create(
                {
                    "picking_id": receipt.id,
                    "line_ids": [Command.create({"purchase_line_id": other.order_line.id, "quantity": 1})],
                }
            )

    def test_product_missing_from_the_receipt_cannot_be_returned(self):
        order = self._purchase([(self.bolt, 10, 2.0), (self.nut, 5, 1.0)])
        receipt = self._receive(order, {self.nut: 0})
        self._bill(order)
        with self.assertRefused("was not received on this receipt", ValidationError):
            self._claim(receipt, [(self.nut, "damaged", 1)])
        self._claim(receipt, [(self.nut, "shortage", 5)]).action_submit()

    def test_claim_needs_a_validated_purchase_receipt(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        with self.assertRefused("not a validated receipt", ValidationError):
            self._claim(order.picking_ids, [(self.bolt, "shortage", 1)])

    # ------------------------------------------------------------------
    # Supplier deadline
    # ------------------------------------------------------------------

    def test_deadline_uses_the_supplier_window(self):
        order = self._purchase([(self.bolt, 10, 2.0)])
        self.supplier.dock_claim_window_days = 5
        receipt = self._receive(order, {self.bolt: 8})
        claim = self._claim(receipt, [(self.bolt, "shortage", 2)])
        self.assertEqual(claim.deadline_date, receipt.date_done.date() + timedelta(days=5))

    def test_supplier_window_cannot_be_negative(self):
        """The deadline would lie before the receipt, and every claim would need an exception."""
        with self.assertRefused("cannot be negative", ValidationError):
            self.supplier.dock_claim_window_days = -5
        self.supplier.dock_claim_window_days = 0

    def test_late_claim_is_only_approved_as_a_reasoned_exception(self):
        _order, receipt, _bill, claim = self._short_and_damaged()
        with freeze_time(claim.deadline_date + timedelta(days=1)):
            claim.invalidate_recordset()
            self.assertTrue(claim.is_late)
            self.assertIn(claim, self.env["dock.claim"].search([("is_late", "=", True)]))
            claim.action_submit()
            with self.assertRefused("after the supplier deadline"):
                claim.with_user(self.approver).action_approve()
            claim.with_user(self.approver).action_approve("Supplier agreed by phone, call of 14:20.")
        self.assertEqual(claim.state, "approved")
        self.assertEqual(claim.decision_reason, "Supplier agreed by phone, call of 14:20.")
        self.assertTrue(receipt)

    def test_late_filter_sees_changes_that_are_not_in_the_database_yet(self):
        self.supplier.with_company(self.company_a).dock_claim_window_days = 7
        order = self._purchase([(self.bolt, 10, 1.0)])
        claim = self._claim(self._receive(order), [(self.bolt, "damaged", 1)])
        claim.picking_id.date_done -= timedelta(days=8)
        self.assertIn(claim, self.env["dock.claim"].search([("is_late", "=", True)]))
        self.assertNotIn(claim, self.env["dock.claim"].search([("is_late", "=", False)]))

    def test_claim_on_the_last_day_is_not_late(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        with freeze_time(claim.deadline_date):
            claim.invalidate_recordset()
            self.assertFalse(claim.is_late)
            self.assertNotIn(claim, self.env["dock.claim"].search([("is_late", "=", True)]))
            self.assertIn(claim, self.env["dock.claim"].search([("is_late", "=", False)]))
