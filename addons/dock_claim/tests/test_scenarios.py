from freezegun import freeze_time

from odoo import Command
from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestReferenceCase(DockClaimCommon):
    """100 billed, 90 received, 5 of them damaged: 15 units of money, 5 units of goods. Checked in the ledgers."""

    def _balance_of(self, moves, account_type):
        lines = moves.line_ids.filtered(lambda line: line.account_id.account_type == account_type)
        return sum(lines.mapped("balance"))

    def test_money_and_goods_differ_and_both_are_right(self):
        order, _receipt, bill, claim = self._short_and_damaged()
        self.assertEqual(self.bolt.qty_available, 90)
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        claim = claim.sudo()
        back, credit_note = claim.return_picking_ids, claim.credit_note_ids

        # Approved: both documents exist, neither has any effect on stock or on the ledger yet.
        self.assertEqual((claim.credit_state, claim.amount_recovered, claim.amount_disputed), ("draft", 0.0, 30.0))
        self.assertEqual((self.bolt.qty_available, bill.amount_residual), (90, 220.0))
        self.assertEqual(back.move_ids.product_uom_qty, 5, "goods that never arrived cannot be sent back")
        self.assertEqual(sum(credit_note.invoice_line_ids.mapped("quantity")), 15)

        # Goods left. The money is still disputed.
        self._ship_return(back)
        self.assertEqual((self.bolt.qty_available, claim.state), (85, "approved"))
        self.assertEqual(order.order_line.qty_received, 85)

        # Posted and reconciled with the open bill in one go.
        credit_note.with_user(self.accountant).action_post()
        self.assertEqual((claim.state, claim.credit_state, claim.amount_open_credit), ("settled", "used", 0.0))
        self.assertAlmostEqual(credit_note.amount_untaxed, 30.0)
        self.assertAlmostEqual(credit_note.amount_tax, 3.0)
        self.assertAlmostEqual(bill.amount_residual, 187.0)
        self.assertEqual(order.order_line.qty_invoiced, 85)

        documents = bill | credit_note
        self.assertAlmostEqual(sum(documents.line_ids.mapped("balance")), 0.0)
        self.assertAlmostEqual(self._balance_of(documents, "liability_payable"), -85 * 2.2)
        tax = documents.line_ids.filtered("tax_line_id")
        self.assertAlmostEqual(sum(tax.mapped("balance")), 85 * 0.2)
        self.assertEqual(
            credit_note.invoice_line_ids.account_id, bill.invoice_line_ids.account_id, "the expense goes back"
        )

    def test_credit_on_a_paid_bill_is_money_the_supplier_still_owes(self):
        """A posted credit note is not money yet. It counts as used once another bill or a refund consumed it."""
        order, receipt, bill, claim = self._short_and_damaged()
        self.env["account.payment.register"].with_user(self.accountant).with_context(
            active_model="account.move", active_ids=bill.ids
        ).create({}).action_create_payments()
        self.assertAlmostEqual(bill.amount_residual, 0.0)
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self._ship_return(claim.return_picking_ids)
        claim = claim.sudo()
        claim.credit_note_ids.with_user(self.accountant).action_post()
        self.assertEqual((claim.state, claim.credit_state), ("settled", "open"))
        self.assertAlmostEqual(claim.amount_open_credit, 30.0, msg="untaxed")

        next_bill = self._bill(self._purchase([(self.nut, 100, 1.0)]))
        payable = claim.credit_note_ids.line_ids.filtered(lambda line: line.account_type == "liability_payable")
        next_bill.with_user(self.accountant).js_assign_outstanding_line(payable.id)
        self.assertEqual((claim.credit_state, claim.amount_open_credit), ("used", 0.0))


