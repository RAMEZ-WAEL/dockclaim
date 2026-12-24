from collections import defaultdict

from odoo import fields, models
from odoo.tools import SQL


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    dock_claim_revision = fields.Integer(
        copy=False,
        readonly=True,
        help="Bumped by every claim that reserves quantity on this line. See _dock_claim_lock().",
    )

    def _dock_claim_lock(self):
        """Serialize claims that compete for the quantities of these order lines.

        Odoo runs on REPEATABLE READ. ``SELECT ... FOR UPDATE`` alone is not enough: a transaction that waited for
        the lock would carry on with the snapshot it took *before* waiting and would not see the claim committed
        meanwhile. Writing to the locked row makes PostgreSQL raise a serialization failure in the waiting
        transaction instead, and Odoo replays that request on a fresh snapshot.

        The native flows that change billed or received quantities write to the same row, so they conflict too.
        """
        if not self:
            return
        self.env.flush_all()
        # Ordered locking: two claims sharing several lines cannot deadlock each other.
        self.env.cr.execute(
            SQL("SELECT id FROM purchase_order_line WHERE id IN %s ORDER BY id FOR UPDATE", tuple(self.ids))
        )
        self.env.cr.execute(
            SQL(
                "UPDATE purchase_order_line SET dock_claim_revision = COALESCE(dock_claim_revision, 0) + 1 "
                "WHERE id IN %s",
                tuple(self.ids),
            )
        )
        self.invalidate_recordset(["dock_claim_revision"])

    def _dock_claim_creditable_bill_lines(self):
        """Posted bill lines that still have units to credit, per order line, oldest bill first.

        :return: ``{order_line_id: [{"bill_line": account.move.line, "quantity": float}, ...]}`` in the unit of the
            order line. The entries are plain dicts so the caller can consume them.
        """
        lines = self.env["account.move.line"].search(
            [
                ("purchase_line_id", "in", self.ids),
                ("display_type", "=", "product"),
                ("move_id.move_type", "in", ("in_invoice", "in_refund")),
                ("parent_state", "!=", "cancel"),
            ]
        )
        bill_lines = lines.filtered(
            lambda line: line.move_id.move_type == "in_invoice" and line.parent_state == "posted"
        ).sorted(lambda line: (line.move_id.invoice_date, line.id))

        credited = defaultdict(float)
        for line in lines.filtered(lambda line: line.move_id.move_type == "in_refund"):
            credited[line.purchase_line_id.id, line.move_id.reversed_entry_id.id] += line._dock_claim_qty_in(
                line.purchase_line_id.product_uom_id
            )
        reserved = dict(
            self.env["dock.claim.allocation"]._read_group(
                [("bill_line_id", "in", bill_lines.ids), ("qty_to_credit", ">", 0)],
                ["bill_line_id"],
                ["qty_to_credit:sum"],
            )
        )

        result = {order_line.id: [] for order_line in self}
        for bill_line in bill_lines:
            order_line = bill_line.purchase_line_id
            quantity = bill_line._dock_claim_qty_in(order_line.product_uom_id) - reserved.get(bill_line, 0.0)
            # Credit notes made for this bill first, then credit notes not linked to any bill.
            for key in ((order_line.id, bill_line.move_id.id), (order_line.id, False)):
                used = min(max(quantity, 0.0), credited[key])
                credited[key] -= used
                quantity -= used
            if order_line.product_uom_id.compare(quantity, 0) > 0:
                result[order_line.id].append({"bill_line": bill_line, "quantity": quantity})
        return result
