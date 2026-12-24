from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .dock_claim import GROUP_APPROVER, MONEY_GROUPS


class DockClaimLoss(models.Model):
    """Decision to stop chasing missing units, for example because the supplier refused them.

    Without it a refused shortage would stay on the list of unclaimed shortages for ever and hide the new ones. An
    entry is never edited: it is created with a reason and can be revoked, both of which are logged on the order.
    """

    _name = "dock.claim.loss"
    _description = "Accepted Supplier Loss"
    _order = "id desc"
    _rec_name = "product_id"

    purchase_line_id = fields.Many2one(
        "purchase.order.line", required=True, readonly=True, index=True, ondelete="restrict"
    )
    order_id = fields.Many2one(related="purchase_line_id.order_id", string="Purchase Order", store=True, index=True)
    company_id = fields.Many2one(related="purchase_line_id.company_id", store=True, index=True, precompute=True)
    partner_id = fields.Many2one(related="purchase_line_id.partner_id", string="Supplier", store=True)
    product_id = fields.Many2one(related="purchase_line_id.product_id", store=True)
    uom_id = fields.Many2one(related="purchase_line_id.product_uom_id", string="Unit")
    quantity = fields.Float(digits="Product Unit", required=True, readonly=True)
    reason = fields.Text(required=True, readonly=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company Currency")
    amount = fields.Monetary(
        string="Lost Value",
        currency_field="company_currency_id",
        readonly=True,
        groups=MONEY_GROUPS,
        help="Untaxed billed value of the units, in company currency, when the loss was accepted.",
    )

    _quantity_positive = models.Constraint("CHECK(quantity > 0)", "The accepted quantity must be greater than zero.")

    @api.model
    def _accept(self, exposures, reason):
        """Accept everything still missing on ``exposures`` as lost."""
        if not self.env.user.has_group(GROUP_APPROVER):
            raise AccessError(self.env._("Only a claims approver can accept a loss."))
        exposures.check_access("read")
        reason = (reason or "").strip()
        if not reason:
            raise UserError(self.env._("Give a reason: the auditor needs to understand why the money was given up."))
        order_lines = exposures.purchase_line_id
        order_lines._dock_claim_lock()
        exposures.invalidate_model()
        missing = exposures.filtered(lambda row: row.uom_id.compare(row.shortage_balance, 0) > 0)
        if not missing:
            raise UserError(self.env._("None of the selected lines has missing goods left."))
        # sudo: no role may write this ledger directly. The role was checked above.
        losses = self.sudo().create(
            [
                {
                    "purchase_line_id": row.purchase_line_id.id,
                    "quantity": row.uom_id.round(row.shortage_balance),
                    "amount": row.exposure_amount,
                    "reason": reason,
                }
                for row in missing
            ]
        )
        for loss in losses:
            loss._log(self.env._("Loss accepted: %(quantity)s x %(product)s. %(reason)s", **loss._log_values()))
        return losses.with_env(self.env)

    def action_revoke(self):
        """Put the units back on the list of unclaimed shortages."""
        if not self.env.user.has_group(GROUP_APPROVER):
            raise AccessError(self.env._("Only a claims approver can revoke an accepted loss."))
        self.check_access("read")
        self.purchase_line_id._dock_claim_lock()
        for loss in self:
            loss._log(self.env._("Accepted loss revoked: %(quantity)s x %(product)s.", **loss._log_values()))
        self.sudo().unlink()
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def _log(self, body):
        self.order_id.message_post(body=body)

    def _log_values(self):
        return {
            "quantity": f"{self.quantity:g}",
            "product": self.product_id.display_name,
            "reason": self.reason,
        }
