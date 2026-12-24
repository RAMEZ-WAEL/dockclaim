from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestSettlement(DockClaimCommon):
    """What happens after approval: payment hold, partial acceptance, lost documents and repair."""

    def setUp(self):
        super().setUp()
        self.order, self.receipt, self.bill, self.claim = self._short_and_damaged()
        self.claim.action_submit()

    def _approve(self):
        self.claim.with_user(self.approver).action_approve()
        return self.claim.return_picking_ids, self.claim.sudo().credit_note_ids

    def _pay(self, amount=None, bills=None, user=None):
        wizard = (
            self.env["account.payment.register"]
            .with_user(user or self.accountant)
            .with_context(active_model="account.move", active_ids=(bills or self.bill).ids)
            .create({"amount": amount} if amount else {})
        )
        wizard.action_create_payments()

    # Payment hold -------------------------------------------------------

    def test_disputed_amount_cannot_be_paid(self):
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 33.0)
        with self.assertRefused("under an open supplier claim"):
            self._pay()
        with self.assertRefused("under an open supplier claim"):
            self._pay(187.01)
        self._pay(187.0)
        self.assertAlmostEqual(self.bill.amount_residual, 33.0)

    def test_hold_works_for_a_bookkeeper_without_any_claim_role(self):
        bookkeeper = self._create_role_user("bookkeeper", "base.group_user,account.group_account_invoice")
        other_bill = self._short_and_damaged()[2]
        self._pay(bills=other_bill, user=bookkeeper)
        self.assertAlmostEqual(other_bill.amount_residual, 0.0, msg="bills without a claim are paid as before")
        with self.assertRefused("under an open supplier claim"):
            self._pay(user=bookkeeper)

    def test_hold_lasts_until_the_credit_note_is_posted(self):
        _return, credit_note = self._approve()
        self.bill.invalidate_recordset()
        with self.assertRefused("under an open supplier claim"):
            self._pay()
        credit_note.with_user(self.accountant).action_post()
        self.bill.invalidate_recordset()
        self.assertFalse(self.bill.dock_claim_disputed_amount)
        self._pay()
        self.assertAlmostEqual(self.bill.amount_residual, 0.0)

    def test_grouped_payment_of_several_bills_respects_the_hold(self):
        other = self._bill(self._purchase([(self.nut, 10, 1.0)]))
        wizard = (
            self.env["account.payment.register"]
            .with_user(self.accountant)
            .with_context(active_model="account.move", active_ids=(self.bill | other).ids)
        )
        with self.assertRefused("under an open supplier claim"):
            wizard.create({"group_payment": False}).action_create_payments()
        with self.assertRefused("under an open supplier claim"):
            wizard.create({"group_payment": True}).action_create_payments()
        # 198 is what both bills allow together, but Odoo would put more than 187 of it on the disputed one.
        with self.assertRefused("Pay at most"):
            wizard.create({"group_payment": True, "amount": 198.0}).action_create_payments()
        self._pay(187.0)
        self._pay(bills=other)
        self.assertEqual((self.bill.amount_residual, other.amount_residual), (33.0, 0.0))

    def _journal(self, journal_type):
        return self.env["account.journal"].search(
            [("type", "=", journal_type), ("company_id", "=", self.company_a.id)], limit=1
        )

    def _outgoing_payment(self, amount):
        """A payment entered by hand, without telling Odoo which bill it is for."""
        payment = (
            self.env["account.payment"]
            .with_user(self.accountant)
            .create(
                {
                    "payment_type": "outbound",
                    "partner_type": "supplier",
                    "partner_id": self.supplier.id,
                    "amount": amount,
                    "journal_id": self._journal("bank").id,
                }
            )
        )
        payment.action_post()
        return payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == "liability_payable")

    def test_payment_entered_by_hand_cannot_settle_the_disputed_amount(self):
        payable = self._outgoing_payment(220.0)
        with self.assertRefused(r"Pay at most .*187\.00"):
            self.bill.with_user(self.accountant).js_assign_outstanding_line(payable.id)
        self.assertAlmostEqual(self.bill.amount_residual, 220.0)
        self.bill.with_user(self.accountant).js_assign_outstanding_line(self._outgoing_payment(187.0).id)
        self.assertAlmostEqual(self.bill.amount_residual, 33.0)

    def test_payment_entered_by_hand_is_matched_once_the_claim_is_settled(self):
        _return, credit_note = self._approve()
        payable = self._outgoing_payment(220.0)
        credit_note.with_user(self.accountant).action_post()
        self.bill.with_user(self.accountant).js_assign_outstanding_line(payable.id)
        self.assertAlmostEqual(self.bill.amount_residual, 0.0)
        self.assertAlmostEqual(payable.amount_residual, 33.0, msg="the overpaid part stays open with the supplier")

    def test_journal_entry_cannot_settle_the_disputed_amount(self):
        bill_line = self.bill.line_ids.filtered(lambda line: line.display_type == "payment_term")
        entry = self.env["account.move"].create(
            {
                "journal_id": self._journal("general").id,
                "line_ids": [
                    Command.create(
                        {"account_id": bill_line.account_id.id, "partner_id": self.supplier.id, "debit": 220.0}
                    ),
                    Command.create({"account_id": bill_line.account_id.id, "credit": 220.0}),
                ],
            }
        )
        entry.action_post()
        with self.assertRefused("under an open supplier claim"):
            (bill_line | entry.line_ids.filtered("debit")).with_user(self.accountant).reconcile()

    def test_hold_in_a_foreign_currency_ignores_exchange_differences(self):
        euro = self.env.ref("base.EUR")
        euro.active = True
        self.env["res.currency.rate"].create(
            [
                {"name": day, "rate": rate, "currency_id": euro.id, "company_id": self.company_a.id}
                for day, rate in (("2020-01-01", 0.5), (fields.Date.today(), 0.8))
            ]
        )
        order = self._purchase([(self.nut, 100, 2.0)], currency_id=euro.id)
        receipt = self._receive(order, {self.nut: 90})
        bill = self._bill(order, invoice_date="2024-01-10")
        self._claim(receipt, [(self.nut, "shortage", 10)]).action_submit()
        with self.assertRefused("Pay at most"):
            self._pay(198.01, bill)
        self._pay(198.0, bill)
        self.assertAlmostEqual(bill.amount_residual, 22.0)

    def test_hold_can_be_switched_off_per_company(self):
        self.company_a.dock_claim_payment_hold = False
        self._pay()
        self.assertAlmostEqual(self.bill.amount_residual, 0.0)

    # Credit note --------------------------------------------------------

    def test_supplier_accepts_only_a_part(self):
        return_picking, credit_note = self._approve()
        shortage = credit_note.invoice_line_ids.filtered(lambda line: line.quantity == 10)
        shortage.with_user(self.accountant).quantity = 6
        self._ship_return(return_picking)
        credit_note.with_user(self.accountant).action_post()
        self.assertEqual(self.claim.state, "settled")
        self.assertAlmostEqual(self.claim.sudo().amount_recovered, 22.0)
        self.assertEqual(
            self._exposure(self.order.order_line).shortage_balance, 4, "the refused units are visible again"
        )

    def test_credit_note_cannot_exceed_the_claim(self):
        _return, credit_note = self._approve()
        credit_note.invoice_line_ids[0].with_user(self.accountant).quantity = 50
        with self.assertRefused("the claim covers"):
            credit_note.with_user(self.accountant).action_post()

    def test_bill_corrected_after_approval_blocks_the_credit_note(self):
        """The supplier sent a corrected bill for 90 units, so nothing billed is missing any more."""
        _return, credit_note = self._approve()
        self.bill.button_draft()
        self.bill.invoice_line_ids.quantity = 90
        self.bill.action_post()
        with self.assertRefused("only 0 are"):
            credit_note.with_user(self.accountant).action_post()
        self.claim.with_user(self.approver).action_cancel("The supplier corrected the bill.")
        self.assertEqual(credit_note.state, "cancel")

    def test_bill_cancelled_after_approval_blocks_the_credit_note(self):
        _return, credit_note = self._approve()
        self.bill.button_draft()
        self.bill.button_cancel()
        with self.assertRefused("more units would be credited than were billed"):
            credit_note.with_user(self.accountant).action_post()

    def test_goods_arriving_after_approval_block_the_credit_note(self):
        _return, credit_note = self._approve()
        late_receipt = self.receipt.copy()
        late_receipt.move_ids.product_uom_qty = 10
        late_receipt.action_confirm()
        late_receipt.move_ids.write({"quantity": 10, "picked": True})
        late_receipt.button_validate()
        with self.assertRefused("only 0 are"):
            credit_note.with_user(self.accountant).action_post()

    def test_unrelated_line_on_the_credit_note_is_refused(self):
        _return, credit_note = self._approve()
        credit_note.with_user(self.accountant).write(
            {"invoice_line_ids": [(0, 0, {"name": "Extra discount", "quantity": 1, "price_unit": 500})]}
        )
        with self.assertRefused("not part of the supplier claim"):
            credit_note.with_user(self.accountant).action_post()

    def test_resetting_the_credit_note_reopens_the_claim(self):
        return_picking, credit_note = self._approve()
        self._ship_return(return_picking)
        credit_note.with_user(self.accountant).action_post()
        self.assertEqual(self.claim.state, "settled")
        credit_note.with_user(self.accountant).button_draft()
        self.assertEqual(self.claim.state, "approved")
        self.assertFalse(self.claim.settled_on)
        self.assertFalse(self.claim.sudo().amount_recovered)

    # Repair -------------------------------------------------------------

    def test_repair_recreates_only_the_cancelled_return(self):
        return_picking, credit_note = self._approve()
        return_picking.with_user(self.clerk).action_cancel()
        self.assertEqual(self.claim.document_state, "missing")
        self.claim.with_user(self.approver).action_repair_documents()
        self.assertEqual(self.claim.document_state, "pending")
        active = self.claim.return_picking_ids.filtered(lambda picking: picking.state != "cancel")
        self.assertEqual((len(active), active.move_ids.product_uom_qty), (1, 5))
        self.assertEqual(self.claim.sudo().credit_note_ids, credit_note)

    def test_repair_recreates_a_deleted_credit_note(self):
        return_picking, credit_note = self._approve()
        credit_note.with_user(self.accountant).unlink()
        self.assertEqual(self.claim.document_state, "missing")
        self.claim.with_user(self.approver).action_repair_documents()
        self.assertAlmostEqual(self.claim.sudo().credit_note_ids.amount_untaxed, 30.0)
        self.assertEqual(self.claim.return_picking_ids, return_picking)

    def test_repair_without_damage_creates_nothing(self):
        return_picking, credit_note = self._approve()
        for _attempt in range(3):
            self.claim.with_user(self.approver).action_repair_documents()
        self.assertEqual(self.claim.return_picking_ids, return_picking)
        self.assertEqual(self.claim.sudo().credit_note_ids, credit_note)

    def test_partial_return_with_backorder_stays_on_the_claim(self):
        return_picking, credit_note = self._approve()
        credit_note.with_user(self.accountant).action_post()
        return_picking.move_ids.write({"quantity": 3, "picked": True})
        return_picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual(self.claim.document_state, "pending")
        backorder = self.claim.return_picking_ids - return_picking
        self.assertEqual(backorder.move_ids.product_uom_qty, 2)
        self._ship_return(backorder)
        self.assertEqual(self.claim.state, "settled")

    def test_partial_return_without_backorder_is_flagged_and_repaired(self):
        return_picking, credit_note = self._approve()
        credit_note.with_user(self.accountant).action_post()
        return_picking.move_ids.write({"quantity": 3, "picked": True})
        return_picking.with_context(
            skip_backorder=True, picking_ids_not_to_backorder=return_picking.ids
        ).button_validate()
        self.assertEqual((self.claim.state, self.claim.document_state), ("approved", "missing"))
        self.claim.with_user(self.approver).action_repair_documents()
        rest = self.claim.return_picking_ids.filtered(lambda picking: picking.state not in ("done", "cancel"))
        self.assertEqual(rest.move_ids.product_uom_qty, 2)

    def test_return_of_the_return_is_not_counted_as_shipped(self):
        return_picking, _credit_note = self._approve()
        self._ship_return(return_picking)
        wizard = self.env["stock.return.picking"].create({"picking_id": return_picking.id})
        wizard.product_return_moves.quantity = 5
        back = self.env["stock.picking"].browse(wizard.action_create_returns()["res_id"])
        self.assertFalse(back.move_ids.dock_claim_line_id)

    # Links --------------------------------------------------------------

    def test_documents_cannot_be_detached_or_enlarged(self):
        """Detaching a credit note and repairing the claim would credit the same goods twice."""
        return_picking, credit_note = self._approve()
        with self.assertRefused("cannot be detached"):
            credit_note.with_user(self.approver).dock_claim_id = False
        with self.assertRefused("cannot be detached"):
            credit_note.invoice_line_ids.with_user(self.approver).write({"dock_claim_allocation_id": False})
        with self.assertRefused("cannot be detached"):
            return_picking.move_ids.with_user(self.approver).dock_claim_line_id = False
        with self.assertRefused("covers 5 units", ValidationError):
            return_picking.move_ids.with_user(self.approver).product_uom_qty = 6

    @mute_logger("odoo.sql_db")
    def test_second_credit_note_for_the_same_bill_is_refused_by_the_database(self):
        _return, credit_note = self._approve()
        with self.assertRefused("dock_claim_one_credit_note", Exception):
            credit_note.copy({"dock_claim_id": self.claim.id, "reversed_entry_id": self.bill.id}).flush_recordset()

    def test_foreign_document_cannot_be_linked(self):
        other_bill = self._bill(self._purchase([(self.nut, 1, 1.0)]))
        self._approve()
        with self.assertRefused("does not match supplier claim", ValidationError):
            other_bill.with_user(self.approver).dock_claim_id = self.claim
