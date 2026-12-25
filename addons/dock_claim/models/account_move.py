from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import SQL

from .dock_claim import MONEY_GROUPS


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
    dock_claim_allocation_ids = fields.One2many(
        "dock.claim.allocation", "bill_id", string="Claimed Units", readonly=True, groups=MONEY_GROUPS
    )
    dock_claim_disputed_amount = fields.Monetary(
        string="Disputed", compute="_compute_dock_claim_disputed_amount", compute_sudo=True
    )

    # Last line of defence below the ORM: whatever code path is taken, one bill gets one active credit note per claim.
    _dock_claim_one_credit_note = models.UniqueIndex(
        "(dock_claim_id, reversed_entry_id) WHERE dock_claim_id IS NOT NULL AND state != 'cancel'",
        "This supplier claim already has a credit note for this bill.",
    )

    @api.depends("dock_claim_allocation_ids.amount_disputed")
    def _compute_dock_claim_disputed_amount(self):
        disputed = dict(
            self.env["dock.claim.allocation"]._read_group(
                [("bill_id", "in", self.ids), ("amount_disputed", ">", 0)], ["bill_id"], ["amount_disputed:sum"]
            )
        )
        for move in self:
            move.dock_claim_disputed_amount = disputed.get(move._origin, 0.0)

    def _dock_claim_lock(self):
        """Make a payment of these bills that runs at the same moment conflict with the new claim.

        A payment only reads the claims, so without this both would commit and the disputed amount would be paid. It
        does write the open balance to the bill. Touching the same rows makes PostgreSQL refuse whichever comes second,
        and Odoo repeats it on fresh data. See ``purchase.order.line._dock_claim_lock``.
        """
        if self:
            self.flush_recordset()
            self.env.cr.execute(
                SQL("SELECT id FROM account_move WHERE id IN %s ORDER BY id FOR UPDATE", tuple(self.ids))
            )
            self.env.cr.execute(SQL("UPDATE account_move SET id = id WHERE id IN %s", tuple(self.ids)))

    def _dock_claim_held_amount(self):
        """What must stay open on this bill for now, in its own currency."""
        self.ensure_one()
        if not self.company_id.dock_claim_payment_hold:
            return 0.0
        return min(self.sudo().dock_claim_disputed_amount, self.amount_residual)

    @api.constrains("matched_payment_ids")
    def _check_dock_claim_matched_payments(self):
        self.sudo().matched_payment_ids._dock_claim_check_without_entry()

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
        posted = super()._post(soft)
        posted.filtered(lambda move: move.move_type == "in_invoice")._dock_claim_revalue()
        return posted

    def _dock_claim_revalue(self):
        """Value open claims again when a bill is posted a second time, usually with a corrected price.

        Otherwise the hold would stay at the old amount and a part of the disputed units could be paid. What is
        already credited or replaced keeps its value. sudo: whoever posts bills needs no claim role.
        """
        allocations = (
            self.env["dock.claim.allocation"]
            .sudo()
            .search(
                [
                    ("bill_id", "in", self.ids),
                    ("claim_id.workflow_state", "in", ("submitted", "approved")),
                    ("is_resolved", "=", False),
                ]
            )
        )
        before = {allocation: allocation.amount_total for allocation in allocations}
        allocations.modified(["quantity"])
        changed = allocations.filtered(lambda row: row.currency_id.compare_amounts(row.amount_total, before[row]) != 0)
        for allocation in changed:
            draft_lines = allocation.refund_line_ids.filtered(lambda line: line.parent_state == "draft")
            draft_lines.write(allocation._prepare_credit_note_price_vals())
        # No amount in the message: dock clerks read it too.
        for claim, bill in changed.grouped(lambda row: (row.claim_id, row.bill_id)):
            claim.message_post(
                body=self.env._("The price on bill %s was corrected. The claim is valued at the new price.", bill.name)
            )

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
                claimed = allocation.quantity - allocation.qty_replaced
                if allocation.uom_id.compare(credited, claimed) > 0:
                    raise UserError(
                        self.env._(
                            "%(product)s: the claim covers %(claimed)s units, the credit note has %(credited)s.",
                            product=line.product_id.display_name,
                            claimed=allocation.claim_line_id._format_qty(claimed),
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
