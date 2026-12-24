from odoo import Command, api, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = "stock.picking"

    dock_claim_ids = fields.One2many("dock.claim", "picking_id", string="Supplier Claims")
    dock_claim_count = fields.Integer(compute="_compute_dock_claim_count")

    @api.depends("dock_claim_ids", "move_ids.dock_claim_line_id", "move_ids.dock_claim_replaces_line_id")
    def _compute_dock_claim_count(self):
        # Computed for every reader of a transfer, including users without any claim role.
        can_read = self.env["dock.claim"].has_access("read")
        for picking in self:
            picking.dock_claim_count = len(picking._dock_claims()) if can_read else 0

    def _dock_claims(self):
        """Claims raised on this receipt, and the claims this transfer returns or replaces goods for."""
        moves = self.move_ids
        return self.dock_claim_ids | (moves.dock_claim_line_id | moves.dock_claim_replaces_line_id).claim_id

    def _action_done(self):
        result = super()._action_done()
        self.filtered(lambda picking: picking.picking_type_code == "incoming")._dock_claim_report_late_arrival()
        return result

    def _dock_claim_report_late_arrival(self):
        """Tell the approver when goods arrive that a claim already treats as missing for good.

        An open credit note is refused by then, but a posted one is not: the supplier may bill these units again. sudo:
        whoever unloads the truck needs no claim role.
        """
        order_lines = self.move_ids.filtered(lambda move: move.state == "done").purchase_line_id
        claim_lines = (
            self.env["dock.claim.line"]
            .sudo()
            .search(
                [
                    ("purchase_line_id", "in", order_lines.ids),
                    ("kind", "=", "shortage"),
                    ("claim_id.workflow_state", "in", ("submitted", "approved")),
                    ("claim_id.resolution", "=", "refund"),
                ]
            )
        )
        if not claim_lines:
            return
        balances = self.env["dock.claim.exposure"]._get_balances(claim_lines.purchase_line_id)
        activity = "dock_claim.mail_activity_type_late_arrival"
        for claim, lines in claim_lines.grouped("claim_id").items():
            arrived = lines.filtered(
                lambda line: line.purchase_line_id.id in balances
                and line.uom_id.compare(balances[line.purchase_line_id.id].shortage_balance, 0) < 0
            )
            if arrived and not claim.activity_search([activity]):
                claim.activity_schedule(
                    activity,
                    user_id=(claim.decided_by_id or claim._get_reviewer() or claim.requester_id).id,
                    note=self.env._(
                        "%(products)s arrived after all, with %(transfers)s. The claim still treats these goods as "
                        "missing.",
                        products=", ".join(arrived.product_id.mapped("display_name")),
                        transfers=", ".join(self.mapped("name")),
                    ),
                )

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
        claims = self._dock_claims()
        if not claims:
            raise UserError(self.env._("There is no supplier claim on this transfer."))
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim")
        if len(claims) == 1:
            return {**action, "views": [(False, "form")], "res_id": claims.id}
        return {**action, "domain": [("id", "in", claims.ids)], "context": {}}
