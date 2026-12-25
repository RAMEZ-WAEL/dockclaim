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
    qty_replaced = fields.Float(string="Replaced", digits="Product Unit", compute="_compute_credit_status", store=True)
    is_credited = fields.Boolean(compute="_compute_credit_status", store=True, help="The credit note is posted.")
    is_resolved = fields.Boolean(
        compute="_compute_credit_status", store=True, help="The credit note is posted or every unit was replaced."
    )
    amount_disputed = fields.Monetary(
        string="On Hold",
        compute="_compute_credit_status",
        store=True,
        help="Billed amount of the units, taxes included, that must not be paid yet. In the currency of the bill.",
    )
    amount_disputed_company = fields.Monetary(
        string="Still Disputed", compute="_compute_credit_status", store=True, currency_field="company_currency_id"
    )
    amount_recovered = fields.Monetary(
        compute="_compute_credit_status", store=True, currency_field="company_currency_id"
    )

    _quantity_positive = models.Constraint("CHECK(quantity > 0)", "An allocation needs a positive quantity.")

    # Deliberately not dependent on the bill amounts: a settled claim keeps its value. When a bill is posted again,
    # account.move._dock_claim_revalue updates the open claims.
    @api.depends("bill_line_id", "quantity")
    def _compute_amounts(self):
        for allocation in self:
            bill_line = allocation.bill_line_id
            billed = bill_line._dock_claim_qty_in(allocation.uom_id)
            share = allocation.quantity / billed if billed else 0.0
            allocation.amount_untaxed = allocation.currency_id.round(bill_line.price_subtotal * share)
            allocation.amount_total = allocation.currency_id.round(bill_line.price_total * share)
            allocation.amount_company = allocation.company_currency_id.round(abs(bill_line.balance) * share)

    @api.depends(
        "quantity",
        "amount_total",
        "amount_company",
        "claim_id.workflow_state",
        "claim_id.resolution",
        "claim_line_id.qty_replaced",
        "claim_line_id.allocation_ids.quantity",
        "refund_line_ids.parent_state",
        "refund_line_ids.balance",
    )
    def _compute_credit_status(self):
        for allocation in self:
            uom, state = allocation.uom_id, allocation.claim_id.workflow_state
            active = allocation.refund_line_ids.filtered(lambda line: line.parent_state != "cancel")
            posted = active.filtered(lambda line: line.parent_state == "posted")
            replaced = uom.round(min(max(allocation._qty_replaced_before(), 0.0), allocation.quantity))
            remaining = uom.round(allocation.quantity - replaced)
            # An approved replacement takes no credit: its units are expected goods from then on.
            needs_credit = state == "submitted" or (state == "approved" and allocation.claim_id.resolution == "refund")
            # A credit note for fewer units is the supplier accepting only part of the claim, not a missing document.
            allocation.qty_to_credit = remaining if needs_credit and not active else 0.0
            allocation.qty_replaced = replaced
            allocation.is_credited = bool(posted)
            allocation.is_resolved = bool(posted) or uom.is_zero(remaining)
            is_disputed = state in ("submitted", "approved") and not posted
            open_share = remaining / allocation.quantity if is_disputed and allocation.quantity else 0.0
            allocation.amount_disputed = allocation.currency_id.round(allocation.amount_total * open_share)
            allocation.amount_disputed_company = allocation.company_currency_id.round(
                allocation.amount_company * open_share
            )
            replaced_value = allocation.amount_company * replaced / allocation.quantity if allocation.quantity else 0.0
            allocation.amount_recovered = abs(sum(posted.mapped("balance"))) + allocation.company_currency_id.round(
                replaced_value
            )

    def _qty_replaced_before(self):
        """Units of the claim line replaced so far that earlier allocations of the line did not use up."""
        self.ensure_one()
        earlier = self.claim_line_id.allocation_ids.filtered(lambda row: row._origin.id < self._origin.id)
        return self.claim_line_id.qty_replaced - sum(earlier.mapped("quantity"))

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
            **self._prepare_credit_note_price_vals(),
            "analytic_distribution": bill_line.analytic_distribution,
            "purchase_line_id": bill_line.purchase_line_id.id,
            "dock_claim_allocation_id": self.id,
        }

    def _prepare_credit_note_price_vals(self):
        self.ensure_one()
        bill_line = self.bill_line_id
        return {
            "price_unit": bill_line.price_unit,
            "discount": bill_line.discount,
            "tax_ids": [(6, 0, bill_line.tax_ids.ids)],
        }
