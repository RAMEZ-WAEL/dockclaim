from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestUi(HttpCase, DockClaimCommon):
    """Browser tests. Odoo fails a tour on any uncaught browser error."""

    def setUp(self):
        super().setUp()
        self.order = self._purchase([(self.bolt, 100, 2.0)])
        self.receipt = self._receive(self.order, {self.bolt: 90})
        self.bill = self._bill(self.order)

    def test_clerk_raises_a_claim_from_the_receipt(self):
        url = f"/odoo/action-stock.action_picking_tree_incoming/{self.receipt.id}"
        with mute_logger("odoo.http"):  # the tour provokes a refusal
            self.start_tour(url, "dock_claim_clerk_raises_claim", login="dc_clerk")
        claim = self.env["dock.claim"].search([("picking_id", "=", self.receipt.id)])
        self.assertRecordValues(claim, [{"state": "submitted", "requester_id": self.clerk.id}])
        self.assertEqual(claim.line_ids.quantity, 10)

    def test_approver_approves_from_the_overview(self):
        claim = self._claim(self.receipt, [(self.bolt, "shortage", 10), (self.bolt, "damaged", 5)])
        claim.action_submit()
        self.start_tour("/odoo/dockclaim", "dock_claim_approver_approves", login="dc_approver")
        self.assertRecordValues(claim, [{"state": "approved", "decided_by_id": self.approver.id}])
        self.assertAlmostEqual(claim.sudo().credit_note_ids.amount_untaxed, 30.0)

    def test_approver_accepts_a_loss(self):
        self.start_tour("/odoo/unclaimed-shortages", "dock_claim_approver_accepts_loss", login="dc_approver")
        self.assertEqual(self.env["dock.claim.loss"].search([]).quantity, 10)

    def test_employee_is_denied(self):
        with mute_logger("odoo.http"):
            self.start_tour("/odoo/dockclaim", "dock_claim_employee_is_denied", login="dc_employee")


@tagged("post_install", "-at_install")
class TestUiPhone(HttpCase, DockClaimCommon):
    browser_size = "390x844"
    touch_enabled = True

    def test_overview_and_claim_on_a_phone(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        self.start_tour("/odoo/dockclaim", "dock_claim_phone", login="dc_approver")
