from odoo import Command, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = "stock.picking"

    dock_claim_ids = fields.One2many("dock.claim", "picking_id", string="Supplier Claims")
    dock_claim_count = fields.Integer(compute="_compute_dock_claim_count")

    def _compute_dock_claim_count(self):
        # Computed for every reader of a transfer, including users without any claim role.
        Claim = self.env["dock.claim"]
        counts = {}
        if Claim.has_access("read"):
            counts = dict(Claim._read_group([("picking_id", "in", self.ids)], ["picking_id"], ["__count"]))
        for picking in self:
            picking.dock_claim_count = counts.get(picking, 0)

    def action_create_dock_claim(self):
        """Open a draft claim on this receipt, prefilled with everything that is billed but missing."""
        self.ensure_one()
        balances = self.env["dock.claim.exposure"]._get_balances(self.purchase_id.order_line)
        shortages = [row for row in balances.values() if row.uom_id.compare(row.shortage_balance, 0) > 0]
        claim = self.env["dock.claim"].create(
            {
                "picking_id": self.id,
                "line_ids": [
                    Command.create(
                        {
                            "purchase_line_id": row.purchase_line_id.id,
                            "kind": "shortage",
                            "quantity": row.uom_id.round(row.shortage_balance),
                        }
                    )
                    for row in shortages
                ],
            }
        )
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim")
        return {**action, "views": [(False, "form")], "res_id": claim.id}

    def action_open_dock_claims(self):
        self.ensure_one()
        if not self.dock_claim_ids:
            raise UserError(self.env._("There is no supplier claim on this receipt."))
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim")
        if len(self.dock_claim_ids) == 1:
            return {**action, "views": [(False, "form")], "res_id": self.dock_claim_ids.id}
        return {**action, "domain": [("picking_id", "=", self.id)], "context": {}}
