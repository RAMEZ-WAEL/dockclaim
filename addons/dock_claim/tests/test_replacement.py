from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestReplacement(DockClaimCommon):
    """The supplier sends the goods again instead of crediting them. The bill stays, the hold lasts until they arrive."""

    def setUp(self):
        super().setUp()
        self.order, self.receipt, self.bill, self.claim = self._short_and_damaged()
        self.claim.resolution = "replacement"
        self.claim.action_submit()

    def _approve(self):
        self.claim.with_user(self.approver).action_approve()
        return self.claim.return_picking_ids, self.claim.replacement_picking_ids

    def _balance(self):
        balance = self._exposure(self.order.order_line)
        return balance.credit_balance, balance.shortage_balance

    def _arrive(self, picking, quantity=None, backorder=True):
        for move in picking.move_ids:
            move.write({"quantity": move.product_uom_qty if quantity is None else quantity, "picked": True})
        context = {} if backorder else {"picking_ids_not_to_backorder": picking.ids}
        picking.with_context(skip_backorder=True, **context).button_validate()
        self.assertEqual(picking.state, "done")

    def test_replacement_creates_a_return_and_a_receipt_but_no_credit_note(self):
        back, replacement = self._approve()
        self.assertFalse(self.claim.sudo().credit_note_ids)
        self.assertEqual(back.move_ids.product_uom_qty, 5, "only the damaged units leave")
        self.assertRecordValues(replacement, [{"picking_type_code": "incoming", "state": "assigned"}])
        self.assertEqual(sum(replacement.move_ids.mapped("product_uom_qty")), 15)
        self.assertIn(replacement, self.order.picking_ids, "it is an ordinary receipt of the order")
        self.assertEqual(self._balance(), (100, 0), "nothing is credited, the units are expected again")
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 33.0, msg="still on hold")

        self._ship_return(back)
        self._arrive(replacement)
        self.assertRecordValues(self.claim, [{"state": "settled", "document_state": "done"}])
        self.assertEqual((self.order.order_line.qty_received, self.order.order_line.qty_invoiced), (100, 100))
        self.assertEqual(self.bolt.qty_available, 100)
        self.assertEqual(self._balance(), (100, 0))
        self.bill.invalidate_recordset()
        self.assertFalse(self.bill.dock_claim_disputed_amount, "the bill is payable in full now")
        claim = self.claim.sudo()
        self.assertEqual((claim.amount_recovered, claim.amount_disputed, claim.credit_state), (30.0, 0.0, "none"))

    def test_hold_shrinks_with_every_replaced_unit(self):
        _back, replacement = self._approve()
        shortage = replacement.move_ids.filtered(lambda move: move.product_uom_qty == 10)
        damaged = replacement.move_ids - shortage
        shortage.write({"quantity": 4, "picked": True})
        damaged.write({"quantity": 0, "picked": True})
        replacement.with_context(skip_backorder=True).button_validate()
        self.bill.invalidate_recordset()
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 11 * 2.2)
        self.assertRecordValues(self.claim, [{"state": "approved", "document_state": "pending"}])
        self._arrive(self.claim.replacement_picking_ids - replacement)
        self.assertEqual(sum(self.claim.line_ids.mapped("qty_replaced")), 15)

    def test_cancelled_replacement_is_flagged_and_repaired(self):
        back, replacement = self._approve()
        replacement.with_user(self.clerk).action_cancel()
        self.assertEqual(self.claim.document_state, "missing")
        self.assertEqual(self._balance(), (100, 0), "the units stay reserved, nobody else can claim them")
        self.claim.with_user(self.approver).action_repair_documents()
        active = self.claim.replacement_picking_ids.filtered(lambda picking: picking.state != "cancel")
        self.assertEqual((len(active), sum(active.move_ids.mapped("product_uom_qty"))), (1, 15))
        self.assertEqual(self.claim.return_picking_ids, back)
        self.claim.with_user(self.approver).action_repair_documents()
        self.assertEqual(len(self.claim.replacement_picking_ids), 2, "nothing is missing any more")

    def test_supplier_cannot_deliver_so_the_rest_is_credited(self):
        """10 missing and 5 damaged: 4 of the missing ones arrive, the supplier credits the other 11."""
        back, replacement = self._approve()
        shortage = replacement.move_ids.filtered(lambda move: move.product_uom_qty == 10)
        shortage.write({"quantity": 4, "picked": True})
        (replacement.move_ids - shortage).write({"quantity": 0, "picked": True})
        replacement.with_context(skip_backorder=True).button_validate()
        with self.assertRefused("Give a reason"):
            self.claim.with_user(self.approver).action_change_resolution(" ")
        self.claim.with_user(self.approver).action_change_resolution("Out of stock at the supplier")
        claim = self.claim.sudo()
        self.assertEqual(claim.resolution, "refund")
        self.assertEqual(sum(claim.credit_note_ids.invoice_line_ids.mapped("quantity")), 11)
        self.assertFalse(
            claim.replacement_picking_ids.filtered(lambda picking: picking.state not in ("done", "cancel"))
        )
        self.assertEqual(claim.return_picking_ids, back, "the damaged units go back either way")
        credit_line = claim.credit_note_ids.invoice_line_ids.filtered(lambda line: line.quantity == 6)
        credit_line.with_user(self.accountant).quantity = 7
        with self.assertRefused("the claim covers 6 units"):
            claim.credit_note_ids.with_user(self.accountant).action_post()
        credit_line.with_user(self.accountant).quantity = 6
        claim.credit_note_ids.with_user(self.accountant).action_post()
        self._ship_return(back)
        self.assertEqual(claim.state, "settled")
        self.assertAlmostEqual(claim.amount_recovered, 30.0, msg="22 credited and 8 replaced")
        self.assertEqual(self._balance(), (89, 0))

    def test_refund_becomes_a_replacement(self):
        order, _receipt, bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        credit_note = claim.sudo().credit_note_ids
        claim.with_user(self.approver).action_change_resolution("They ship on Monday")
        self.assertEqual((credit_note.state, len(claim.replacement_picking_ids)), ("cancel", 1))
        self.assertAlmostEqual(bill.dock_claim_disputed_amount, 33.0)
        self.assertEqual(self._exposure(order.order_line).shortage_balance, 0)

    def test_a_posted_credit_note_cannot_become_a_replacement(self):
        claim = self._short_and_damaged()[3]
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        claim.sudo().credit_note_ids.with_user(self.accountant).action_post()
        with self.assertRefused("already settled it"):
            claim.with_user(self.approver).action_change_resolution("They ship on Monday")
        self.assertEqual(claim.resolution, "refund")

    def test_only_an_approver_changes_the_settlement(self):
        with self.assertRefused("role required", AccessError):
            self.claim.action_change_resolution("because")
        with self.assertRefused("only possible while"):
            self.claim.write({"resolution": "refund"})

    def test_cancelling_the_claim_cancels_the_replacement(self):
        back, replacement = self._approve()
        self.claim.with_user(self.approver).action_cancel("Raised by mistake")
        self.assertEqual((back.state, replacement.state), ("cancel", "cancel"))
        self.assertEqual(self._balance(), (100, 10), "the missing units can be claimed again")

    def test_replacement_cannot_be_detached_or_enlarged(self):
        _back, replacement = self._approve()
        move = replacement.move_ids[0].with_user(self.approver)
        with self.assertRefused("cannot be detached"):
            move.dock_claim_replaces_line_id = False
        with self.assertRefused("Use a separate transfer", ValidationError):
            move.product_uom_qty += 1
        other = self._purchase([(self.nut, 1, 1.0)]).picking_ids.move_ids
        with self.assertRefused("does not match supplier claim", ValidationError):
            other.with_user(self.approver).dock_claim_replaces_line_id = self.claim.line_ids[0]

    def test_replacement_through_a_two_step_receipt(self):
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", self.company_a.id)], limit=1)
        warehouse.reception_steps = "two_steps"
        order, _receipt, _bill, claim = self._short_and_damaged()
        claim.resolution = "replacement"
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self._ship_return(claim.return_picking_ids)
        self._arrive(claim.replacement_picking_ids)
        self.assertEqual(claim.state, "settled")
        self.assertEqual(self._exposure(order.order_line).qty_received, 100)
        self.assertEqual(self._exposure(order.order_line).qty_incoming, 0, "moving to stock is no delivery")
