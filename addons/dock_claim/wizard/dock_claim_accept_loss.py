from odoo import api, fields, models


class DockClaimAcceptLoss(models.TransientModel):
    """Asks why the selected shortages are given up. The rules live in ``dock.claim.loss``."""

    _name = "dock.claim.accept.loss"
    _description = "Accept Supplier Loss"

    # Exposures are a query without a table, so the selection is stored as order lines, which share their ids.
    purchase_line_ids = fields.Many2many("purchase.order.line", required=True, default=lambda self: self._selected())
    exposure_ids = fields.Many2many("dock.claim.exposure", string="Shortages", compute="_compute_exposure_ids")
    reason = fields.Text(required=True)

    def _selected(self):
        if self.env.context.get("active_model") == "dock.claim.exposure":
            return self.env.context.get("active_ids")
        return False

    @api.depends("purchase_line_ids")
    def _compute_exposure_ids(self):
        for wizard in self:
            wizard.exposure_ids = self.env["dock.claim.exposure"].search(
                [("purchase_line_id", "in", wizard.purchase_line_ids.ids)]
            )

    def action_confirm(self):
        self.ensure_one()
        self.env["dock.claim.loss"]._accept(self.exposure_ids, self.reason)
        return {"type": "ir.actions.act_window_close"}
