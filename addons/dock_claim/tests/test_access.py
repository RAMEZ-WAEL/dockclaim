from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestAccess(DockClaimCommon):
    """Every denial is tested on the server, by calling methods and writes directly as an ordinary user."""

    def setUp(self):
        super().setUp()
        self.order, self.receipt, self.bill, self.claim = self._short_and_damaged()

    def _submit(self):
        self.claim.action_submit()
        return self.claim

    # Role matrix --------------------------------------------------------

    def test_model_access_matrix(self):
        expected = {
            # model: {user: (read, write, create, unlink)}
            "dock.claim": {
                self.employee: (False, False, False, False),
                self.clerk: (True, True, True, True),
                self.approver: (True, True, True, True),
                self.accountant: (True, False, False, False),
            },
            "dock.claim.line": {
                self.employee: (False, False, False, False),
                self.clerk: (True, True, True, True),
                self.approver: (True, True, True, True),
                self.accountant: (True, False, False, False),
            },
            "dock.claim.allocation": {
                self.employee: (False, False, False, False),
                self.clerk: (False, False, False, False),
                self.approver: (True, False, False, False),
                self.accountant: (True, False, False, False),
            },
            "dock.claim.exposure": {
                self.employee: (False, False, False, False),
                self.clerk: (True, False, False, False),
                self.approver: (True, False, False, False),
                self.accountant: (True, False, False, False),
            },
            "dock.claim.loss": {
                self.employee: (False, False, False, False),
                self.clerk: (True, False, False, False),
                self.approver: (True, False, False, False),
                self.accountant: (True, False, False, False),
            },
            "dock.claim.accept.loss": {
                self.employee: (False, False, False, False),
                self.clerk: (False, False, False, False),
                self.approver: (True, True, True, True),
                self.accountant: (False, False, False, False),
            },
            "dock.claim.decision": {
                self.employee: (False, False, False, False),
                self.clerk: (True, True, True, True),
                self.approver: (True, True, True, True),
                self.accountant: (False, False, False, False),
            },
        }
        for model, users in expected.items():
            for user, permissions in users.items():
                for operation, allowed in zip(("read", "write", "create", "unlink"), permissions, strict=False):
                    with self.subTest(model=model, user=user.login, operation=operation):
                        self.assertEqual(self.env[model].with_user(user).has_access(operation), allowed)

    def test_employee_without_role_is_locked_out(self):
        for call in (
            lambda claim: claim.read(["name"]),
            lambda claim: claim.search([]),
            lambda claim: claim.get_overview(),
            lambda claim: claim.action_submit(),
            lambda claim: claim.action_approve(),
            lambda claim: claim.action_reject("x"),
            lambda claim: claim.action_cancel("x"),
            lambda claim: claim.action_repair_documents(),
            lambda claim: claim.env["dock.claim.exposure"].search([]),
            lambda claim: claim.env["dock.claim"].create({"picking_id": self.receipt.id}),
        ):
            with self.assertRaises(AccessError):
                call(self.claim.with_user(self.employee))

    def test_clerk_cannot_decide(self):
        claim = self._submit()
        for user in (self.clerk, self.other_clerk, self.accountant):
            with self.subTest(user=user.login):
                with self.assertRaises(AccessError):
                    claim.with_user(user).action_approve()
                with self.assertRaises(AccessError):
                    claim.with_user(user).action_reject("x")
                with self.assertRaises(AccessError):
                    claim.with_user(user).action_request_changes("x")
        self.assertEqual(claim.state, "submitted")

    def test_decision_wizard_adds_no_rights(self):
        claim = self._submit()
        for decision in ("approve", "reject", "request_changes"):
            wizard = (
                self.env["dock.claim.decision"]
                .with_user(self.clerk)
                .create({"claim_id": claim.id, "decision": decision, "reason": "trying"})
            )
            with self.assertRaises(AccessError):
                wizard.action_confirm()

    def test_nobody_approves_their_own_claim(self):
        claim = self._claim(self.receipt, [(self.bolt, "shortage", 1)], user=self.approver)
        claim.action_submit()
        with self.assertRefused("someone else has to approve"):
            claim.action_approve()

    def test_administrator_is_no_exception(self):
        admin = self.env.ref("base.user_admin")
        admin.write(
            {
                "group_ids": [Command.link(self.env.ref("dock_claim.group_claim_approver").id)],
                "company_ids": [Command.link(self.company_a.id)],
                "company_id": self.company_a.id,
            }
        )
        claim = self._claim(self.receipt, [(self.bolt, "shortage", 1)], user=admin)
        claim.action_submit()
        with self.assertRefused("someone else has to approve"):
            claim.action_approve()

    def test_clerk_changes_only_own_claims(self):
        foreign = self.claim.with_user(self.other_clerk)
        self.assertTrue(foreign.name, "the team can read the claim")
        for call in (
            lambda: foreign.write({"description": "x"}),
            lambda: foreign.line_ids[0].write({"quantity": 1}),
            lambda: foreign.unlink(),
            lambda: foreign.action_submit(),
            lambda: foreign.action_cancel("x"),
        ):
            with self.assertRaises(AccessError):
                call()

    def test_approver_does_not_submit_or_edit_for_others(self):
        with self.assertRefused("Only dc_clerk", AccessError):
            self.claim.with_user(self.approver).action_submit()
        with self.assertRaises(AccessError):
            self.claim.line_ids[0].with_user(self.approver).quantity = 1

    # Forged values ------------------------------------------------------

    def test_workflow_fields_cannot_be_written(self):
        claim = self._submit()
        forged = {
            "state": "settled",
            "workflow_state": "approved",
            "document_state": "done",
            "requester_id": self.other_clerk.id,
            "decided_by_id": self.approver.id,
            "decision_reason": "ok",
            "submitted_on": False,
            "company_id": self.env["res.company"].create({"name": "Elsewhere"}).id,
            "purchase_id": False,
            "amount_company": 1,
            "amount_recovered": 1,
            "deadline_date": "2099-01-01",
            "name": "DCL/FAKE",
        }
        for user in (self.clerk, self.approver):
            for field, value in forged.items():
                with self.subTest(user=user.login, field=field), self.assertRaises(AccessError):
                    claim.with_user(user).write({field: value})

    def test_workflow_fields_cannot_be_created(self):
        Claim = self.env["dock.claim"].with_user(self.clerk)
        for field, value in {
            "workflow_state": "approved",
            "state": "settled",
            "requester_id": self.other_clerk.id,
            "company_id": self.company_a.id,
        }.items():
            with self.subTest(field=field), self.assertRaises(AccessError):
                Claim.create({"picking_id": self.receipt.id, field: value})

    def test_context_defaults_cannot_forge_a_state(self):
        """The context is sent by the client, so default_* keys are as untrusted as the values."""
        claim = (
            self.env["dock.claim"]
            .with_user(self.clerk)
            .with_context(
                default_workflow_state="approved",
                default_state="settled",
                default_document_state="done",
                default_requester_id=self.other_clerk.id,
                default_decided_by_id=self.approver.id,
                default_amount_recovered=999,
                default_description="allowed",
            )
            .create({"picking_id": self.receipt.id})
        )
        self.assertRecordValues(
            claim.sudo(),
            [
                {
                    "state": "draft",
                    "workflow_state": "draft",
                    "document_state": "none",
                    "requester_id": self.clerk.id,
                    "decided_by_id": False,
                    "amount_recovered": 0,
                    "description": "allowed",
                }
            ],
        )

    def test_line_links_cannot_be_forged(self):
        line = self.claim.line_ids[0]
        for field, value in {"move_id": False, "qty_to_return": 0, "product_id": self.nut.id}.items():
            with self.subTest(field=field), self.assertRaises(AccessError):
                line.write({field: value})
        with self.assertRaises(AccessError):
            self.env["dock.claim.line"].with_user(self.clerk).create(
                {"claim_id": self.claim.id, "purchase_line_id": self.order.order_line.id, "allocation_ids": []}
            )
        other = self._claim(self.receipt, [(self.bolt, "wrong_item", 1)])
        with self.assertRefused("moved to another claim"):
            line.claim_id = other

    def test_lines_cannot_be_added_to_a_submitted_claim(self):
        claim = self._submit()
        with self.assertRefused("is Submitted"):
            self.env["dock.claim.line"].with_user(self.clerk).create(
                {"claim_id": claim.id, "purchase_line_id": self.order.order_line.id, "kind": "wrong_item"}
            )

    def test_document_link_needs_an_approved_claim(self):
        claim = self._submit()
        for user in (self.approver, self.accountant):
            with self.subTest(user=user.login), self.assertRefused("does not match supplier claim"):
                self.env["account.move"].with_user(user).with_company(self.company_a).create(
                    {
                        "move_type": "in_refund",
                        "partner_id": self.supplier.id,
                        "reversed_entry_id": self.bill.id,
                        "dock_claim_id": claim.id,
                    }
                )

    # Amounts ------------------------------------------------------------

    def test_clerk_never_sees_amounts(self):
        claim = self._submit()
        for field in ("amount_untaxed", "amount_total", "amount_company", "amount_recovered", "credit_note_ids"):
            with self.subTest(field=field), self.assertRaises(AccessError):
                claim.read([field])
            self.assertNotIn(field, claim.fields_get())
        with self.assertRaises(AccessError):
            self.env["dock.claim"].with_user(self.clerk).search([("amount_company", ">", 1)])
        with self.assertRaises(AccessError):
            self.env["dock.claim"].with_user(self.clerk).formatted_read_group([], [], ["amount_company:sum"])
        with self.assertRaises(AccessError):
            self.env["dock.claim.exposure"].with_user(self.clerk).search([]).read(["exposure_amount"])
        self.assertAlmostEqual(claim.with_user(self.accountant).amount_untaxed, 30.0)

    def test_ordinary_users_keep_working_with_receipts(self):
        """The addon must not break transfers for people without a claim role."""
        user = self._create_role_user("dc_stock", "stock.group_stock_user")
        receipt = self.receipt.with_user(user)
        self.assertEqual(receipt.dock_claim_count, 0)
        receipt.read(["name", "dock_claim_count"])
        self._submit().with_user(self.approver).action_approve()
        picking = self.claim.return_picking_ids
        self._ship_return(picking, user=user)
        self.assertTrue(all(move.state == "done" for move in self.claim.line_ids.return_move_ids))


@tagged("post_install", "-at_install")
class TestReportAccess(HttpCase, DockClaimCommon):
    def setUp(self):
        super().setUp()
        _order, _receipt, _bill, self.claim = self._short_and_damaged()
        self.claim.action_submit()
        self.claim.with_user(self.approver).action_approve()

    def _get_notice(self, login):
        self.authenticate(login, login)
        return self.url_open(f"/report/html/dock_claim.report_claim_notice/{self.claim.id}")

    def test_report_url_follows_the_same_access_rules(self):
        """The report controller does not check the groups of the print button. The field groups still hold."""
        self.assertIn("Credit requested", self._get_notice("dc_approver").text)
        for login in ("dc_employee", "dc_clerk"):
            with self.subTest(login=login):
                with mute_logger("odoo.http"):
                    response = self._get_notice(login)
                self.assertNotEqual(response.status_code, 200)
                self.assertNotIn("Credit requested", response.text)
