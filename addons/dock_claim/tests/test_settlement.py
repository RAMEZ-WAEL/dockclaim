from odoo.exceptions import UserError, ValidationError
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

    def _pay(self, amount=None):
        wizard = (
            self.env["account.payment.register"]
            .with_user(self.accountant)
            .with_context(active_model="account.move", active_ids=self.bill.ids)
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
        wizard.create({"group_payment": True, "amount": 198.0}).action_create_payments()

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
        with self.assertRefused("covers 5.0 units", ValidationError):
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
