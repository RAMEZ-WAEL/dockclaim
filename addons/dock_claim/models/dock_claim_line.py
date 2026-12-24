from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round

from .guards import check_fields, without_forged_defaults

LINE_FIELDS = frozenset({"claim_id", "sequence", "purchase_line_id", "kind", "quantity", "note"})
RETURN_KINDS = ("damaged", "wrong_item")


class DockClaimLine(models.Model):
    _name = "dock.claim.line"
    _description = "Supplier Claim Line"
    _order = "claim_id, sequence, id"
    _check_company_auto = True

    claim_id = fields.Many2one("dock.claim", required=True, index=True, ondelete="cascade")
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="claim_id.company_id", store=True, precompute=True)
    purchase_id = fields.Many2one(related="claim_id.purchase_id", string="Order")
    purchase_line_id = fields.Many2one(
        "purchase.order.line",
        string="Ordered Product",
        required=True,
        index=True,
        check_company=True,
        ondelete="restrict",
        domain="[('order_id', '=', purchase_id), ('display_type', '=', False)]",
    )
    product_id = fields.Many2one(related="purchase_line_id.product_id", store=True, precompute=True)
    uom_id = fields.Many2one(related="purchase_line_id.product_uom_id", string="Unit")
    kind = fields.Selection(
        [
            ("shortage", "Short delivery"),
            ("damaged", "Damaged"),
            ("wrong_item", "Wrong item"),
        ],
        string="Problem",
        required=True,
        default="shortage",
    )
    requires_return = fields.Boolean(compute="_compute_requires_return")
    quantity = fields.Float(digits="Product Unit", required=True, default=1.0)
    note = fields.Char(string="Observation")
    move_id = fields.Many2one(
        "stock.move",
        string="Receipt Move",
        compute="_compute_move_id",
        store=True,
        index="btree_not_null",
        help="Move that brought the goods in. The return is made against it.",
    )
    claimable_qty = fields.Float(
        string="Claimable", digits="Product Unit", compute="_compute_claimable_qty", compute_sudo=True
    )
    allocation_ids = fields.One2many("dock.claim.allocation", "claim_line_id", string="Bill Allocations")
    return_move_ids = fields.One2many("stock.move", "dock_claim_line_id", string="Return Moves")
    qty_to_return = fields.Float(
        digits="Product Unit",
        compute="_compute_qty_to_return",
        store=True,
        help="Claimed goods that no active return covers yet. Zero once the claim is closed.",
    )

    _quantity_positive = models.Constraint("CHECK(quantity > 0)", "The claimed quantity must be greater than zero.")
    _one_line_per_problem = models.Constraint(
        "UNIQUE(claim_id, purchase_line_id, kind)",
        "This product is already listed with the same problem. Change its quantity instead.",
    )

    @api.depends("kind")
    def _compute_requires_return(self):
        for line in self:
            line.requires_return = line.kind in RETURN_KINDS

    @api.depends("claim_id.picking_id", "purchase_line_id")
    def _compute_move_id(self):
        for line in self:
            line.move_id = line.claim_id.picking_id.move_ids.filtered(
                lambda move, line=line: move.purchase_line_id == line.purchase_line_id
                and move.state == "done"
                and move.product_id == line.product_id
            )[:1]

    @api.depends(
        "quantity",
        "kind",
        "claim_id.workflow_state",
        "return_move_ids.state",
        "return_move_ids.quantity",
        "return_move_ids.product_uom_qty",
    )
    def _compute_qty_to_return(self):
        for line in self:
            is_open = line.claim_id.workflow_state in ("submitted", "approved")
            if not is_open or line.kind not in RETURN_KINDS:
                line.qty_to_return = 0.0
                continue
            covered = sum(move._dock_claim_active_qty(line.uom_id) for move in line.return_move_ids)
            line.qty_to_return = max(line.uom_id.round(line.quantity - covered), 0.0)

    @api.depends("purchase_line_id", "kind", "claim_id.picking_id")
    def _compute_claimable_qty(self):
        balances = self.env["dock.claim.exposure"]._get_balances(self.purchase_line_id)
        returnable = self.move_id._dock_claim_returnable()
        for line in self:
            balance = balances.get(line.purchase_line_id.id)
            if not balance:
                line.claimable_qty = 0.0
            elif line.kind in RETURN_KINDS:
                line.claimable_qty = max(min(balance.credit_balance, returnable.get(line.move_id.id, 0.0)), 0.0)
            else:
                line.claimable_qty = max(balance.shortage_balance, 0.0)

    # ------------------------------------------------------------------
    # Constraints and guarded CRUD
    # ------------------------------------------------------------------

    @api.constrains("claim_id", "purchase_line_id", "kind", "quantity")
    def _check_origin(self):
        digits = self.env["decimal.precision"].precision_get("Product Unit")
        for line in self:
            if line.purchase_line_id.order_id != line.claim_id.purchase_id:
                raise ValidationError(
                    self.env._(
                        "%(product)s does not belong to purchase order %(order)s of this receipt.",
                        product=line.product_id.display_name,
                        order=line.claim_id.purchase_id.name,
                    )
                )
            if line.requires_return and not line.move_id:
                raise ValidationError(
                    self.env._(
                        "%s was not received on this receipt, so it cannot be returned.", line.product_id.display_name
                    )
                )
            if float_round(line.quantity, precision_digits=digits) != line.quantity:
                raise ValidationError(
                    self.env._("The claimed quantity of %s has too many decimals.", line.product_id.display_name)
                )

    @api.model_create_multi
    def create(self, vals_list):
        records = without_forged_defaults(self, LINE_FIELDS)
        for vals in vals_list:
            check_fields(self, vals, LINE_FIELDS)
        lines = super(DockClaimLine, records).create(vals_list)
        lines.claim_id._require_state("draft")
        return lines

    def write(self, vals):
        check_fields(self, vals, LINE_FIELDS)
        if "claim_id" in vals and any(line.claim_id.id != vals["claim_id"] for line in self):
            raise UserError(self.env._("A line cannot be moved to another claim."))
        self.claim_id._require_state("draft")
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        self.claim_id._require_state("draft")

    # ------------------------------------------------------------------
    # Reservation on vendor bills
    # ------------------------------------------------------------------

    def _reserve_on_bills(self):
        """Assign every claimed unit to a posted bill line, oldest bill first.

        sudo: warehouse staff submit claims but have no access to accounting. They learn how many units can be
        claimed, never on which bill or at which price.
        """
        lines = self.sudo()
        available = lines.purchase_line_id._dock_claim_creditable_bill_lines()
        vals_list = []
        for line in lines:
            missing = line.quantity
            for entry in available[line.purchase_line_id.id]:
                taken = min(missing, entry["quantity"])
                if line.uom_id.compare(taken, 0) <= 0:
                    continue
                entry["quantity"] -= taken
                missing -= taken
                vals_list.append({"claim_line_id": line.id, "bill_line_id": entry["bill_line"].id, "quantity": taken})
            if line.uom_id.compare(missing, 0) > 0:
                raise UserError(
                    self.env._(
                        "%(product)s: only %(available)s of the %(claimed)s claimed units are on a posted vendor bill "
                        "and not credited or claimed yet. Goods that were never billed need a plain return, "
                        "not a claim.",
                        product=line.product_id.display_name,
                        available=line._format_qty(line.quantity - missing),
                        claimed=line._format_qty(line.quantity),
                    )
                )
        self.env["dock.claim.allocation"].sudo().create(vals_list)

    # ------------------------------------------------------------------
    # Return
    # ------------------------------------------------------------------

    def _qty_to_return_in_move_uom(self):
        return self.uom_id._compute_quantity(self.qty_to_return, self.move_id.product_uom)

    def _last_move(self):
        return self.move_id._dock_claim_last_move(self._qty_to_return_in_move_uom())

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    def _message_over_billed(self, balance):
        return self.env._(
            "%(product)s: more units would be credited than were billed.\n"
            "Billed %(billed)s, credited %(credited)s, reserved by open claims %(reserved)s.",
            product=self.product_id.display_name,
            billed=self._format_qty(balance.qty_billed),
            credited=self._format_qty(balance.qty_credited),
            reserved=self._format_qty(balance.qty_reserved),
        )

    def _message_not_short(self, balance):
        return self.env._(
            "%(product)s: %(claimed)s units are claimed as missing, but only %(available)s are.\n"
            "Billed %(billed)s, received %(received)s, still expected %(incoming)s, credited or in other claims "
            "%(credited)s, accepted as lost %(lost)s.",
            product=self.product_id.display_name,
            claimed=self._format_qty(self.quantity),
            available=self._format_qty(max(self.quantity + balance.shortage_balance, 0.0)),
            billed=self._format_qty(balance.qty_billed),
            received=self._format_qty(balance.qty_received),
            incoming=self._format_qty(balance.qty_incoming),
            credited=self._format_qty(balance.qty_credited + balance.qty_reserved - self.quantity),
            lost=self._format_qty(balance.qty_lost),
        )

    def _message_not_returnable(self, balance):
        return self.env._(
            "%(product)s: %(claimed)s units are claimed for return, but only %(available)s of the received units are "
            "not returned or claimed yet.",
            product=self.product_id.display_name,
            claimed=self._format_qty(self.quantity),
            available=self._format_qty(max(self.quantity + balance, 0.0)),
        )

    def _format_qty(self, quantity):
        return f"{self.uom_id.round(quantity):g}"

    @api.model
    def _reserved_returns_by_move(self, moves):
        """Units of each receipt move that open claims will return but that have no return document yet."""
        reserved = defaultdict(float)
        groups = self.sudo()._read_group(
            [("move_id", "in", moves.ids), ("qty_to_return", ">", 0)], ["move_id"], ["qty_to_return:sum"]
        )
        for move, quantity in groups:
            reserved[move.id] = quantity
        return reserved
