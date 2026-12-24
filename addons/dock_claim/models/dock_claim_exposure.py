from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL

from .dock_claim import MONEY_GROUPS

# The first condition only makes the second one cheap: see ``may_be_short``.
SHORTAGE_DOMAIN = [("may_be_short", "=", True), ("shortage_balance", ">", 0)]


class DockClaimExposure(models.Model):
    """Billed, credited, received and expected quantities of every purchase order line.

    This query is the only definition of "how much can still be claimed". The workflow guard and the dashboard both
    read it, so the number people see is the number the server enforces.

        credit_balance   = billed - credited - reserved by open claims
        shortage_balance = credit_balance - (received - being returned) - still expected - accepted as lost
        surplus_balance  = credit_balance - min(ordered, received - being returned)

    ``surplus_balance`` only matters when more arrived than was ordered. Broken units of an unbilled surplus cost
    nothing, so there is nothing to credit. Below zero, the supplier would be paid for fewer units than are kept.
    """

    _name = "dock.claim.exposure"
    _description = "Unclaimed Supplier Exposure"
    _auto = False
    # Not by amount: ordering by a field the user cannot read raises an access error for dock clerks.
    _order = "shortage_balance desc, id"
    _rec_name = "product_id"

    purchase_line_id = fields.Many2one("purchase.order.line", readonly=True)
    order_id = fields.Many2one("purchase.order", string="Purchase Order", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Supplier", readonly=True)
    product_id = fields.Many2one("product.product", readonly=True)
    uom_id = fields.Many2one("uom.uom", string="Unit", readonly=True)
    company_currency_id = fields.Many2one("res.currency", readonly=True)
    qty_ordered = fields.Float("Ordered", digits="Product Unit", readonly=True)
    qty_billed = fields.Float("Billed", digits="Product Unit", readonly=True)
    qty_credited = fields.Float("Credited", digits="Product Unit", readonly=True)
    qty_reserved = fields.Float("In Open Claims", digits="Product Unit", readonly=True)
    qty_received = fields.Float("Received", digits="Product Unit", readonly=True)
    qty_returning = fields.Float("Being Returned", digits="Product Unit", readonly=True)
    qty_incoming = fields.Float("Still Expected", digits="Product Unit", readonly=True)
    qty_lost = fields.Float("Accepted as Lost", digits="Product Unit", readonly=True)
    qty_drafted = fields.Float(
        "In Drafts", digits="Product Unit", readonly=True, help="Drafts reserve nothing until they are submitted."
    )
    credit_balance = fields.Float("Creditable", digits="Product Unit", readonly=True)
    shortage_balance = fields.Float("Missing", digits="Product Unit", readonly=True)
    surplus_balance = fields.Float("Billed Beyond Kept Goods", digits="Product Unit", readonly=True)
    may_be_short = fields.Boolean(
        readonly=True,
        help="Cheap test on stored columns. A line without it cannot be short, so its balances need no calculation.",
    )
    exposure_amount = fields.Monetary(
        "Money at Risk", currency_field="company_currency_id", readonly=True, groups=MONEY_GROUPS
    )

    # Tells the ORM what to flush before the query runs.
    _depends = {
        "purchase.order": ["state", "partner_id", "company_id"],
        "purchase.order.line": [
            "order_id",
            "product_id",
            "product_uom_id",
            "product_qty",
            "qty_invoiced",
            "qty_received",
            "qty_received_method",
        ],
        "account.move": ["state", "move_type"],
        "account.move.line": ["purchase_line_id", "quantity", "product_uom_id", "balance", "display_type"],
        "stock.move": [
            "purchase_line_id",
            "product_id",
            "state",
            "product_uom",
            "product_uom_qty",
            "location_id",
            "location_dest_id",
            "origin_returned_move_id",
            "to_refund",
        ],
        "dock.claim": ["workflow_state"],
        "dock.claim.line": ["claim_id", "purchase_line_id", "kind", "quantity", "qty_to_return", "qty_to_replace"],
        "dock.claim.loss": ["purchase_line_id", "quantity"],
        "dock.claim.allocation": ["purchase_line_id", "qty_to_credit"],
        "uom.uom": ["factor"],
    }

    @property
    def _table_query(self):
        """One row per stockable order line, except kits.

        A kit is billed as one product and received as its components, so the two quantities cannot be compared.

        The LATERAL subqueries are evaluated per order line through the ``purchase_line_id`` indexes. A lookup of a
        few lines, which is what the guard does, therefore never aggregates the whole ledger.

        ``may_be_short`` lets PostgreSQL drop most lines before those subqueries when all shortages are listed. It
        has to be true for every short line. ``qty_invoiced`` is at least what is posted minus what is credited, so
        a shortage needs either more invoiced than received, or received goods that are on their way back.
        """
        return SQL(
            """
            SELECT balance.*,
                   CASE WHEN balance.shortage_balance > 0 AND balance.qty_billed > 0
                        THEN balance.shortage_balance * balance.billed_value / balance.qty_billed
                        ELSE 0 END AS exposure_amount
              FROM (
                SELECT pol.id,
                       pol.id AS purchase_line_id,
                       pol.order_id,
                       po.company_id,
                       po.partner_id,
                       pol.product_id,
                       pol.product_uom_id AS uom_id,
                       company.currency_id AS company_currency_id,
                       (pol.qty_invoiced > COALESCE(pol.qty_received, 0)
                        OR pol.id IN (SELECT open_return.purchase_line_id
                                        FROM stock_move open_return
                                        JOIN stock_location dest ON dest.id = open_return.location_dest_id
                                       WHERE open_return.state NOT IN ('done', 'cancel')
                                         AND open_return.purchase_line_id IS NOT NULL
                                         AND dest.usage = 'supplier')
                        OR pol.id IN (SELECT claimed_return.purchase_line_id
                                        FROM dock_claim_line claimed_return
                                       WHERE claimed_return.qty_to_return > 0)) AS may_be_short,
                       pol.product_qty AS qty_ordered,
                       bill.billed AS qty_billed,
                       bill.credited AS qty_credited,
                       claim_credit.reserved AS qty_reserved,
                       COALESCE(pol.qty_received, 0) AS qty_received,
                       stock.returning + claim_return.reserved AS qty_returning,
                       stock.incoming + claim_return.to_replace AS qty_incoming,
                       loss.accepted AS qty_lost,
                       claim_return.drafted AS qty_drafted,
                       ROUND((bill.billed - bill.credited - claim_credit.reserved)::numeric, 6) AS credit_balance,
                       ROUND((bill.billed - bill.credited - claim_credit.reserved
                              - (COALESCE(pol.qty_received, 0) - stock.returning - claim_return.reserved)
                              - stock.incoming - claim_return.to_replace - loss.accepted)::numeric, 6)
                           AS shortage_balance,
                       CASE WHEN COALESCE(pol.qty_received, 0) > pol.product_qty
                            THEN ROUND((bill.billed - bill.credited - claim_credit.reserved
                                        - LEAST(pol.product_qty,
                                                pol.qty_received - stock.returning - claim_return.reserved)
                                       )::numeric, 6)
                            ELSE 0 END AS surplus_balance,
                       bill.billed_value
                  FROM purchase_order_line pol
                  JOIN purchase_order po ON po.id = pol.order_id
                  JOIN res_company company ON company.id = po.company_id
                  JOIN uom_uom pol_uom ON pol_uom.id = pol.product_uom_id
                  CROSS JOIN LATERAL (
                    SELECT COALESCE(SUM(aml.quantity * COALESCE(uom.factor / pol_uom.factor, 1))
                                    FILTER (WHERE am.move_type = 'in_invoice' AND am.state = 'posted'), 0) AS billed,
                           COALESCE(SUM(aml.quantity * COALESCE(uom.factor / pol_uom.factor, 1))
                                    FILTER (WHERE am.move_type = 'in_refund' AND am.state != 'cancel'), 0) AS credited,
                           COALESCE(SUM(ABS(aml.balance))
                                    FILTER (WHERE am.move_type = 'in_invoice' AND am.state = 'posted'), 0)
                               AS billed_value
                      FROM account_move_line aml
                      JOIN account_move am ON am.id = aml.move_id
                      LEFT JOIN uom_uom uom ON uom.id = aml.product_uom_id
                     WHERE aml.purchase_line_id = pol.id
                       AND aml.display_type = 'product'
                  ) bill
                  CROSS JOIN LATERAL (
                    SELECT COALESCE(SUM(sm.product_uom_qty * uom.factor / pol_uom.factor)
                                    FILTER (WHERE source.usage = 'supplier' AND dest.usage != 'supplier'), 0)
                               AS incoming,
                           COALESCE(SUM(sm.product_uom_qty * uom.factor / pol_uom.factor)
                                    FILTER (WHERE dest.usage = 'supplier' AND source.usage != 'supplier'
                                              AND (sm.to_refund OR sm.origin_returned_move_id IS NULL)), 0)
                               AS returning
                      FROM stock_move sm
                      JOIN stock_location source ON source.id = sm.location_id
                      JOIN stock_location dest ON dest.id = sm.location_dest_id
                      JOIN uom_uom uom ON uom.id = sm.product_uom
                     WHERE sm.purchase_line_id = pol.id
                       AND sm.product_id = pol.product_id
                       AND sm.state NOT IN ('done', 'cancel')
                  ) stock
                  CROSS JOIN LATERAL (
                    SELECT COALESCE(SUM(line.qty_to_return), 0) AS reserved,
                           COALESCE(SUM(line.qty_to_replace), 0) AS to_replace,
                           COALESCE(SUM(line.quantity)
                                    FILTER (WHERE claim.workflow_state = 'draft' AND line.kind = 'shortage'), 0)
                               AS drafted
                      FROM dock_claim_line line
                      JOIN dock_claim claim ON claim.id = line.claim_id
                     WHERE line.purchase_line_id = pol.id
                  ) claim_return
                  CROSS JOIN LATERAL (
                    SELECT COALESCE(SUM(allocation.qty_to_credit), 0) AS reserved
                      FROM dock_claim_allocation allocation
                     WHERE allocation.purchase_line_id = pol.id
                  ) claim_credit
                  CROSS JOIN LATERAL (
                    SELECT COALESCE(SUM(lost.quantity), 0) AS accepted
                      FROM dock_claim_loss lost
                     WHERE lost.purchase_line_id = pol.id
                  ) loss
                 WHERE po.state = 'purchase'
                   AND pol.display_type IS NULL
                   AND pol.qty_received_method = 'stock_moves'
                   AND NOT EXISTS (SELECT 1
                                     FROM stock_move component
                                    WHERE component.purchase_line_id = pol.id
                                      AND component.product_id != pol.product_id)
              ) balance
            """
        )

    @api.model
    def _get_balances(self, purchase_lines):
        """Fresh balances by order line id.

        sudo: the result contains quantities only for the caller's own order lines, and warehouse staff need to be
        told why a claim is refused although they cannot open vendor bills.
        """
        exposures = self.sudo()
        exposures.invalidate_model()
        return {row.id: row for row in exposures.search([("id", "in", purchase_lines.ids)])}

    def action_create_claims(self):
        """Turn the selected shortages into draft claims, one per purchase order. Units in a draft are left out."""
        self.check_access("read")
        shortages = self.filtered(lambda row: row.uom_id.compare(row.shortage_balance, row.qty_drafted) > 0)
        if not shortages:
            raise UserError(self.env._("Everything missing on the selected lines is already in a claim."))
        vals_list = []
        for order, rows in shortages.grouped("order_id").items():
            receipt = order.picking_ids.filtered(
                lambda picking: picking.state == "done" and picking.picking_type_code == "incoming"
            ).sorted("date_done")[-1:]
            if not receipt:
                raise UserError(self.env._("%s has no validated receipt to claim against.", order.name))
            vals_list.append(
                {
                    "picking_id": receipt.id,
                    "line_ids": [
                        Command.create(
                            {
                                "purchase_line_id": row.purchase_line_id.id,
                                "kind": "shortage",
                                "quantity": row.uom_id.round(row.shortage_balance - row.qty_drafted),
                            }
                        )
                        for row in rows
                    ],
                }
            )
        claims = self.env["dock.claim"].create(vals_list)
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim")
        if len(claims) == 1:
            return {**action, "views": [(False, "form")], "res_id": claims.id}
        return {**action, "domain": [("id", "in", claims.ids)], "context": {}}
