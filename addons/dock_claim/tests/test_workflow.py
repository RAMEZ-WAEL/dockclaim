from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestWorkflow(DockClaimCommon):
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
