from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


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

    @api.model
    def _dock_claim_supplier_balances(self, companies, suppliers=None):
        """What is open with every supplier that has a disputed bill, in company currency, taxes included.

        :return: ``{supplier: {"disputed", "undisputed", "unmatched", "lines"}}``. ``unmatched`` is money already sent
            that settles no bill, ``lines`` are its journal items. A credit note is not money sent: it lowers what is
            open. Amounts of several companies are added in the currency of the first one.
        """
        domain = [("amount_disputed", ">", 0), ("company_id", "in", companies.ids)]
        if suppliers:
            domain.append(("bill_id.commercial_partner_id", "in", suppliers.ids))
        disputed = defaultdict(float)
        target, today = companies[:1], fields.Date.context_today(self)

        def convert(amount, company):
            return company.currency_id._convert(amount, target.currency_id, target, today)

        for row in self.env["dock.claim.allocation"].search(domain):
            bill = row.bill_id
            disputed[bill.commercial_partner_id] += convert(
                row.amount_disputed / (bill.invoice_currency_rate or 1.0), row.company_id
            )
        if not disputed:
            return {}
        supplier_ids = [supplier.id for supplier in disputed]
        lines = self.search(
            [
                ("partner_id", "child_of", supplier_ids),
                ("company_id", "in", companies.ids),
                ("account_type", "=", "liability_payable"),
                ("parent_state", "=", "posted"),
                ("reconciled", "=", False),
            ]
        )
        result = {}
        for supplier, amount in disputed.items():
            own = lines.filtered(lambda line, supplier=supplier: line.partner_id.commercial_partner_id == supplier)
            sent = own.filtered(lambda line: line.amount_residual > 0 and line.move_id.move_type != "in_refund")
            owed = -sum(convert(line.amount_residual, line.company_id) for line in own - sent)
            result[supplier] = {
                "disputed": target.currency_id.round(amount),
                "undisputed": target.currency_id.round(max(owed - amount, 0.0)),
                "unmatched": target.currency_id.round(
                    sum(convert(line.amount_residual, line.company_id) for line in sent)
                ),
                "lines": sent,
            }
        return result

    @api.model
    def _dock_claim_payments_to_check(self, companies):
        """Supplier payments without a bill that exceed what is undisputed: they may have paid for missing goods."""
        lines = self.browse()
        for company in companies:
            for balance in self._dock_claim_supplier_balances(company).values():
                if company.currency_id.compare_amounts(balance["unmatched"], balance["undisputed"]) > 0:
                    lines |= balance["lines"]
        return lines

    @api.model
    def action_dock_claim_payments_to_check(self):
        """Menu entry. Searched when it is opened, because it depends on the balance of the supplier."""
        self.check_access("read")
        action = self.env["ir.actions.act_window"]._for_xml_id("dock_claim.action_dock_claim_payments_to_check")
        lines = self._dock_claim_payments_to_check(self.env.companies)
        return {**action, "domain": [("id", "in", lines.ids)]}
