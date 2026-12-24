import threading
import time
from unittest.mock import patch

import psycopg2

from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError
from odoo.orm.registry import DummyRLock, Registry
from odoo.service.model import retrying
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestConcurrency(DockClaimCommon):
    """Two real PostgreSQL transactions compete for the same goods.

    A TransactionCase runs in one transaction that is never committed, which cannot show a race. This class commits
    its fixtures and uses independent cursors with Odoo's own retry loop, exactly like two HTTP workers. It needs a
    disposable database and runs after every other class, because its data stays.
    """

    test_sequence = 1000

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.second_approver = cls._create_role_user("dc_approver2", "dock_claim.group_claim_approver")
        cls.cases = {}
        submitted = (
            "approve",
            "native",
            "failure",
            "late_failure",
            "killed",
            "cancel",
            "delivery",
            "pay_during_approval",
            "pay_during_credit",
            "repair",
        )
        for case in ("submit", "pay_first", "claim_first", "loss", "two_losses", *submitted):
            _order, receipt, bill, claim = cls._short_and_damaged()
            cls.cases[case] = {"receipt": receipt, "bill": bill, "claim": claim}
        cls.cases["submit"]["rival"] = cls._claim(
            cls.cases["submit"]["receipt"], [(cls.bolt, "shortage", 10)], user=cls.other_clerk
        )
        for case in submitted:
            cls.cases[case]["claim"].action_submit()

        for case in ("pay_during_credit", "repair"):
            cls.cases[case]["claim"].with_user(cls.approver).action_approve()
        cls.cases["repair"]["claim"].return_picking_ids.action_cancel()
        delivery = cls.cases["delivery"]["receipt"].copy()
        delivery.move_ids.product_uom_qty = 10
        delivery.action_confirm()
        delivery.move_ids.write({"quantity": 10, "picked": True})
        cls.cases["delivery"]["late"] = delivery

        order = cls._purchase([(cls.bolt, 10, 2.0), (cls.nut, 10, 2.0)])
        receipt = cls._receive(order, {cls.bolt: 6, cls.nut: 6})
        cls._bill(order)
        cls.cases["order"] = {
            "claim": cls._claim(receipt, [(cls.bolt, "shortage", 2), (cls.nut, "shortage", 2)]),
            "rival": cls._claim(receipt, [(cls.nut, "shortage", 2), (cls.bolt, "shortage", 2)]),
        }

        cls.commit_patcher.stop()
        cls.cr.commit()
        cls.commit_patcher.start()

    def _race(self, first, second, must_wait=True):
        """Hold ``first`` before its commit until ``second`` waits for a lock, then let both finish.

        With ``must_wait=False`` the two are expected not to touch the same rows: ``second`` then runs completely
        while ``first`` is still open, which is the worst case for a check that reads what the other one writes.

        :return: the exception of each transaction or ``None``, and how many attempts ``second`` needed.
        """
        first_ready, second_started, second_done = (threading.Event() for _event in range(3))
        outcome, attempts, pids = {}, [], {}

        def is_blocked(cr):
            cr.execute("SELECT count(*) FROM pg_locks WHERE pid = %s AND NOT granted", [pids["second"]])
            return cr.fetchone()[0]

        def run_first():
            with self.registry.cursor() as cr:
                try:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    first(env)
                    env.flush_all()
                    first_ready.set()
                    second_started.wait(20)
                    deadline = time.monotonic() + 20
                    while must_wait and not is_blocked(cr):
                        if time.monotonic() > deadline:
                            raise AssertionError("the second transaction never had to wait")
                        time.sleep(0.02)
                    if not must_wait:
                        self.assertTrue(second_done.wait(30), "the second transaction was blocked after all")
                    outcome["first"] = None
                except Exception as error:
                    outcome["first"] = error
                    cr.rollback()
                finally:
                    first_ready.set()

        def run_second():
            first_ready.wait(20)
            with self.registry.cursor() as cr:
                pids["second"] = cr._cnx.get_backend_pid()
                env = api.Environment(cr, SUPERUSER_ID, {})

                def attempt():
                    attempts.append(1)
                    # Take the snapshot before waiting, like a request that already read something.
                    env.cr.execute("SELECT count(*) FROM dock_claim")
                    second_started.set()
                    second(env)

                try:
                    with patch("odoo.service.model.time.sleep"):
                        retrying(attempt, env)
                    outcome["second"] = None
                except Exception as error:
                    outcome["second"] = error
                    cr.rollback()
            second_done.set()

        threads = [threading.Thread(target=target, daemon=True) for target in (run_first, run_second)]
        # The main thread holds the registry lock while tests run. Odoo's own test mode replaces it the same way.
        with patch.object(Registry, "_lock", DummyRLock()):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
        self.assertFalse(any(thread.is_alive() for thread in threads), "the transactions are deadlocked")
        self.assertIsNone(outcome["first"])
        return outcome["second"], len(attempts)

    def _fresh(self, record):
        """Read a record in a new transaction, so only committed data counts."""
        cr = self.registry.cursor()
        self.addCleanup(cr.close)
        return api.Environment(cr, SUPERUSER_ID, {})[record._name].browse(record.id)

    @mute_logger("odoo.sql_db")
    def test_two_claims_for_the_same_missing_units(self):
        claim, rival = self.cases["submit"]["claim"], self.cases["submit"]["rival"]
        error, attempts = self._race(
            lambda env: claim.with_env(env).with_user(self.clerk.id).action_submit(),
            lambda env: rival.with_env(env).with_user(self.other_clerk.id).action_submit(),
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("claimed as missing, but only 0 are", str(error))
        self.assertEqual(attempts, 2, "replayed once on a fresh snapshot")
        self.assertEqual(self._fresh(claim).state, "submitted")
        self.assertEqual(self._fresh(rival).state, "draft")
        self.assertFalse(self._fresh(rival).allocation_ids)

    @mute_logger("odoo.sql_db")
    def test_two_approvers_click_at_the_same_time(self):
        claim = self.cases["approve"]["claim"]
        error, attempts = self._race(
            lambda env: claim.with_env(env).with_user(self.approver.id).action_approve(),
            lambda env: claim.with_env(env).with_user(self.second_approver.id).action_approve(),
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("is Approved", str(error))
        self.assertEqual(attempts, 2)
        claim = self._fresh(claim)
        self.assertEqual(claim.decided_by_id.id, self.approver.id)
        self.assertEqual(len(claim.credit_note_ids), 1)
        self.assertEqual(len(claim.return_picking_ids), 1)

    @mute_logger("odoo.sql_db")
    def test_native_credit_note_races_with_the_approval(self):
        """An accountant credits the bill natively while the approver decides."""
        claim, bill = self.cases["native"]["claim"], self.cases["native"]["bill"]

        def credit_natively(env):
            env["account.move.reversal"].with_context(active_model="account.move", active_ids=bill.ids).create(
                {"journal_id": bill.journal_id.id}
            ).refund_moves()

        error, attempts = self._race(
            credit_natively, lambda env: claim.with_env(env).with_user(self.approver.id).action_approve()
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("more units would be credited than were billed", str(error))
        self.assertEqual(attempts, 2)
        claim = self._fresh(claim)
        self.assertEqual(claim.state, "submitted")
        self.assertFalse(claim.credit_note_ids or claim.return_picking_ids)

    @mute_logger("odoo.sql_db")
    def test_claims_sharing_lines_in_opposite_order_do_not_deadlock(self):
        claim, rival = self.cases["order"]["claim"], self.cases["order"]["rival"]
        error, attempts = self._race(
            lambda env: claim.with_env(env).with_user(self.clerk.id).action_submit(),
            lambda env: rival.with_env(env).with_user(self.clerk.id).action_submit(),
        )
        self.assertIsNone(error, "both fit into the four missing units per product")
        self.assertEqual(attempts, 2)
        self.assertEqual(self._fresh(rival).state, "submitted")

    def _accept_loss(self, case, user):
        shortage = self._exposure(case["claim"].purchase_id.order_line)

        def accept(env):
            rows = shortage.with_env(env).with_user(user.id)
            env["dock.claim.loss"].with_user(user.id)._accept(rows, "Supplier refused")

        return accept

    @mute_logger("odoo.sql_db")
    def test_loss_and_claim_for_the_same_missing_units(self):
        """Giving up the units touches no bill. Only the order line can tell the two transactions apart."""
        case = self.cases["loss"]
        error, attempts = self._race(
            self._accept_loss(case, self.approver),
            lambda env: case["claim"].with_env(env).with_user(self.clerk.id).action_submit(),
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("are claimed as missing, but only 0 are", str(error))
        self.assertEqual(attempts, 2)
        self.assertEqual(self._fresh(case["claim"]).state, "draft")

    @mute_logger("odoo.sql_db")
    def test_two_approvers_accept_the_same_loss(self):
        case = self.cases["two_losses"]
        error, attempts = self._race(
            self._accept_loss(case, self.approver), self._accept_loss(case, self.second_approver)
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("missing goods left", str(error))
        self.assertEqual(attempts, 2)
        order_line = self._fresh(case["claim"]).purchase_id.order_line
        losses = order_line.env["dock.claim.loss"].search([("purchase_line_id", "=", order_line.id)])
        self.assertEqual(losses.mapped("quantity"), [10.0])

    # Payments ------------------------------------------------------------

    def _pay(self, bill, amount=None):
        def pay(env):
            env["account.payment.register"].with_user(self.accountant.id).with_context(
                active_model="account.move", active_ids=bill.ids
            ).create({"amount": amount} if amount else {}).action_create_payments()

        return pay

    @mute_logger("odoo.sql_db")
    def test_claim_and_full_payment_at_the_same_time_claim_first(self):
        """The payment looked at the bill before the claim existed. It is repeated and sees the claim."""
        case = self.cases["claim_first"]
        error, attempts = self._race(
            lambda env: case["claim"].with_env(env).with_user(self.clerk.id).action_submit(),
            self._pay(case["bill"], 220.0),
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("under an open supplier claim", str(error))
        self.assertEqual(attempts, 2)
        self.assertAlmostEqual(self._fresh(case["bill"]).amount_residual, 220.0)

    @mute_logger("odoo.sql_db")
    def test_claim_and_full_payment_at_the_same_time_payment_first(self):
        """The money is gone. The claim is still valid, and its credit note becomes a credit with the supplier."""
        case = self.cases["pay_first"]
        error, attempts = self._race(
            self._pay(case["bill"], 220.0),
            lambda env: case["claim"].with_env(env).with_user(self.clerk.id).action_submit(),
        )
        self.assertIsNone(error)
        self.assertEqual(attempts, 2)
        self.assertEqual(self._fresh(case["claim"]).state, "submitted")
        self.assertAlmostEqual(self._fresh(case["bill"]).amount_residual, 0.0)

    @mute_logger("odoo.sql_db")
    def test_payment_during_the_approval(self):
        """Both work on the same bill without a conflict: the hold is the same before and after the approval."""
        case = self.cases["pay_during_approval"]
        error, _attempts = self._race(
            lambda env: case["claim"].with_env(env).with_user(self.approver.id).action_approve(),
            self._pay(case["bill"]),
            must_wait=False,
        )
        self.assertIsNone(error)
        self.assertAlmostEqual(self._fresh(case["bill"]).amount_residual, 33.0)
        claim = self._fresh(case["claim"])
        self.assertEqual((claim.state, len(claim.credit_note_ids)), ("approved", 1))

    @mute_logger("odoo.sql_db")
    def test_payment_while_the_credit_note_is_posted(self):
        """Together they settle the bill exactly. Neither overwrites the balance the other one left."""
        case = self.cases["pay_during_credit"]
        credit_note = case["claim"].sudo().credit_note_ids
        error, attempts = self._race(
            lambda env: credit_note.with_env(env).with_user(self.accountant.id).action_post(), self._pay(case["bill"])
        )
        self.assertIsNone(error)
        self.assertEqual(attempts, 2)
        bill = self._fresh(case["bill"])
        self.assertAlmostEqual(bill.amount_residual, 0.0)
        partials = bill.line_ids.matched_debit_ids
        self.assertEqual(sorted(partials.mapped("amount")), [33.0, 187.0])

    # Goods and decisions -------------------------------------------------

    @mute_logger("odoo.sql_db")
    def test_delivery_during_the_approval(self):
        """The truck with the missing goods is unloaded while the approver clicks."""
        case = self.cases["delivery"]
        error, attempts = self._race(
            lambda env: case["late"].with_env(env).button_validate(),
            lambda env: case["claim"].with_env(env).with_user(self.approver.id).action_approve(),
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("claimed as missing, but only 0 are", str(error))
        self.assertEqual(attempts, 2)
        claim = self._fresh(case["claim"])
        self.assertEqual(claim.state, "submitted")
        self.assertFalse(claim.return_picking_ids or claim.credit_note_ids)

    @mute_logger("odoo.sql_db")
    def test_cancellation_during_the_approval(self):
        claim = self.cases["cancel"]["claim"]
        error, attempts = self._race(
            lambda env: claim.with_env(env).with_user(self.clerk.id).action_cancel("Counted again"),
            lambda env: claim.with_env(env).with_user(self.approver.id).action_approve(),
        )
        self.assertIsInstance(error, UserError)
        self.assertIn("is Cancelled", str(error))
        self.assertEqual(attempts, 2)
        claim = self._fresh(claim)
        self.assertEqual(claim.state, "cancelled")
        self.assertFalse(claim.return_picking_ids or claim.credit_note_ids or claim.line_ids.allocation_ids)

    @mute_logger("odoo.sql_db")
    def test_two_repairs_create_one_document(self):
        claim = self.cases["repair"]["claim"]
        self.assertEqual(self._fresh(claim).document_state, "missing")
        error, _attempts = self._race(
            lambda env: claim.with_env(env).with_user(self.approver.id).action_repair_documents(),
            lambda env: claim.with_env(env).with_user(self.second_approver.id).action_repair_documents(),
        )
        self.assertIsNone(error)
        pickings = self._fresh(claim).return_picking_ids
        self.assertEqual(len(pickings.filtered(lambda picking: picking.state != "cancel")), 1)

    # Interruptions -------------------------------------------------------

    def _approve(self, claim):
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            claim.with_env(env).with_user(self.approver.id).action_approve()

    def _assert_untouched_then_approve(self, claim):
        """Nothing of the failed attempt is left, and the same click works afterwards, once."""
        failed = self._fresh(claim)
        self.assertEqual(failed.state, "submitted")
        self.assertFalse(failed.return_picking_ids or failed.credit_note_ids)
        self.assertFalse(failed.env["stock.picking"].search([("origin", "like", claim.name)]))
        self.assertFalse(failed.env["account.move"].search([("ref", "=", claim.name)]))
        self._approve(claim)
        with self.assertRaisesRegex(UserError, "is Approved"):
            self._approve(claim)
        recovered = self._fresh(claim)
        self.assertEqual(recovered.state, "approved")
        self.assertEqual((len(recovered.return_picking_ids), len(recovered.credit_note_ids)), (1, 1))

    def test_failure_after_the_return_was_created_leaves_nothing_behind(self):
        claim = self.cases["failure"]["claim"]
        with (
            patch.object(
                type(self.env["dock.claim"]),
                "_create_missing_credit_notes",
                side_effect=RuntimeError("accounting is down"),
            ),
            self.assertRaisesRegex(RuntimeError, "accounting is down"),
        ):
            self._approve(claim)
        self._assert_untouched_then_approve(claim)

    def test_failure_after_the_credit_note_was_created_leaves_nothing_behind(self):
        claim = self.cases["late_failure"]["claim"]
        DockClaim = type(self.env["dock.claim"])
        create_credit_notes = DockClaim._create_missing_credit_notes
        created = []

        def fail_afterwards(records):
            create_credit_notes(records)
            created.extend(records.credit_note_ids.ids)
            raise RuntimeError("the disk is full")

        with (
            patch.object(DockClaim, "_create_missing_credit_notes", fail_afterwards),
            self.assertRaisesRegex(RuntimeError, "the disk is full"),
        ):
            self._approve(claim)
        self.assertTrue(created, "the credit note existed when the failure happened")
        self._assert_untouched_then_approve(claim)

    @mute_logger("odoo.sql_db")
    def test_killed_worker_leaves_nothing_behind(self):
        """The connection dies in the middle of the approval, as when a worker is killed. PostgreSQL cleans up."""
        claim = self.cases["killed"]["claim"]

        def die(records):
            records.env.flush_all()
            records.env.cr.execute("SELECT pg_terminate_backend(pg_backend_pid())")

        with (
            patch.object(type(self.env["dock.claim"]), "_create_missing_credit_notes", die),
            self.assertRaises(psycopg2.OperationalError),
        ):
            self._approve(claim)
        self._assert_untouched_then_approve(claim)
