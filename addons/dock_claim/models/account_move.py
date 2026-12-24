from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class AccountMove(models.Model):
    _inherit = "account.move"

    dock_claim_id = fields.Many2one(
        "dock.claim",
        string="Supplier Claim",
        readonly=True,
        copy=False,
        index="btree_not_null",
        check_company=True,
        ondelete="restrict",
    )
    dock_claim_disputed_amount = fields.Monetary(
        string="Disputed", compute="_compute_dock_claim_disputed_amount", compute_sudo=True
    )

    # Last line of defence below the ORM: whatever code path is taken, one bill gets one active credit note per claim.
    _dock_claim_one_credit_note = models.UniqueIndex(
        "(dock_claim_id, reversed_entry_id) WHERE dock_claim_id IS NOT NULL AND state != 'cancel'",
        "This supplier claim already has a credit note for this bill.",
    )

    @api.depends("line_ids", "state")
    def _compute_dock_claim_disputed_amount(self):
        disputed = dict(
            self.env["dock.claim.allocation"]._read_group(
                [
                    ("bill_id", "in", self.ids),
                    ("claim_id.workflow_state", "in", ("submitted", "approved")),
                    ("is_credited", "=", False),
                ],
                ["bill_id"],
                ["amount_total:sum"],
            )
        )
        for move in self:
            move.dock_claim_disputed_amount = disputed.get(move, 0.0)

    def write(self, vals):
        if "dock_claim_id" in vals and any(
            move.dock_claim_id and move.dock_claim_id.id != vals["dock_claim_id"] for move in self
        ):
            raise UserError(self.env._("A credit note cannot be detached from its supplier claim."))
        return super().write(vals)

    @api.constrains("dock_claim_id", "reversed_entry_id", "move_type")
    def _check_dock_claim_id(self):
        for move in self.sudo().filtered("dock_claim_id"):
            claim = move.dock_claim_id
            if (
                move.move_type != "in_refund"
                or claim.workflow_state not in ("approved", "cancelled")
                or move.reversed_entry_id not in claim.line_ids.allocation_ids.bill_id
            ):
                raise ValidationError(self.env._("This document does not match supplier claim %s.", claim.name))

    def _post(self, soft=True):
        self.sudo().filtered("dock_claim_id")._check_dock_claim_quantities()
        return super()._post(soft)

    def _check_dock_claim_quantities(self):
        """The accountant may post less than claimed, if the supplier accepted only a part, but never more.

        The balances are checked again as well. Between approval and posting the supplier may have corrected the bill
        or delivered the missing goods, and crediting them then would be wrong.
        """
        for move in self:
            if move.dock_claim_id.workflow_state != "approved":
                raise UserError(
                    self.env._(
                        "Supplier claim %s is not approved, so its credit note cannot be posted.",
                        move.dock_claim_id.name,
                    )
                )
            for line in move.invoice_line_ids.filtered(lambda line: line.display_type == "product"):
                allocation = line.dock_claim_allocation_id
                if not allocation:
                    raise UserError(
                        self.env._(
                            "%s is not part of the supplier claim. Use a separate credit note for it.", line.name
                        )
                    )
                credited = line._dock_claim_qty_in(allocation.uom_id)
                if allocation.uom_id.compare(credited, allocation.quantity) > 0:
                    raise UserError(
                        self.env._(
                            "%(product)s: the claim covers %(claimed)s units, the credit note has %(credited)s.",
                            product=line.product_id.display_name,
                            claimed=allocation.claim_line_id._format_qty(allocation.quantity),
                            credited=allocation.claim_line_id._format_qty(credited),
                        )
                    )
            move.dock_claim_id.line_ids.purchase_line_id._dock_claim_lock()
            move.dock_claim_id._check_quantities()

    def action_open_dock_claims(self):
        self.ensure_one()
        claims = self.dock_claim_id or self.env["dock.claim.allocation"].search([("bill_id", "=", self.id)]).claim_id
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim")
        if len(claims) == 1:
            return {**action, "views": [(False, "form")], "res_id": claims.id}
        return {**action, "domain": [("id", "in", claims.ids)], "context": {}}


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    dock_claim_allocation_id = fields.Many2one(
        "dock.claim.allocation", readonly=True, copy=False, index="btree_not_null", ondelete="set null"
    )

    def write(self, vals):
        if "dock_claim_allocation_id" in vals and any(
            line.dock_claim_allocation_id and line.dock_claim_allocation_id.id != vals["dock_claim_allocation_id"]
            for line in self
        ):
            raise UserError(self.env._("A credit note line cannot be detached from its supplier claim."))
        return super().write(vals)

    @api.constrains("dock_claim_allocation_id", "move_id")
    def _check_dock_claim_allocation(self):
        for line in self.sudo().filtered("dock_claim_allocation_id"):
            allocation = line.dock_claim_allocation_id
            if (
                line.move_id.dock_claim_id != allocation.claim_id
                or line.move_id.reversed_entry_id != allocation.bill_id
                or line.product_id != allocation.bill_line_id.product_id
            ):
                raise ValidationError(self.env._("This credit note line does not match its supplier claim."))

    def _dock_claim_qty_in(self, uom):
        self.ensure_one()
        return (self.product_uom_id or uom)._compute_quantity(self.quantity, uom, round=False)
