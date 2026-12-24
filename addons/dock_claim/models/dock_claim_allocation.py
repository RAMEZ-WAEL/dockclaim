from odoo import api, fields, models


class DockClaimAllocation(models.Model):
    """Ledger entry: this claim line takes these units from that vendor bill line.

    Bills of one order can carry different prices, taxes and dates. Recording the source of every unit gives the
    credit note its exact price, tells which bill is under dispute and lets repair create only what is missing.
    Rows are written by the claim workflow only; no role has create, write or delete rights.
    """

    _name = "dock.claim.allocation"
    _description = "Supplier Claim Bill Allocation"
    _order = "claim_line_id, id"

    claim_line_id = fields.Many2one("dock.claim.line", required=True, index=True, ondelete="cascade", readonly=True)
    claim_id = fields.Many2one(related="claim_line_id.claim_id", store=True, index=True)
    purchase_line_id = fields.Many2one(
        related="claim_line_id.purchase_line_id", store=True, index=True, precompute=True
    )
    company_id = fields.Many2one(related="claim_line_id.company_id", store=True, precompute=True)
    bill_line_id = fields.Many2one(
        "account.move.line", string="Bill Line", required=True, index=True, ondelete="restrict", readonly=True
    )
    bill_id = fields.Many2one(related="bill_line_id.move_id", string="Vendor Bill", store=True, precompute=True)
    quantity = fields.Float(digits="Product Unit", required=True, readonly=True)
    uom_id = fields.Many2one(related="claim_line_id.uom_id", string="Unit")

    currency_id = fields.Many2one(related="bill_line_id.currency_id")
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company Currency")
    amount_untaxed = fields.Monetary(compute="_compute_amounts", store=True)
    amount_total = fields.Monetary(string="Amount incl. Tax", compute="_compute_amounts", store=True)
    amount_company = fields.Monetary(
        string="Company Value", compute="_compute_amounts", store=True, currency_field="company_currency_id"
    )

    refund_line_ids = fields.One2many("account.move.line", "dock_claim_allocation_id", string="Credit Note Lines")
    qty_to_credit = fields.Float(
        digits="Product Unit",
        compute="_compute_credit_status",
        store=True,
        help="Units without an active credit note. Zero once the claim is closed.",
    )
    is_credited = fields.Boolean(compute="_compute_credit_status", store=True, help="The credit note is posted.")
    amount_recovered = fields.Monetary(
        compute="_compute_credit_status", store=True, currency_field="company_currency_id"
    )

    _quantity_positive = models.Constraint("CHECK(quantity > 0)", "An allocation needs a positive quantity.")

    # Deliberately not dependent on the bill amounts: the value is a snapshot taken when the units are reserved.
    @api.depends("bill_line_id", "quantity")
    def _compute_amounts(self):
        for allocation in self:
            bill_line = allocation.bill_line_id
            billed = bill_line._dock_claim_qty_in(allocation.uom_id)
            share = allocation.quantity / billed if billed else 0.0
            allocation.amount_untaxed = allocation.currency_id.round(bill_line.price_subtotal * share)
            allocation.amount_total = allocation.currency_id.round(bill_line.price_total * share)
            allocation.amount_company = allocation.company_currency_id.round(abs(bill_line.balance) * share)

    @api.depends("quantity", "claim_id.workflow_state", "refund_line_ids.parent_state", "refund_line_ids.balance")
    def _compute_credit_status(self):
        for allocation in self:
            active = allocation.refund_line_ids.filtered(lambda line: line.parent_state != "cancel")
            posted = active.filtered(lambda line: line.parent_state == "posted")
            is_open = allocation.claim_id.workflow_state in ("submitted", "approved")
            # A credit note for fewer units is the supplier accepting only part of the claim, not a missing document.
            allocation.qty_to_credit = allocation.quantity if is_open and not active else 0.0
            allocation.is_credited = bool(posted)
            allocation.amount_recovered = abs(sum(posted.mapped("balance")))

    def _in_claim_currency(self, amount):
        """The supplier may bill in another currency than the order, and one claim can cover bills in both."""
        return self.currency_id._convert(
            amount, self.claim_id.currency_id, self.company_id, self.bill_id.invoice_date or self.bill_id.date
        )

    def _prepare_credit_note_line_vals(self):
        self.ensure_one()
        bill_line = self.bill_line_id
        bill_uom = bill_line.product_uom_id or self.uom_id
        problems = dict(self.claim_line_id._fields["kind"]._description_selection(self.env))
        return {
            "product_id": bill_line.product_id.id,
            "name": f"{bill_line.name} ({problems[self.claim_line_id.kind]})",
            "account_id": bill_line.account_id.id,
            "quantity": self.uom_id._compute_quantity(self.qty_to_credit, bill_uom),
            "product_uom_id": bill_uom.id,
            "price_unit": bill_line.price_unit,
            "discount": bill_line.discount,
            "tax_ids": [(6, 0, bill_line.tax_ids.ids)],
            "analytic_distribution": bill_line.analytic_distribution,
            "purchase_line_id": bill_line.purchase_line_id.id,
            "dock_claim_allocation_id": self.id,
        }
