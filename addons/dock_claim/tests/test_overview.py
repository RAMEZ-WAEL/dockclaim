from datetime import timedelta

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.dock_claim.models.dock_claim_exposure import SHORTAGE_DOMAIN

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestOverview(DockClaimCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Exposure only: billed, short, nobody raised a claim. 4 x 3.00
        order = cls._purchase([(cls.nut, 10, 3.0)])
        cls.unclaimed_receipt = cls._receive(order, {cls.nut: 6})
        cls._bill(order)
        cls.unclaimed_line = order.order_line
        # Settled with a full recovery of 30.00
        cls.settled = cls._short_and_damaged()[3]
        cls.settled.action_submit()
        cls.settled.with_user(cls.approver).action_approve()
        cls._ship_return(cls.settled.return_picking_ids)
        cls.settled.sudo().credit_note_ids.with_user(cls.accountant).action_post()
        # Approved, documents still open
        cls.approved = cls._short_and_damaged()[3]
        cls.approved.action_submit()
        cls.approved.with_user(cls.approver).action_approve()
        # Submitted
        cls.submitted = cls._short_and_damaged()[3]
        cls.submitted.action_submit()

    def _cards(self, user):
        overview = self.env["dock.claim"].with_user(user).get_overview()
        return {card["key"]: card for card in overview["cards"]}, overview

    def test_correction_line_lowers_the_money_at_risk(self):
        """100 units less a line of -10 are 90 units for 180.00, and 10 missing ones are worth 20.00."""
        order = self._purchase([(self.bolt, 100, 2.0)])
        self._receive(order, {self.bolt: 80})
        bill = self._bill(order, post=False)
        correction = {"purchase_line_id": order.order_line.id, "product_id": self.bolt.id, "price_unit": 2.0}
        bill.invoice_line_ids = [Command.create({**correction, "quantity": -10})]
        bill.action_post()
        row = self._exposure(order.order_line)
        self.assertEqual((row.qty_billed, row.shortage_balance), (90, 10))
        self.assertAlmostEqual(row.exposure_amount, 20.0)

    def test_cards_reconcile_with_the_records_they_open(self):
        for user in (self.clerk, self.approver, self.accountant):
            cards, _overview = self._cards(user)
            for key, card in cards.items():
                with self.subTest(user=user.login, card=key):
                    records = self.env[card["res_model"]].with_user(user).search(card["domain"])
                    self.assertEqual(card["count"], len(records))
                    if "amount" in card:
                        field = {
                            "exposure": "exposure_amount",
                            "recovery": "amount_recovered",
                            "payments": "amount_residual",
                        }.get(key, "amount_company")
                        self.assertAlmostEqual(card["amount"], sum(records.mapped(field)))

    def test_values_against_the_native_documents(self):
        cards, overview = self._cards(self.approver)
        self.assertEqual(cards["exposure"]["count"], 4 - 3)
        self.assertAlmostEqual(cards["exposure"]["amount"], 12.0)
        self.assertEqual(cards["to_approve"]["count"], 1)
        self.assertEqual(cards["to_ship"]["count"], 1)
        self.assertEqual(cards["to_credit"]["count"], 1)
        self.assertAlmostEqual(cards["recovery"]["amount"], 30.0)
        self.assertAlmostEqual(cards["recovery"]["rate"], 1.0)
        posted = self.env["account.move"].search([("dock_claim_id", "!=", False), ("state", "=", "posted")])
        self.assertAlmostEqual(cards["recovery"]["amount"], sum(posted.mapped("amount_untaxed")))
        supplier = overview["suppliers"][0]
        self.assertEqual((supplier["claimed"], supplier["recovered"]), (60.0, 30.0))
        self.assertEqual([row["id"] for row in overview["deadlines"]], [self.submitted.id])

    def test_result_figures(self):
        cards, _overview = self._cards(self.approver)
        # Billed: 30.00 with an unclaimed shortage and three times 200.00. Claimed: three times 30.00.
        self.assertEqual((cards["discrepancy"]["billed"], cards["discrepancy"]["claimed"]), (630.0, 90.0))
        self.assertAlmostEqual(cards["discrepancy"]["rate"], 90.0 / 630.0)
        self.settled._workflow_write({"submitted_on": self.settled.settled_on - timedelta(days=6)})
        self.env.flush_all()
        self.assertAlmostEqual(self._cards(self.approver)[0]["days_to_settle"]["days"], 6.0)

    def test_no_result_is_not_shown_as_zero(self):
        company = self.env["res.company"].create({"name": "Quiet Ltd"})
        self.approver.company_ids += company
        claims = self.env["dock.claim"].with_user(self.approver).with_context(allowed_company_ids=company.ids)
        overview = claims.get_overview()
        cards = {card["key"]: card for card in overview["cards"]}
        self.assertIsNone(cards["recovery"]["rate"])
        self.assertIsNone(cards["days_to_settle"]["days"])
        self.assertIsNone(cards["discrepancy"]["rate"])
        self.assertEqual(overview["exposure"]["total"], 0.0)

    def test_exposure_counts_every_unit_once(self):
        """Follow 60.00 of claimed goods through the parts. The total falls only when money really comes back."""

        def parts():
            self.env.invalidate_all()
            exposure = self._cards(self.approver)[1]["exposure"]
            for part in exposure["parts"]:
                records = self.env[part["res_model"]].with_user(self.approver).search(part["domain"])
                self.assertEqual(part["count"], len(records))
            self.assertAlmostEqual(exposure["total"], sum(part["amount"] for part in exposure["parts"]))
            return [part["amount"] for part in exposure["parts"]]

        def payable(moves):
            return moves.line_ids.filtered(lambda line: line.account_id.account_type == "liability_payable")

        # The credit note of the settled claim was used on its own bill when it was posted.
        self.assertEqual(parts(), [12.0, 60.0, 0.0])
        self._claim(self.unclaimed_receipt, [(self.nut, "shortage", 4)]).action_submit()
        self.assertEqual(parts(), [0.0, 72.0, 0.0])
        self.approved.sudo().credit_note_ids.with_user(self.accountant).action_post()
        self.assertEqual(parts(), [0.0, 42.0, 0.0])

        # A bill that was paid before anybody looked at the goods: its credit note has nothing left to settle.
        _order, _receipt, bill, claim = self._short_and_damaged()
        self.env["account.payment.register"].with_user(self.accountant).with_context(
            active_model="account.move", active_ids=bill.ids
        ).create({}).action_create_payments()
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        self.assertEqual(parts(), [0.0, 72.0, 0.0])
        credit_note = claim.sudo().credit_note_ids
        credit_note.with_user(self.accountant).action_post()
        self.assertEqual(parts(), [0.0, 42.0, 30.0])
        next_order = self._purchase([(self.bolt, 100, 2.0)])
        self._receive(next_order)
        payable(credit_note | self._bill(next_order)).with_user(self.accountant).reconcile()
        self.assertEqual(parts(), [0.0, 42.0, 0.0])

    def test_aging_puts_every_open_claim_in_one_bucket(self):
        now = fields.Datetime.now()
        self.submitted._workflow_write({"submitted_on": now - timedelta(days=7)})
        self.approved._workflow_write({"submitted_on": now - timedelta(days=45)})
        for user in (self.clerk, self.approver):
            aging = self._cards(user)[1]["aging"]
            with self.subTest(user=user.login):
                self.assertEqual([bucket["count"] for bucket in aging], [0, 1, 0, 1])
                found = [self.env["dock.claim"].search(bucket["domain"]) for bucket in aging]
                self.assertEqual(found[1] | found[3], self.submitted | self.approved)
        self.assertEqual([bucket["amount"] for bucket in aging], [0.0, 30.0, 0.0, 30.0])

    def test_payments_card_is_for_the_accountant(self):
        payment = (
            self.env["account.payment"]
            .with_user(self.accountant)
            .create(
                {"payment_type": "outbound", "partner_type": "supplier", "partner_id": self.supplier.id, "amount": 9000}
            )
        )
        payment.action_post()
        self.assertEqual(self._cards(self.accountant)[0]["payments"]["count"], 1)
        self.assertIn("settles no bill", payment.dock_claim_warning)
        self.assertNotIn("payments", self._cards(self.approver)[0])

    def test_clerk_gets_no_amount(self):
        cards, overview = self._cards(self.clerk)
        self.assertIsNone(overview["exposure"])
        self.assertFalse([bucket for bucket in overview["aging"] if "amount" in bucket])
        self.assertFalse([key for key, card in cards.items() if "amount" in card or "rate" in card])
        self.assertFalse(overview["suppliers"])
        self.assertNotIn("to_credit", cards)

    def test_lost_document_raises_a_repair_card(self):
        self.assertNotIn("missing", self._cards(self.approver)[0])
        self.approved.return_picking_ids.action_cancel()
        self.assertEqual(self._cards(self.approver)[0]["missing"]["count"], 1)

    def _assert_prefilter_is_complete(self, step):
        Exposure = self.env["dock.claim.exposure"]
        short = Exposure.search([("shortage_balance", ">", 0)])
        self.assertEqual(Exposure.search(SHORTAGE_DOMAIN), short, step)
        return len(short)

    def test_prefilter_never_hides_a_shortage(self):
        """Walk one order through every kind of document and compare the fast list with the complete one."""
        seen = []

        def check(step):
            self.env.invalidate_all()
            seen.append((step, self._assert_prefilter_is_complete(step)))

        order = self._purchase([(self.bolt, 100, 2.0)])
        check("ordered")
        receipt = self._receive(order, {self.bolt: 90}, backorder=True)
        check("partly received")
        bill = self._bill(order, post=False)
        check("draft bill")
        bill.action_post()
        check("billed, backorder open")
        (order.picking_ids - receipt).action_cancel()
        check("backorder cancelled")
        claim = self._claim(receipt, [(self.bolt, "shortage", 10), (self.bolt, "damaged", 5)])
        claim.action_submit()
        check("claimed")
        claim.with_user(self.approver).action_approve()
        check("approved")
        credit_note = claim.sudo().credit_note_ids
        damaged = credit_note.invoice_line_ids.filtered(lambda line: line.quantity == 5)
        damaged.with_user(self.accountant).quantity = 3
        credit_note.with_user(self.accountant).action_post()
        check("supplier refused two damaged units, return still open")
        claim.return_picking_ids.action_cancel()
        check("return cancelled")
        claim.with_user(self.approver).action_repair_documents()
        self._ship_return(claim.return_picking_ids.filtered(lambda picking: picking.state != "cancel"))
        check("returned")
        wizard = self.env["stock.return.picking"].create({"picking_id": receipt.id})
        wizard.product_return_moves.quantity = 7
        wizard.action_create_returns()
        check("plain return without a credit note")
        self.assertGreater(len({count for _step, count in seen}), 1, "the walk has to pass short and complete states")

    def test_exposure_list_creates_grouped_draft_claims(self):
        other = self._purchase([(self.bolt, 5, 1.0), (self.nut, 5, 1.0)])
        self._receive(other, {self.bolt: 3, self.nut: 4})
        self._bill(other)
        rows = self.env["dock.claim.exposure"].with_user(self.clerk).search([("shortage_balance", ">", 0)])
        self.assertEqual(len(rows), 3)
        action = rows.action_create_claims()
        claims = self.env["dock.claim"].search(action["domain"])
        self.assertEqual(len(claims), 2, "one claim per purchase order")
        self.assertEqual(sorted(claims.line_ids.mapped("quantity")), [1, 2, 4])
        self.assertEqual(claims.requester_id, self.clerk)
        claims.with_user(self.clerk).action_submit()
        self.assertFalse(self.env["dock.claim.exposure"].search([("shortage_balance", ">", 0)]))


@tagged("post_install", "-at_install")
class TestDeadlineCron(DockClaimCommon):
    def _activities(self, claim):
        return claim.activity_ids.filtered(
            lambda activity: activity.activity_type_id == self.env.ref("dock_claim.mail_activity_type_deadline")
        )

    def test_reminder_is_sent_once_per_deadline_to_the_right_person(self):
        self.company_a.write({"dock_claim_window_days": 2, "dock_claim_reminder_days": 3})
        draft = self._short_and_damaged()[3]
        submitted = self._short_and_damaged()[3]
        submitted.action_submit()
        decided = self._short_and_damaged()[3]
        decided.action_submit()
        decided.with_user(self.approver).action_reject("no")

        reminded = self.env["dock.claim"]._cron_remind_deadlines()
        self.assertEqual(reminded, draft | submitted)
        self.assertEqual(self._activities(draft).user_id, self.clerk)
        self.assertEqual(self._activities(submitted).user_id, self.approver)
        self.assertEqual(self._activities(draft).date_deadline, draft.deadline_date)

        self.assertFalse(self.env["dock.claim"]._cron_remind_deadlines(), "a second run does nothing")
        self.assertEqual(len(self._activities(draft)), 1)

        draft.picking_id.date_done += timedelta(days=1)
        self.assertEqual(self.env["dock.claim"]._cron_remind_deadlines(), draft, "a new deadline is a new reminder")

    def test_distant_deadline_is_not_reminded(self):
        claim = self._short_and_damaged()[3]
        self.assertGreater(claim.deadline_date, fields.Date.today() + timedelta(days=3))
        self.assertFalse(self.env["dock.claim"]._cron_remind_deadlines())
