from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import Form, tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestPayments(DockClaimCommon):
    """Every way to pay a supplier in Odoo Community, against a bill of 220.00 with 33.00 under dispute."""

    def setUp(self):
        super().setUp()
        self.order, self.receipt, self.bill, self.claim = self._short_and_damaged()
        self.claim.action_submit()
        self.other = self._bill(self._purchase([(self.nut, 10, 1.0)]))

    def _journal(self, journal_type):
        return self.env["account.journal"].search(
            [("type", "=", journal_type), ("company_id", "=", self.company_a.id)], limit=1
        )

    def _wizard(self, bills, **values):
        return (
            self.env["account.payment.register"]
            .with_user(self.accountant)
            .with_context(active_model="account.move", active_ids=bills.ids)
            .create(values)
        )

    def _direct_payment(self, amount, partner=None, post=True, **values):
        payment = (
            self.env["account.payment"]
            .with_user(self.accountant)
            .create(
                {
                    "payment_type": "outbound",
                    "partner_type": "supplier",
                    "partner_id": (partner or self.supplier).id,
                    "amount": amount,
                    "journal_id": self._journal("bank").id,
                    **values,
                }
            )
        )
        if post:
            payment.action_post()
        return payment

    def _to_check(self):
        action = self.env["account.move.line"].with_user(self.accountant).action_dock_claim_payments_to_check()
        return self.env["account.move.line"].search(action["domain"])

    # Payment wizard -----------------------------------------------------

    def test_wizard_offers_the_undisputed_part(self):
        wizard = self._wizard(self.bill)
        self.assertAlmostEqual(wizard.amount, 187.0)
        self.assertIn("33.00", wizard.actionable_errors["dock_claim_hold"]["message"])
        wizard.action_create_payments()
        self.assertAlmostEqual(self.bill.amount_residual, 33.0)

        nothing_left = self._wizard(self.bill)
        self.assertAlmostEqual(nothing_left.amount, 0.0)
        with self.assertRefused("Everything still open on this bill"):
            nothing_left.action_create_payments()
        with self.assertRefused("under an open supplier claim"):
            self._wizard(self.bill, amount=1.0).action_create_payments()

    def test_a_corrected_bill_price_moves_the_hold(self):
        """The supplier corrects the price while the claim is open. The hold follows, not the amount at submission."""
        self.bill.button_draft()
        self.bill.invoice_line_ids.price_unit = 4.0
        self.bill.action_post()
        # 15 units at 4.00 plus 10% tax are disputed on a bill of 440.00.
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 66.0)
        self.assertAlmostEqual(self.claim.sudo().amount_company, 60.0)
        self.assertAlmostEqual(self._wizard(self.bill).amount, 374.0)
        with self.assertRefused("under an open supplier claim"):
            self._wizard(self.bill, amount=375.0).action_create_payments()

    def test_a_corrected_bill_price_reaches_the_draft_credit_note(self):
        """The supplier already accepted 12 of the 15 units. Only the price is wrong, so only the price changes."""
        self._as(self.approver, self.claim).action_approve()
        credit_note = self.claim.sudo().credit_note_ids
        credit_note.invoice_line_ids[0].quantity -= 3
        self.assertAlmostEqual(credit_note.amount_untaxed, 24.0)
        self.bill.button_draft()
        self.bill.invoice_line_ids.price_unit = 4.0
        self.bill.action_post()
        self.assertAlmostEqual(credit_note.amount_untaxed, 48.0)
        note = self.claim.message_ids[0].body
        self.assertIn("was corrected", note)
        self.assertNotIn("66", note, "dock clerks read the chatter and see no amounts")
        credit_note.action_post()
        self.assertAlmostEqual(self.claim.sudo().amount_recovered, 48.0)

    def test_a_settled_claim_keeps_its_value_when_the_bill_changes(self):
        self._as(self.approver, self.claim).action_approve()
        self.claim.sudo().credit_note_ids.action_post()
        self.bill.button_draft()
        self.bill.invoice_line_ids.price_unit = 4.0
        self.bill.action_post()
        self.assertAlmostEqual(self.claim.sudo().amount_company, 30.0)
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 0.0)

    def test_wizard_leaves_ordinary_bills_alone(self):
        wizard = self._wizard(self.other)
        self.assertAlmostEqual(wizard.amount, 11.0)
        self.assertFalse(wizard.actionable_errors)

    def test_a_write_off_cannot_close_the_disputed_part(self):
        """ "Mark as fully paid" books the difference as an expense, which loses the money just the same."""
        expense = self.bill.invoice_line_ids.account_id
        wizard = self._wizard(self.bill, amount=187.0)
        wizard.write({"payment_difference_handling": "reconcile", "writeoff_account_id": expense.id})
        with self.assertRefused("under an open supplier claim"):
            wizard.action_create_payments()

    def test_many_bills_are_paid_at_once_except_what_is_disputed(self):
        self._wizard(self.bill | self.other, group_payment=False).action_create_payments()
        self.assertEqual((self.bill.amount_residual, self.other.amount_residual), (33.0, 0.0))

        self._wizard(self.bill | self._bill(self._purchase([(self.nut, 5, 1.0)])), group_payment=False)
        third = self._bill(self._purchase([(self.nut, 20, 1.0)]))
        self._wizard(self.bill | third, group_payment=False).action_create_payments()
        self.assertEqual((self.bill.amount_residual, third.amount_residual), (33.0, 0.0), "nothing more on the first")

    def test_one_payment_for_several_bills(self):
        """187 of the disputed bill and 11 of the other one in one transfer."""
        wizard = self._wizard(self.bill | self.other, group_payment=True)
        self.assertAlmostEqual(wizard.amount, 198.0)
        wizard.action_create_payments()
        self.assertEqual((self.bill.amount_residual, self.other.amount_residual), (33.0, 0.0))
        self.assertEqual(len(self.bill._get_reconciled_payments() | self.other._get_reconciled_payments()), 1)

    def test_grouped_payment_of_several_bills_respects_the_hold(self):
        with self.assertRefused("Pay at most"):
            self._wizard(self.bill | self.other, group_payment=True, amount=231.0).action_create_payments()
        self.assertEqual((self.bill.amount_residual, self.other.amount_residual), (220.0, 11.0))

    def test_payments_to_several_suppliers(self):
        stranger = self.env["res.partner"].create({"name": "Unrelated Supplier"})
        foreign = self._bill(self._purchase([(self.nut, 10, 1.0)], partner=stranger))
        self._wizard(self.bill | foreign).action_create_payments()
        self.assertEqual((self.bill.amount_residual, foreign.amount_residual), (33.0, 0.0))

    def test_instalments(self):
        """Two instalments of 110. The first is payable, only the last one contains the disputed units."""
        term = self.env["account.payment.term"].create(
            {
                "name": "Half now, half in 30 days",
                "line_ids": [
                    Command.create({"value": "percent", "value_amount": 50, "nb_days": 0}),
                    Command.create({"value": "percent", "value_amount": 50, "nb_days": 30}),
                ],
            }
        )
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 85})
        bill = self._bill(order, post=False)
        bill.invoice_payment_term_id = term
        bill.action_post()
        self._claim(receipt, [(self.bolt, "shortage", 15)]).action_submit()
        wizard = self._wizard(bill)
        self.assertAlmostEqual(wizard.amount, 110.0)
        wizard.action_create_payments()
        rest = self._wizard(bill)
        self.assertAlmostEqual(rest.amount, 77.0)
        rest.action_create_payments()
        self.assertAlmostEqual(bill.amount_residual, 33.0)

    def test_no_early_payment_discount_while_a_part_is_disputed(self):
        """The discount closes the whole bill, so it cannot leave a part open. The undisputed 198 is payable."""
        term = self.env["account.payment.term"].create(
            {
                "name": "2/10",
                "early_discount": True,
                "discount_percentage": 2,
                "discount_days": 10,
                "line_ids": [Command.create({"value": "percent", "value_amount": 100, "nb_days": 30})],
            }
        )
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 90})
        bill = self._bill(order, post=False)
        bill.invoice_payment_term_id = term
        bill.action_post()
        self._claim(receipt, [(self.bolt, "shortage", 10)]).action_submit()
        discounted = self._wizard(bill)
        discounted.amount = 215.6
        with self.assertRefused("under an open supplier claim"):
            discounted.action_create_payments()
        for wizard in (self._wizard(bill), self._wizard(bill | self.other, group_payment=False)):
            with self.subTest(bills=len(wizard.line_ids.move_id)), self.cr.savepoint() as savepoint:
                wizard.action_create_payments()
                self.assertAlmostEqual(bill.amount_residual, 22.0)
                savepoint.rollback()
                self.env.invalidate_all()

    # Payments without a bill --------------------------------------------

    def test_payment_without_a_bill_is_listed_when_it_exceeds_what_is_undisputed(self):
        """231 are open with the supplier and 33 disputed, so 198 can be sent without a question."""
        self._direct_payment(198.0)
        self.assertFalse(self._to_check())
        excess = self._direct_payment(0.01)
        self.assertIn(excess.move_id, self._to_check().move_id)
        self.assertAlmostEqual(sum(self._to_check().mapped("amount_residual")), 198.01)

    def test_unrelated_payments_are_not_listed(self):
        stranger = self.env["res.partner"].create({"name": "Unrelated Supplier"})
        self._direct_payment(500.0, partner=stranger)
        self.assertFalse(self._to_check())
        self.assertFalse(self._direct_payment(500.0, partner=stranger, post=False).dock_claim_warning)

    def test_a_listed_payment_leaves_the_list_once_the_claim_is_settled(self):
        self._direct_payment(231.0)
        self.assertTrue(self._to_check())
        self.claim.with_user(self.approver).action_reject("Goods were found")
        self.assertFalse(self._to_check())

    def test_payment_to_an_address_of_the_supplier_is_recognised(self):
        branch = self.env["res.partner"].create({"name": "Desk", "parent_id": self.supplier.id, "type": "contact"})
        self._direct_payment(231.0, partner=branch)
        self.assertTrue(self._to_check())

    def test_payment_form_warns_before_the_money_leaves(self):
        payments = self.env["account.payment"].with_user(self.accountant)
        defaults = {"default_payment_type": "outbound", "default_partner_type": "supplier"}
        with Form(payments.with_context(**defaults)) as form:
            form.partner_id = self.supplier
            form.amount = 198.0
            self.assertFalse(form.dock_claim_warning)
            form.amount = 220.0
            self.assertIn("33.00", form.dock_claim_warning)

    def test_a_credit_note_is_not_a_payment_to_check(self):
        """An unmatched vendor credit note lowers what is owed. It is no money that left."""
        refund = self.other._reverse_moves([{"invoice_date": fields.Date.today()}])
        refund.reversed_entry_id = False
        refund.action_post()
        self.assertFalse(self._to_check())
        self._direct_payment(187.0)
        self.assertFalse(self._to_check())
        self._direct_payment(1.0)
        self.assertTrue(self._to_check())

    # Payments without a journal entry ------------------------------------

    def _without_entries(self):
        """Odoo Enterprise with the Accounting app: a payment method without outstanding account books nothing."""
        lines = self._journal("bank").outbound_payment_method_line_ids
        lines.payment_account_id = False
        return patch.object(type(self.env["account.move"]), "_get_invoice_in_payment_state", lambda _self: "in_payment")

    def test_payment_without_a_journal_entry_respects_the_hold(self):
        with self._without_entries():
            with self.assertRefused("Pay at most"):
                self._wizard(self.bill, amount=220.0).action_create_payments()
            self._wizard(self.bill).action_create_payments()
            payment = self.bill.matched_payment_ids
            self.assertFalse(payment.move_id, "the case this test is about")
            self.assertAlmostEqual(payment.amount, 187.0)
            with self.assertRefused("Pay at most"):
                self._direct_payment(1.0, invoice_ids=[Command.set(self.bill.ids)])
            self._wizard(self.other).action_create_payments()
            self.assertEqual(self.other.payment_state, "in_payment")

    # Several claims and credit notes -------------------------------------

    def test_a_credit_note_of_another_claim_does_not_lift_the_hold(self):
        rival = self._claim(self.receipt, [(self.bolt, "damaged", 20)])
        rival.action_submit()
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 77.0)
        rival.with_user(self.approver).action_approve()
        rival.sudo().credit_note_ids.with_user(self.accountant).action_post()
        self.bill.invalidate_recordset()
        self.assertAlmostEqual(self.bill.amount_residual, 176.0)
        self.assertAlmostEqual(self.bill.dock_claim_disputed_amount, 33.0)
        self.assertAlmostEqual(self._wizard(self.bill).amount, 143.0)

    def test_payment_sent_before_the_claim(self):
        """The bill was paid in part before anybody noticed. The hold covers what is left and is not negative."""
        order = self._purchase([(self.bolt, 100, 2.0)])
        receipt = self._receive(order, {self.bolt: 90})
        bill = self._bill(order)
        self._wizard(bill, amount=210.0).action_create_payments()
        self._claim(receipt, [(self.bolt, "shortage", 10)]).action_submit()
        self.assertAlmostEqual(bill.dock_claim_disputed_amount, 22.0)
        self.assertAlmostEqual(self._wizard(bill).amount, 0.0)
