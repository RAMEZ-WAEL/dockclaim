from odoo import models
from odoo.exceptions import UserError


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    def _create_payments(self):
        self._check_dock_claim_hold()
        return super()._create_payments()

    def _check_dock_claim_hold(self):
        """Refuse to pay units that are under dispute.

        Paying the bill in full is how the money is lost: the goods are missing, the invoice is closed and nobody
        chases the supplier any more. The undisputed part can always be paid.
        """
        self.ensure_one()
        bills = self.line_ids.move_id.filtered(
            lambda move: move.move_type == "in_invoice" and move.company_id.dock_claim_payment_hold
        )
        disputed_bills = bills.filtered("dock_claim_disputed_amount")
        if not disputed_bills:
            return

        def in_wizard_currency(bill, amount):
            return bill.currency_id._convert(amount, self.currency_id, bill.company_id, self.payment_date)

        payable = sum(in_wizard_currency(bill, bill.amount_residual) for bill in self.line_ids.move_id)
        payable -= sum(in_wizard_currency(bill, bill.dock_claim_disputed_amount) for bill in disputed_bills)
        # With several separate payments the wizard ignores ``amount`` and pays every bill in full.
        is_single_payment = self.can_edit_wizard and (len(self.line_ids) == 1 or self.group_payment)
        if is_single_payment and self.currency_id.compare_amounts(self.amount, payable) <= 0:
            return
        raise UserError(
            self.env._(
                "%(bills)s: part of the amount is under an open supplier claim. Pay at most %(payable)s now, or settle "
                "the claim first.",
                bills=", ".join(disputed_bills.mapped("name")),
                payable=self.currency_id.format(max(payable, 0.0)),
            )
        )
