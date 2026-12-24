from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestMultiCompany(DockClaimCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_b = cls._create_company(name="Southgate Trading", currency_id=cls.env.ref("base.EUR").id)
        cls.env.ref("base.EUR").active = True
        cls.clerk_b = cls._create_role_user("dc_clerk_b", "dock_claim.group_dock_clerk", cls.company_b)
        cls.approver_b = cls._create_role_user("dc_approver_b", "dock_claim.group_claim_approver", cls.company_b)
        both = cls.company_a | cls.company_b
        cls.approver_ab = cls._create_role_user("dc_approver_ab", "dock_claim.group_claim_approver", both)
        cls.clerk_ab = cls._create_role_user("dc_clerk_ab", "dock_claim.group_dock_clerk", both)

        cls.order_a = cls._purchase([(cls.bolt, 10, 2.0)])
        cls.receipt_a = cls._receive(cls.order_a, {cls.bolt: 6})
        cls._bill(cls.order_a)
        cls.order_b = cls._purchase([(cls.bolt, 10, 2.0)], company=cls.company_b)
        cls.receipt_b = cls._receive(cls.order_b, {cls.bolt: 7})
        cls._bill(cls.order_b)
        cls.claim_a = cls._claim(cls.receipt_a, [(cls.bolt, "shortage", 4)])
        cls.claim_b = cls._claim(cls.receipt_b, [(cls.bolt, "shortage", 3)], user=cls.clerk_b)

    def test_company_comes_from_the_receipt(self):
        claim = self._claim(self.receipt_b, [], user=self.clerk_ab)
        self.assertEqual(claim.company_id, self.company_b)

    def test_claims_of_another_company_are_invisible(self):
        self.assertEqual(self._as(self.approver_b, self.env["dock.claim"]).search([]), self.claim_b)
        with self.assertRaises(AccessError):
            self._as(self.approver_b, self.claim_a).read(["name"])
        with self.assertRaises(AccessError):
            self._as(self.approver_b, self.claim_a.line_ids).read(["quantity"])
        self.claim_a.action_submit()
        with self.assertRaises(AccessError):
            self._as(self.approver_b, self.claim_a).action_approve()
        exposures = self._as(self.approver_b, self.env["dock.claim.exposure"]).search([])
        self.assertEqual(exposures.company_id, self.company_b)

    def test_overview_is_limited_to_the_selected_companies(self):
        Claim = self._as(self.approver_ab, self.env["dock.claim"])

        def exposure_count(companies):
            overview = Claim.with_context(allowed_company_ids=companies.ids).get_overview()
            return next(card["count"] for card in overview["cards"] if card["key"] == "exposure")

        self.assertEqual(exposure_count(self.company_a), 1)
        self.assertEqual(exposure_count(self.company_b), 1)
        self.assertEqual(exposure_count(self.company_a | self.company_b), 2)

    def test_line_cannot_mix_companies(self):
        """A user with access to both companies must still not combine them."""
        with self.assertRaises(UserError):
            self._as(self.clerk_ab, self.env["dock.claim"]).create(
                {
                    "picking_id": self.receipt_a.id,
                    "line_ids": [Command.create({"purchase_line_id": self.order_b.order_line.id, "quantity": 1})],
                }
            )

    def test_documents_are_created_in_the_company_of_the_claim(self):
        """The approver works in company A while approving a claim of company B."""
        self.claim_b.action_submit()
        claim = self._as(self.approver_ab, self.claim_b).with_context(
            allowed_company_ids=[self.company_a.id, self.company_b.id]
        )
        self.assertEqual(claim.env.company, self.company_a)
        claim.action_approve()
        credit_note = self.claim_b.sudo().credit_note_ids
        self.assertEqual(credit_note.company_id, self.company_b)
        self.assertEqual(credit_note.journal_id.company_id, self.company_b)

    def test_document_cannot_be_linked_across_companies(self):
        self.claim_b.action_submit()
        self._as(self.approver_b, self.claim_b).action_approve()
        bill_a = self.order_a.invoice_ids
        with self.assertRaises(UserError):
            bill_a.dock_claim_id = self.claim_b
