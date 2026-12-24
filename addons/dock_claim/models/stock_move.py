from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class StockMove(models.Model):
    _inherit = "stock.move"

    # Copied on purpose: a partially validated return moves the rest to a backorder, which must stay on the claim.
    dock_claim_line_id = fields.Many2one(
        "dock.claim.line", string="Supplier Claim Line", readonly=True, index="btree_not_null", ondelete="restrict"
    )

    dock_claim_replaces_line_id = fields.Many2one(
        "dock.claim.line",
        string="Replaces Supplier Claim Line",
        readonly=True,
        index="btree_not_null",
        ondelete="restrict",
    )

    def write(self, vals):
        for field in ("dock_claim_line_id", "dock_claim_replaces_line_id"):
            if field in vals and any(move[field] and move[field].id != vals[field] for move in self):
                raise UserError(self.env._("A transfer cannot be detached from its supplier claim."))
        return super().write(vals)

    @api.model
    def _prepare_merge_moves_distinct_fields(self):
        """Odoo joins moves of the same product. Missing and damaged units of one claim have to stay apart."""
        return [*super()._prepare_merge_moves_distinct_fields(), "dock_claim_line_id", "dock_claim_replaces_line_id"]

    @api.constrains("dock_claim_line_id", "product_uom_qty", "origin_returned_move_id")
    def _check_dock_claim_line(self):
        """The link decides whether a claim is settled, so it has to be true, whoever writes it."""
        for line in self.sudo().dock_claim_line_id:
            moves = line.return_move_ids
            if line.claim_id.workflow_state not in ("approved", "cancelled") or any(
                move.origin_returned_move_id != line.move_id or move.product_id != line.product_id for move in moves
            ):
                raise ValidationError(self.env._("This return does not match supplier claim %s.", line.claim_id.name))
            moves._dock_claim_check_total(line)

    @api.constrains("dock_claim_replaces_line_id", "product_uom_qty", "purchase_line_id", "location_id")
    def _check_dock_claim_replacement(self):
        for line in self.sudo().dock_claim_replaces_line_id:
            moves = line.replacement_move_ids
            if line.claim_id.workflow_state not in ("approved", "cancelled") or any(
                move.purchase_line_id != line.purchase_line_id
                or move.product_id != line.product_id
                or move.location_id.usage != "supplier"
                for move in moves
            ):
                raise ValidationError(
                    self.env._("This replacement does not match supplier claim %s.", line.claim_id.name)
                )
            moves._dock_claim_check_total(line)

    def _dock_claim_check_total(self, line):
        """These moves, all linked to ``line``, carry no more units than were claimed."""
        if line.uom_id.compare(sum(move._dock_claim_active_qty(line.uom_id) for move in self), line.quantity) > 0:
            raise ValidationError(
                self.env._(
                    "Claim %(claim)s covers %(quantity)s units of %(product)s. Use a separate transfer for additional "
                    "units.",
                    claim=line.claim_id.name,
                    quantity=line._format_qty(line.quantity),
                    product=line.product_id.display_name,
                )
            )

    def _dock_claim_active_qty(self, uom):
        """Units this move carries, in ``uom``: the done quantity once done, the demand before that."""
        self.ensure_one()
        if self.state == "cancel":
            return 0.0
        quantity = self.quantity if self.state == "done" else self.product_uom_qty
        return self.product_uom._compute_quantity(quantity, uom, round=False)

    def _dock_claim_lot_qty(self, lots):
        """Units of ``lots`` this receipt move brought in that no active return took out, in the product unit."""
        self.ensure_one()

        def carried(moves):
            return sum(moves.move_line_ids.filtered(lambda line: line.lot_id in lots).mapped("quantity_product_uom"))

        return carried(self) - carried(self.returned_move_ids.filtered(lambda move: move.state != "cancel"))

    def _dock_claim_reserve_lots(self, lots):
        """Reserve exactly ``lots``. Odoo picks any unit of the receipt, but only these are damaged."""
        self.ensure_one()
        if not lots or self.state in ("done", "cancel"):
            return
        self._do_unreserve()
        missing = self.product_uom._compute_quantity(self.product_uom_qty, self.product_id.uom_id)
        for lot in lots:
            if self.product_id.uom_id.compare(missing, 0) > 0:
                missing -= self._update_reserved_quantity(missing, self.location_id, lot_id=lot, strict=False)
        self._recompute_state()

    def _dock_claim_last_move(self, quantity, lots=None):
        """The move that brought ``quantity`` units of this receipt to where they are now, in the unit of the move.

        With two or three receipt steps, goods leave the receiving location after the receipt. Returning them from
        there anyway would leave negative stock at the dock and units on the shelf that are gone.
        """
        self.ensure_one()
        gone = self.move_dest_ids.filtered(
            lambda move: move.location_id == self.location_dest_id
            and (move.state == "done" or (move.origin_returned_move_id == self and move.state != "cancel"))
        )
        onward = gone.filtered(lambda move: move.location_dest_id.usage == "internal")
        if lots:
            # Tracked goods are followed by their number, not by counting what is left.
            onward = onward.filtered(lambda move: move.move_line_ids.lot_id & lots)
            return onward[:1]._dock_claim_last_move(quantity, lots) if onward else self
        remaining = self.quantity - sum(move._dock_claim_active_qty(self.product_uom) for move in gone)
        if not onward or self.product_uom.compare(remaining, quantity) >= 0:
            return self
        return max(onward, key=lambda move: move.quantity)._dock_claim_last_move(quantity)

    def _dock_claim_returnable(self):
        """Received units not yet returned nor reserved by an open claim, by move id, in the unit of the order.

        Negative when more is reserved than was received. sudo: see ``dock.claim.exposure._get_balances``.
        """
        reserved = self.env["dock.claim.line"]._reserved_returns_by_move(self)
        result = {}
        for move in self.sudo():
            uom = move.purchase_line_id.product_uom_id or move.product_uom
            returned = sum(returned._dock_claim_active_qty(uom) for returned in move.returned_move_ids)
            result[move.id] = move._dock_claim_active_qty(uom) - returned - reserved[move.id]
        return result
