from odoo import fields, models
from odoo.tools import SQL

from .dock_claim import MONEY_GROUPS


class DockClaimSupplierReport(models.Model):
    """Billed and claimed value per supplier, company and month of the bill.

    Claimed units are counted in the month of the bill they were billed on, not in the month of the claim. Both sides of
    the rate therefore describe the same goods, and the rate cannot exceed 100 %.
    """

    _name = "dock.claim.supplier.report"
    _description = "Supplier Discrepancy Analysis"
    _auto = False
    _order = "month desc, claimed_value desc, id"
    _rec_name = "partner_id"

    partner_id = fields.Many2one("res.partner", string="Supplier", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    company_currency_id = fields.Many2one("res.currency", readonly=True)
    month = fields.Date(string="Bill Month", readonly=True)
    month_label = fields.Char(string="Month", readonly=True, help="Year and month of the bill date.")
    bill_count = fields.Integer("Bills", readonly=True)
    disputed_bill_count = fields.Integer("Bills With a Claim", readonly=True)
    billed_value = fields.Monetary(
        currency_field="company_currency_id",
        readonly=True,
        groups=MONEY_GROUPS,
        help="Untaxed value of posted vendor bill lines for goods that are received through a transfer.",
    )
    claimed_value = fields.Monetary(
        currency_field="company_currency_id",
        readonly=True,
        groups=MONEY_GROUPS,
        help="Untaxed billed value of the units in submitted, approved and settled claims.",
    )
    recovered_value = fields.Monetary(
        currency_field="company_currency_id",
        readonly=True,
        groups=MONEY_GROUPS,
        help="Untaxed value of posted credit notes and replacement goods of these claims.",
    )
    discrepancy_rate = fields.Float(
        readonly=True, aggregator="avg", groups=MONEY_GROUPS, help="Claimed value divided by billed value."
    )

    _depends = {
        "account.move": ["state", "move_type", "invoice_date", "commercial_partner_id", "company_id"],
        "account.move.line": ["purchase_line_id", "balance", "display_type"],
        "purchase.order.line": ["qty_received_method"],
        "dock.claim.allocation": ["bill_line_id", "amount_company", "amount_recovered"],
    }

    @property
    def _table_query(self):
        return SQL(
            """
            SELECT MIN(bill_line.id) AS id,
                   bill.commercial_partner_id AS partner_id,
                   bill.company_id,
                   company.currency_id AS company_currency_id,
                   DATE_TRUNC('month', bill.invoice_date)::date AS month,
                   TO_CHAR(DATE_TRUNC('month', bill.invoice_date), 'YYYY-MM') AS month_label,
                   COUNT(DISTINCT bill.id) AS bill_count,
                   COUNT(DISTINCT bill.id) FILTER (WHERE claimed.bill_line_id IS NOT NULL) AS disputed_bill_count,
                   SUM(bill_line.balance) AS billed_value,
                   COALESCE(SUM(claimed.claimed), 0) AS claimed_value,
                   COALESCE(SUM(claimed.recovered), 0) AS recovered_value,
                   COALESCE(SUM(claimed.claimed) / NULLIF(SUM(bill_line.balance), 0), 0) AS discrepancy_rate
              FROM account_move_line bill_line
              JOIN account_move bill ON bill.id = bill_line.move_id
              JOIN res_company company ON company.id = bill.company_id
              JOIN purchase_order_line order_line ON order_line.id = bill_line.purchase_line_id
              LEFT JOIN (SELECT bill_line_id, SUM(amount_company) AS claimed, SUM(amount_recovered) AS recovered
                           FROM dock_claim_allocation
                          GROUP BY bill_line_id) claimed ON claimed.bill_line_id = bill_line.id
             WHERE bill.move_type = 'in_invoice'
               AND bill.state = 'posted'
               AND bill_line.display_type = 'product'
               AND order_line.qty_received_method = 'stock_moves'
             GROUP BY bill.commercial_partner_id, bill.company_id, company.currency_id,
                      DATE_TRUNC('month', bill.invoice_date)
            """
        )

    def _read_group_select(self, aggregate_spec, query):
        """The rate of a group is the rate of its totals. The average of the rates would let a tiny bill dominate."""
        if aggregate_spec != "discrepancy_rate:avg":
            return super()._read_group_select(aggregate_spec, query)
        return SQL(
            "COALESCE(SUM(%s) / NULLIF(SUM(%s), 0), 0)",
            self._field_to_sql(self._table, "claimed_value", query),
            self._field_to_sql(self._table, "billed_value", query),
        )

    def action_open_claims(self):
        """Claims on the bills behind this row."""
        self.ensure_one()
        self.check_access("read")
        allocations = self.env["dock.claim.allocation"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("bill_id.commercial_partner_id", "=", self.partner_id.id),
                ("bill_id.invoice_date", ">=", self.month),
                ("bill_id.invoice_date", "<", fields.Date.add(self.month, months=1)),
            ]
        )
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim")
        return {**action, "domain": [("id", "in", allocations.claim_id.ids)], "context": {}, "view_mode": "list,form"}
