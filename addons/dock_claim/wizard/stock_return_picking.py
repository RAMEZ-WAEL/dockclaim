from odoo import fields, models


class StockReturnPickingLine(models.TransientModel):
    _inherit = "stock.return.picking.line"

    dock_claim_line_id = fields.Many2one("dock.claim.line")

    def _prepare_move_default_values(self, new_picking):
        # Always set explicitly: the new move is a copy, and a return of the return must not inherit the claim link.
        vals = super()._prepare_move_default_values(new_picking)
        vals["dock_claim_line_id"] = self.dock_claim_line_id.id
        return vals
