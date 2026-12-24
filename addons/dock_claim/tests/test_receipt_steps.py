from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestReceiptSteps(DockClaimCommon):
    """Warehouses that move goods on after the receipt: input, quality control, stock."""

    def _receive_in_steps(self, reception_steps, moved_on, damaged=5):
        """Approved claim for 10 missing and ``damaged`` broken units after ``moved_on`` of the follow-up transfers."""
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", self.company_a.id)], limit=1)
        warehouse.reception_steps = reception_steps
        self.input, self.quality = warehouse.wh_input_stock_loc_id, warehouse.wh_qc_stock_loc_id
        self.stock = warehouse.lot_stock_id
        self.order = self._purchase([(self.bolt, 100, 2.0)])
        self.receipt = self._receive(self.order, {self.bolt: 90})
        self._bill(self.order)
        moves = self.receipt.move_ids
        for quantity in moved_on:
            moves = moves.move_dest_ids
            moves.write({"quantity": quantity, "picked": True})
            moves.picking_id.with_context(skip_backorder=True).button_validate()
        claim = self._claim(self.receipt, [(self.bolt, "shortage", 10), (self.bolt, "damaged", damaged)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        return claim

    def _on_hand(self, location):
        return self.bolt.with_context(location=location.id, compute_child=False).qty_available

    def _assert_returned_from(self, claim, location, left):
        """The return is reserved where the goods are, and shipping it leaves no negative stock anywhere."""
        picking = claim.return_picking_ids
        self.assertRecordValues(picking, [{"location_id": location.id, "state": "assigned"}])
        self.assertEqual(picking.move_ids.location_id, location)
        self._ship_return(picking)
        self.assertEqual(self._on_hand(location), left)
        quants = self.env["stock.quant"].search(
            [("product_id", "=", self.bolt.id), ("location_id.usage", "=", "internal")]
        )
        self.assertFalse(quants.filtered(lambda quant: quant.quantity < 0), "negative stock")
        self.assertEqual(sum(quants.mapped("quantity")), 85)
        claim.sudo().credit_note_ids.with_user(self.accountant).action_post()
        self.assertEqual(claim.state, "settled")
        self.assertEqual(self._exposure(self.order.order_line).shortage_balance, 0)

    def test_two_problems_of_one_product_stay_apart(self):
        """Odoo joins moves of the same product in one transfer, which would mix up the two claim lines."""
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order)
        self._bill(order)
        claim = self._claim(receipt, [(self.bolt, "damaged", 5), (self.bolt, "wrong_item", 3)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self.assertEqual(sorted(claim.return_picking_ids.move_ids.mapped("product_uom_qty")), [3, 5])
        self.assertEqual(claim.document_state, "pending")

    def test_two_steps_goods_still_at_the_dock(self):
        self._assert_returned_from(self._receive_in_steps("two_steps", []), self.input, 85)

    def test_two_steps_goods_already_in_stock(self):
        self._assert_returned_from(self._receive_in_steps("two_steps", [90]), self.stock, 85)

    def test_two_steps_damaged_units_stayed_at_the_dock(self):
        self._assert_returned_from(self._receive_in_steps("two_steps", [85]), self.input, 0)

    def test_three_steps_goods_in_quality_control(self):
        self._assert_returned_from(self._receive_in_steps("three_steps", [90]), self.quality, 85)

    def test_three_steps_goods_already_in_stock(self):
        self._assert_returned_from(self._receive_in_steps("three_steps", [90, 90]), self.stock, 85)

    def test_follow_up_transfer_is_not_counted_as_a_delivery(self):
        """Input to stock is not another receipt, neither while it is open nor once it is done."""
        self._receive_in_steps("two_steps", [])
        balance = self._exposure(self.order.order_line)
        self.assertEqual((balance.qty_received, balance.qty_incoming), (90, 0))
