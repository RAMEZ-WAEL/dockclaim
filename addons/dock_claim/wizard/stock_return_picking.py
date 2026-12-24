from odoo import Command, fields, models


class StockReturnPicking(models.TransientModel):
    _inherit = "stock.return.picking"

    dock_claim_location_id = fields.Many2one(
        "stock.location", help="Where the claimed goods are now, when they already left the receiving location."
    )

    def _prepare_picking_default_values(self):
        vals = super()._prepare_picking_default_values()
        if self.dock_claim_location_id:
            vals["location_id"] = self.dock_claim_location_id.id
        return vals


class StockReturnPickingLine(models.TransientModel):
    _inherit = "stock.return.picking.line"

    dock_claim_line_id = fields.Many2one("dock.claim.line")

    def _prepare_move_default_values(self, new_picking):
        # Always set explicitly: the new move is a copy, and a return of the return must not inherit the claim link.
        vals = super()._prepare_move_default_values(new_picking)
        vals["dock_claim_line_id"] = self.dock_claim_line_id.id
        return vals

    def _process_line(self, new_picking):
        created = super()._process_line(new_picking)
        if created and self.wizard_id.dock_claim_location_id:
            # Odoo chains a return to its receipt and then reserves only what is still at the receiving location.
            new_picking.move_ids.filtered(lambda move: move.dock_claim_line_id == self.dock_claim_line_id).write(
                {"move_orig_ids": [Command.clear()]}
            )
        return created
