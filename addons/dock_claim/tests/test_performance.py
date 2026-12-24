from odoo.tests import tagged

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestPerformance(DockClaimCommon):
    def _claim_with(self, line_count):
        products = [self._create_goods(f"Part {line_count}-{index}") for index in range(line_count)]
        order = self._purchase([(product, 10, 2.0) for product in products])
        receipt = self._receive(order, dict.fromkeys(products, 8))
        self._bill(order)
        claim = self._claim(receipt, [(product, "shortage", 2) for product in products])
        claim.action_submit()
        return claim

    def _count_queries(self, function):
        self.env.flush_all()
        self.env.invalidate_all()
        before = self.cr.sql_log_count
        function()
        return self.cr.sql_log_count - before

    def test_quantity_guard_does_not_query_per_line(self):
        small, large = self._claim_with(2), self._claim_with(25)
        self._count_queries(small._check_quantities)
        self.assertEqual(
            self._count_queries(large._check_quantities), self._count_queries(small._check_quantities)
        )

    def test_overview_does_not_query_per_claim(self):
        self._claim_with(1)
        overview = self.env["dock.claim"].with_user(self.approver).get_overview
        self._count_queries(overview)
        few = self._count_queries(overview)
        for _index in range(6):
            self._claim_with(1)
        self._count_queries(overview)  # creating products cleared the ORM caches
        self.assertLessEqual(self._count_queries(overview), few)
