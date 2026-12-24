from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestAcceptedLoss(DockClaimCommon):
    """A shortage that will never be recovered can be closed, with a reason and without touching the bill."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.order = cls._purchase([(cls.bolt, 100, 2.0)])
        cls.receipt = cls._receive(cls.order, {cls.bolt: 90})
        cls.bill = cls._bill(cls.order)

    def _wizard(self, user=None, reason="Delivery note signed without remarks."):
        return (
            self.env["dock.claim.accept.loss"]
            .with_user(user or self.approver)
            .with_context(active_model="dock.claim.exposure", active_ids=self.order.order_line.ids)
            .create({"reason": reason})
        )

    def test_accepted_loss_leaves_the_list_and_is_logged(self):
        self._wizard().action_confirm()
        loss = self.env["dock.claim.loss"].search([])
        self.assertRecordValues(loss, [{"quantity": 10, "amount": 20.0, "create_uid": self.approver.id}])
        self.assertEqual(self._exposure(self.order.order_line).shortage_balance, 0)
        self.assertIn("Delivery note signed", self.order.message_ids[0].body)
        self.assertEqual(self.order.message_ids[0].author_id, self.approver.partner_id)
        self.assertAlmostEqual(self.bill.amount_residual, 220.0)
        with self.assertRefused("only 0 are.*accepted as lost 10|accepted as lost 10"):
            self._claim(self.receipt, [(self.bolt, "shortage", 1)]).action_submit()
        self._claim(self.receipt, [(self.bolt, "damaged", 5)]).action_submit()

    def test_revoking_brings_the_shortage_back(self):
        self._wizard().action_confirm()
        self.env["dock.claim.loss"].with_user(self.approver).search([]).action_revoke()
        self.assertEqual(self._exposure(self.order.order_line).shortage_balance, 10)
        self.assertIn("revoked", self.order.message_ids[0].body)

    def test_units_the_supplier_refused_can_be_accepted_as_lost(self):
        claim = self._claim(self.receipt, [(self.bolt, "shortage", 10)])
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        credit_note = claim.sudo().credit_note_ids
        credit_note.invoice_line_ids.with_user(self.accountant).quantity = 6
        credit_note.with_user(self.accountant).action_post()
        self._wizard().action_confirm()
        self.assertEqual(self.env["dock.claim.loss"].search([]).quantity, 4)

    def test_only_an_approver_decides(self):
        exposure = self.env["dock.claim.exposure"].browse(self.order.order_line.id)
        for user in (self.clerk, self.accountant, self.employee):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self._wizard(user)
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.env["dock.claim.loss"].with_user(user)._accept(exposure.with_user(user), "x")
        with self.assertRaises(AccessError):
            self.env["dock.claim.loss"].with_user(self.approver).create(
                {"purchase_line_id": self.order.order_line.id, "quantity": 1, "reason": "forged"}
            )
        self._wizard().action_confirm()
        with self.assertRaises(AccessError):
            self.env["dock.claim.loss"].with_user(self.clerk).search([]).action_revoke()

    def test_reason_and_missing_goods_are_required(self):
        with self.assertRefused("Give a reason"):
            self._wizard(reason="  ").action_confirm()
        self._claim(self.receipt, [(self.bolt, "shortage", 10)]).action_submit()
        with self.assertRefused("None of the selected lines"):
            self._wizard().action_confirm()

    def test_units_in_a_draft_are_not_drafted_twice(self):
        exposure = self.env["dock.claim.exposure"].with_user(self.clerk).browse(self.order.order_line.id)
        exposure.action_create_claims()
        exposure.invalidate_recordset()
        self.assertEqual((exposure.shortage_balance, exposure.qty_drafted), (10, 10))
        with self.assertRefused("already in a claim"):
            exposure.action_create_claims()
