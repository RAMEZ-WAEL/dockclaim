from odoo import api, fields, models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    dock_claim_warning = fields.Text(
        compute="_compute_dock_claim_warning",
        compute_sudo=True,
        help="Set when this payment settles no bill and exceeds what is undisputed with the supplier.",
    )

    @api.depends("partner_id", "amount", "currency_id", "payment_type", "partner_type", "state", "company_id")
    def _compute_dock_claim_warning(self):
        """Money sent without naming a bill settles nothing yet, so there is nothing to refuse. Say what is known."""
        for payment in self:
            payment.dock_claim_warning = False
            if (
                payment.state not in ("draft", "in_process", "paid")
                or payment.payment_type != "outbound"
                or payment.partner_type != "supplier"
                or payment.invoice_ids
                or not payment.partner_id
            ):
                continue
            company = payment.company_id
            supplier = payment.partner_id.commercial_partner_id
            balance = self.env["account.move.line"]._dock_claim_supplier_balances(company, supplier).get(supplier)
            if not balance:
                continue
            if payment.state != "draft":
                is_excess = company.currency_id.compare_amounts(balance["unmatched"], balance["undisputed"]) > 0
                if is_excess and payment.move_id.line_ids & balance["lines"]:
                    payment.dock_claim_warning = self.env._(
                        "This payment settles no bill. %(unmatched)s was sent to %(supplier)s that way, but only "
                        "%(undisputed)s is open without a dispute. Match it with undisputed bills, or ask the "
                        "supplier to confirm what it is for.",
                        unmatched=company.currency_id.format(balance["unmatched"]),
                        supplier=supplier.display_name,
                        undisputed=company.currency_id.format(balance["undisputed"]),
                    )
                continue
            amount = payment.currency_id._convert(
                payment.amount, company.currency_id, company, payment.date or fields.Date.context_today(payment)
            )
            if company.currency_id.compare_amounts(balance["unmatched"] + amount, balance["undisputed"]) > 0:
                payment.dock_claim_warning = self.env._(
                    "%(disputed)s of the bills of %(supplier)s is under an open supplier claim, and %(undisputed)s is "
                    "open without a dispute. A payment that names no bill cannot be held back. Use Pay on the bill "
                    "instead, or make sure this is not for disputed goods.",
                    disputed=company.currency_id.format(balance["disputed"]),
                    supplier=supplier.display_name,
                    undisputed=company.currency_id.format(balance["undisputed"]),
                )

    @api.constrains("state", "amount", "invoice_ids")
    def _check_dock_claim_hold(self):
        self._dock_claim_check_without_entry()

    def _dock_claim_check_without_entry(self):
        """Hold for payments without a journal entry.

        With the Accounting app of Odoo Enterprise, a payment method may have no outstanding account. The bill then
        shows "In Payment" and the money leaves long before anything is reconciled, so the check on reconciliations
        would come too late.
        """
        for payment in self.sudo():
            bills = payment.invoice_ids.filtered(lambda move: move.move_type == "in_invoice")
            if payment.move_id or payment.state != "in_process" or payment.payment_type != "outbound" or not bills:
                continue
            held = {bill: bill._dock_claim_held_amount() for bill in bills}
            if not any(held.values()):
                continue
            company, today = payment.company_id, payment.date

            def in_company(amount, currency, company=company, today=today):
                return currency._convert(amount, company.currency_id, company, today, round=False)

            running = bills.matched_payment_ids.filtered(lambda p: not p.move_id and p.state == "in_process")
            paid = sum(in_company(other.amount, other.currency_id) for other in running)
            payable = sum(in_company(bill.amount_residual - held[bill], bill.currency_id) for bill in bills)
            if company.currency_id.compare_amounts(paid, payable) > 0:
                raise UserError(
                    self.env._(
                        "%(bills)s: %(disputed)s is under an open supplier claim. Pay at most %(payable)s now, or "
                        "settle the claim first.",
                        bills=", ".join(bill.name for bill in bills if held[bill]),
                        disputed=company.currency_id.format(
                            sum(in_company(amount, bill.currency_id) for bill, amount in held.items())
                        ),
                        payable=company.currency_id.format(payable),
                    )
                )
