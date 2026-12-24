import threading
import time
from unittest.mock import patch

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
        for case in ("submit", "approve", "native", "failure"):
            _order, receipt, bill, claim = cls._short_and_damaged()
            cls.cases[case] = {"receipt": receipt, "bill": bill, "claim": claim}
        cls.cases["submit"]["rival"] = cls._claim(
            cls.cases["submit"]["receipt"], [(cls.bolt, "shortage", 10)], user=cls.other_clerk
        )
        for case in ("approve", "native", "failure"):
            cls.cases[case]["claim"].action_submit()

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

    def _race(self, first, second):
        """Hold ``first`` before its commit until ``second`` waits for a lock, then let both finish.

        :return: the exception of each transaction or ``None``, and how many attempts ``second`` needed.
        """
        first_ready, second_started = threading.Event(), threading.Event()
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
                    while not is_blocked(cr):
                        if time.monotonic() > deadline:
                            raise AssertionError("the second transaction never had to wait")
                        time.sleep(0.02)
                    outcome["first"] = None
                except Exception as error:  # noqa: BLE001 - handed over to the assertions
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
                except Exception as error:  # noqa: BLE001
                    outcome["second"] = error
                    cr.rollback()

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
        self.assertIn("claimed as missing, but only 0.0 are", str(error))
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

    def test_failure_after_the_return_was_created_leaves_nothing_behind(self):
        claim = self.cases["failure"]["claim"]
        DockClaim = type(self.env["dock.claim"])

        def approve():
            with self.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                claim.with_env(env).with_user(self.approver.id).action_approve()

        with (
            patch.object(DockClaim, "_create_missing_credit_notes", side_effect=RuntimeError("accounting is down")),
            self.assertRaisesRegex(RuntimeError, "accounting is down"),
        ):
            approve()
        failed = self._fresh(claim)
        self.assertEqual(failed.state, "submitted")
        self.assertFalse(failed.return_picking_ids)
        self.assertFalse(failed.env["stock.picking"].search([("origin", "like", claim.name)]))

        approve()
        recovered = self._fresh(claim)
        self.assertEqual(recovered.state, "approved")
        self.assertEqual((len(recovered.return_picking_ids), len(recovered.credit_note_ids)), (1, 1))