@tagged("post_install", "-at_install")
class TestScenarios(DockClaimCommon):
    """Purchasing cases that combine several documents, units or prices."""

    def _settle(self, claim):
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        for picking in claim.return_picking_ids:
            self._ship_return(picking)
        credit_notes = claim.sudo().credit_note_ids
        credit_notes.with_user(self.accountant).action_post()
        self.assertEqual(claim.state, "settled")
        return credit_notes

    # Deliveries ---------------------------------------------------------

    def test_shortage_over_several_receipts(self):
        """60 + 30 of 100 arrive in two deliveries. The shortage belongs to the order, the damage to one receipt."""
        order = self._purchase([(self.bolt, 100, 2.0)])
        first = self._receive(order, {self.bolt: 60}, backorder=True)
        second = self._receive(order, {self.bolt: 30})
        self._bill(order)
        damaged = self._claim(first, [(self.bolt, "damaged", 5)])
        missing = self._claim(second, [(self.bolt, "shortage", 10), (self.bolt, "damaged", 2)])
        self._settle(damaged)
        credit_note = self._settle(missing)
        self.assertEqual(sum(credit_note.invoice_line_ids.mapped("quantity")), 12)
        self.assertEqual(damaged.return_picking_ids.return_id, first)
        self.assertEqual(missing.return_picking_ids.return_id, second)
        self.assertEqual((order.order_line.qty_received, order.order_line.qty_invoiced), (83, 83))
        with self.assertRefused("only 0 are"):
            self._claim(first, [(self.bolt, "shortage", 1)]).action_submit()

    def test_several_claims_on_one_receipt(self):
        order, receipt, _bill, claim = self._short_and_damaged()
        self._settle(claim)
        found_later = self._claim(receipt, [(self.bolt, "wrong_item", 85)])
        too_many = self._claim(receipt, [(self.bolt, "damaged", 86)])
        with self.assertRefused("more units would be credited|on a posted vendor bill"):
            too_many.action_submit()
        self._settle(found_later)
        self.assertEqual((order.order_line.qty_received, order.order_line.qty_invoiced), (0, 0))

    def test_unbilled_surplus_goes_back_without_a_credit(self):
        """105 arrive, 100 are billed, 5 are broken: 100 good units are kept and 100 are paid, so nothing is due."""
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 105})
        self._bill(order)
        claim = self._claim(receipt, [(self.bolt, "damaged", 5)])
        self.assertEqual(claim.line_ids.claimable_qty, 0)
        with self.assertRefused("Send the unbilled surplus back"):
            claim.action_submit()

        wizard = self.env["stock.return.picking"].create({"picking_id": receipt.id})
        wizard.product_return_moves.write({"quantity": 5, "to_refund": True})
        self._ship_return(self.env["stock.picking"].browse(wizard.action_create_returns()["res_id"]), self.env.user)
        claim.line_ids.quantity = 3
        self.assertEqual(self._settle(claim).invoice_line_ids.quantity, 3, "from here on every unit is billed")
        self.assertEqual((order.order_line.qty_received, order.order_line.qty_invoiced), (97, 97))

    def test_billed_surplus_is_credited(self):
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 105})
        self._bill(order, {self.bolt: 105})
        claim = self._claim(receipt, [(self.bolt, "damaged", 8)])
        self.assertEqual(claim.line_ids.claimable_qty, 105)
        self.assertEqual(self._settle(claim).invoice_line_ids.quantity, 8)
        self.assertEqual((order.order_line.qty_received, order.order_line.qty_invoiced), (97, 97))

    def _arrive_late(self, receipt, quantity):
        late = receipt.copy()
        late.move_ids.product_uom_qty = quantity
        late.action_confirm()
        late.move_ids.write({"quantity": quantity, "picked": True})
        late.with_user(self.env.user).button_validate()
        return late

    def _late_activities(self, claim):
        return claim.activity_ids.filtered(
            lambda activity: activity.activity_type_id == self.env.ref("dock_claim.mail_activity_type_late_arrival")
        )

    def test_approver_is_told_when_credited_goods_arrive(self):
        order, receipt, _bill, claim = self._short_and_damaged()
        self._settle(claim)
        self.assertFalse(self._late_activities(claim))
        late = self._arrive_late(receipt, 6)
        activity = self._late_activities(claim)
        self.assertEqual(activity.user_id, self.approver)
        self.assertIn(late.name, activity.note)
        self._arrive_late(receipt, 4)
        self.assertEqual(len(self._late_activities(claim)), 1, "one open reminder is enough")
        # Odoo itself expects the new bill now.
        self.assertEqual(order.order_line.qty_received - order.order_line.qty_invoiced, 10)

    def test_ordinary_deliveries_cause_no_reminder(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        self._receive(self._purchase([(self.bolt, 10, 2.0)]))
        self.assertFalse(self._late_activities(claim))

    # Prices -------------------------------------------------------------

    def _bill_with(self, order, **line_values):
        bill = self._bill(order, post=False)
        bill.invoice_line_ids.write(line_values)
        bill.action_post()
        return bill

    def test_tax_included_price_and_discount(self):
        """100 x 11.00 including 10 % tax, less 20 %: 8.80 a piece, 8.00 of it untaxed."""
        included = self.tax.copy({"name": "Purchase tax 10% included", "price_include_override": "tax_included"})
        order = self._purchase([(self.bolt, 100, 11.0)])
        order.order_line.write({"tax_ids": [Command.set(included.ids)], "discount": 20})
        receipt = self._receive(order, {self.bolt: 90})
        bill = self._bill_with(order, discount=20)
        self.assertAlmostEqual(bill.amount_total, 880.0)
        claim = self._claim(receipt, [(self.bolt, "shortage", 10), (self.bolt, "damaged", 5)])
        claim.action_submit()
        self.assertAlmostEqual(bill.dock_claim_disputed_amount, 132.0)
        credit_note = self._settle_submitted(claim)
        self.assertAlmostEqual(credit_note.amount_untaxed, 120.0)
        self.assertAlmostEqual(credit_note.amount_total, 132.0)
        self.assertAlmostEqual(bill.amount_residual, 748.0)

    def _settle_submitted(self, claim):
        claim.with_user(self.approver).action_approve()
        for picking in claim.return_picking_ids:
            self._ship_return(picking)
        claim.sudo().credit_note_ids.with_user(self.accountant).action_post()
        return claim.sudo().credit_note_ids

    def test_uneven_prices_are_credited_to_the_cent(self):
        """Prices that do not divide. Claiming a bill in parts never credits more than a cent per part off."""
        for price, currency in ((3.33, "USD"), (0.07, "EUR"), (33.0, "JPY")):
            with self.subTest(price=price, currency=currency):
                money = self.env.ref(f"base.{currency}")
                money.active = True
                order = self._purchase([(self.bolt, 7, price)], currency_id=money.id)
                receipt = self._receive(order, {self.bolt: 4})
                bill = self._bill(order)
                first = self._claim(receipt, [(self.bolt, "shortage", 3)])
                second = self._claim(receipt, [(self.bolt, "damaged", 4)])
                total = 0.0
                for claim in (first, second):
                    claim.action_submit()
                    on_hold = bill.dock_claim_disputed_amount
                    credit_note = self._settle_submitted(claim)
                    bill.invalidate_recordset()
                    self.assertAlmostEqual(credit_note.amount_total, on_hold, delta=money.rounding * 1.01)
                    self.assertEqual(credit_note.currency_id, money)
                    total += credit_note.amount_total
                self.assertAlmostEqual(total, bill.amount_total, delta=money.rounding * 2.01)

    # Resubmission -------------------------------------------------------

    def test_rejected_claim_is_raised_again_as_a_copy(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_reject("Count again")
        again = claim.copy()
        self.assertRecordValues(again, [{"state": "draft", "requester_id": self.clerk.id, "decided_on": False}])
        self.assertNotEqual(again.name, claim.name)
        self.assertEqual(sorted(again.line_ids.mapped("quantity")), [5, 10])
        again.action_submit()
        again.with_user(self.approver).action_approve()
        self.assertEqual((claim.state, again.state), ("rejected", "approved"))
        self.assertFalse(claim.sudo().credit_note_ids)


@tagged("post_install", "-at_install")
class TestTrackedGoods(DockClaimCommon):
    """Whoever unpacks the goods knows which serial number is broken. Exactly that one has to go back."""

    def _receive_tracked(self, tracking, lots, billed, uom=None):
        """``lots``: quantity by lot name."""
        self.env["res.config.settings"].create({"group_stock_production_lot": True}).execute()
        self.pump = self._create_goods("Pump", tracking=tracking)
        order = self._purchase([(self.pump, billed, 50.0)])
        receipt = order.picking_ids
        move = receipt.move_ids
        move.move_line_ids.unlink()
        self.lots = self.env["stock.lot"].create(
            [{"name": name, "product_id": self.pump.id, "company_id": self.company_a.id} for name in lots]
        )
        move.move_line_ids = [
            Command.create(
                {
                    "product_id": self.pump.id,
                    "lot_id": lot.id,
                    "quantity": quantity,
                    "product_uom_id": self.pump.uom_id.id,
                    "location_id": move.location_id.id,
                    "location_dest_id": move.location_dest_id.id,
                }
            )
            for lot, quantity in zip(self.lots, lots.values(), strict=True)
        ]
        move.picked = True
        receipt.with_context(skip_backorder=True, picking_ids_not_to_backorder=receipt.ids).button_validate()
        self.assertEqual(receipt.state, "done")
        self._bill(order)
        return order, receipt

    def _claim_lots(self, receipt, lots, quantity):
        claim = self._claim(receipt, [(self.pump, "damaged", quantity)])
        claim.line_ids.lot_ids = lots
        return claim

    def _stock_of(self, lot):
        quants = lot.quant_ids.filtered(lambda quant: quant.location_id.usage == "internal")
        return sum(quants.mapped("quantity"))

    def test_the_claimed_serial_numbers_go_back(self):
        _order, receipt = self._receive_tracked("serial", dict.fromkeys(("SN1", "SN2", "SN3", "SN4"), 1), 5)
        broken = self.lots[1] | self.lots[3]
        claim = self._claim_lots(receipt, broken, 2)
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        back = claim.return_picking_ids
        self.assertEqual(back.move_ids.move_line_ids.lot_id, broken)
        self.assertEqual(back.state, "assigned")
        back.with_user(self.clerk).button_validate()
        self.assertEqual(back.state, "done")
        self.assertEqual([self._stock_of(lot) for lot in self.lots], [1, 0, 1, 0])

    def test_serial_numbers_are_required_and_must_match(self):
        _order, receipt = self._receive_tracked("serial", dict.fromkeys(("SN1", "SN2", "SN3"), 1), 3)
        claim = self._claim_lots(receipt, self.env["stock.lot"], 1)
        with self.assertRefused("select the lots or serial numbers"):
            claim.action_submit()
        claim.line_ids.lot_ids = self.lots[:2]
        with self.assertRefused("1 units go back, but"):
            claim.action_submit()
        stranger = self.lots[0].copy({"name": "SN9"})
        claim.line_ids.lot_ids = stranger
        with self.assertRefused("SN9 did not arrive"):
            claim.action_submit()
        claim.line_ids.lot_ids = self.lots[0]
        claim.action_submit()
        rival = self._claim_lots(receipt, self.lots[0], 1)
        with self.assertRefused("cover 0 that are not returned or claimed"):
            rival.action_submit()
        claim.with_user(self.approver).action_approve()
        with self.assertRefused("cover 0 that are not returned or claimed"):
            rival.action_submit()

    def test_every_role_can_open_and_print_a_claim_with_serial_numbers(self):
        """An accountant is no inventory user, but has to see which units a credit note is for."""
        _order, receipt = self._receive_tracked("serial", dict.fromkeys(("SN1", "SN2"), 1), 2)
        claim = self._claim_lots(receipt, self.lots[0], 1)
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        for user in (self.clerk, self.approver, self.accountant):
            with self.subTest(user=user.login):
                # What the form asks the server for.
                lots = {"lot_ids": {"fields": {"display_name": {}}}}
                data = claim.with_user(user).web_read({"line_ids": {"fields": lots}})
                self.assertEqual(data[0]["line_ids"][0]["lot_ids"][0]["display_name"], "SN1")
        reports = self.env["ir.actions.report"].with_user(self.accountant)
        for report in ("report_claim_notice", "report_claim_settlement"):
            self.assertTrue(reports._render_qweb_html(f"dock_claim.{report}", claim.ids)[0])

    def test_a_missing_serial_needs_no_number(self):
        """Nobody knows the number of a unit that never arrived."""
        _order, receipt = self._receive_tracked("serial", dict.fromkeys(("SN1", "SN2"), 1), 3)
        claim = self._claim(receipt, [(self.pump, "shortage", 1)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self.assertFalse(claim.return_picking_ids)
        self.assertEqual(claim.sudo().credit_note_ids.invoice_line_ids.quantity, 1)

    def test_the_claimed_lot_goes_back(self):
        _order, receipt = self._receive_tracked("lot", {"LOT-A": 60, "LOT-B": 30}, 100)
        claim = self._claim_lots(receipt, self.lots[1], 31)
        with self.assertRefused("31 units go back, but the selected lots or serial numbers cover 30"):
            claim.action_submit()
        claim.line_ids.quantity = 5
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self.assertEqual(claim.return_picking_ids.move_ids.move_line_ids.lot_id, self.lots[1])
        self._ship_return(claim.return_picking_ids)
        self.assertEqual([self._stock_of(lot) for lot in self.lots], [60, 25])

    def test_the_claimed_lot_is_found_after_it_moved_on(self):
        warehouse = self.env["stock.warehouse"].search([("company_id", "=", self.company_a.id)], limit=1)
        warehouse.reception_steps = "two_steps"
        _order, receipt = self._receive_tracked("serial", dict.fromkeys(("SN1", "SN2", "SN3"), 1), 3)
        onward = receipt.move_ids.move_dest_ids.picking_id
        onward.action_assign()
        onward.move_ids.move_line_ids.filtered(lambda line: line.lot_id != self.lots[1]).unlink()
        onward.move_ids.picked = True
        onward.with_context(skip_backorder=True).button_validate()
        for lot, location in ((self.lots[1], warehouse.lot_stock_id), (self.lots[2], receipt.location_dest_id)):
            claim = self._claim_lots(receipt, lot, 1)
            claim.action_submit()
            claim.with_user(self.approver).action_approve()
            back = claim.return_picking_ids
            self.assertEqual((back.location_id, back.move_ids.move_line_ids.lot_id), (location, lot))
            self._ship_return(back)
        self.assertEqual([self._stock_of(lot) for lot in self.lots], [1, 0, 0])


@tagged("post_install", "-at_install")
class TestDaysToSettle(DockClaimCommon):
    def test_days_run_from_submission_to_the_last_document(self):
        claim = self._short_and_damaged()[3]
        with freeze_time("2026-03-02 08:00:00"):
            claim.action_submit()
        with freeze_time("2026-03-04 08:00:00"):
            claim.with_user(self.approver).action_approve()
            self._ship_return(claim.return_picking_ids)
        self.assertEqual(claim.days_to_settle, 0.0, "not settled yet")
        with freeze_time("2026-03-06 20:00:00"):
            claim.sudo().credit_note_ids.with_user(self.accountant).action_post()
            claim.flush_recordset()
        self.assertAlmostEqual(claim.days_to_settle, 4.5)
        claim.sudo().credit_note_ids.with_user(self.accountant).button_draft()
        self.assertEqual(claim.days_to_settle, 0.0, "open again")
