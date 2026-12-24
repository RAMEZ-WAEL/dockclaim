from collections import defaultdict

from odoo import api, models
from odoo.exceptions import UserError


class AccountPartialReconcile(models.Model):
    _inherit = "account.partial.reconcile"

    @api.model_create_multi
    def create(self, vals_list):
        partials = super().create(vals_list)
        partials._check_dock_claim_hold()
        return partials

    def _check_dock_claim_hold(self):
        """Refuse to settle units that are under dispute with anything but a vendor credit note.

        Paying the bill in full is how the money is lost: the goods are missing, the invoice is closed and nobody
        chases the supplier any more. The check sits here because every way to pay a bill ends here: the payment
        wizard, a payment matched by hand, a bank statement line or a journal entry.
        """
        settled = defaultdict(float)
        for partial in self:
            bill = partial.credit_move_id.move_id
            if bill.move_type == "in_invoice" and partial.debit_move_id.move_id.move_type != "in_refund":
                # An exchange difference has no amount in the currency of the bill and settles none of it.
                settled[bill] += partial.credit_amount_currency
        bills = self.env["account.move"].union(*settled)
        # A claim can be submitted or decided in the same transaction, which does not refresh the computed amount.
        bills.invalidate_recordset(["dock_claim_disputed_amount"])
        for bill in bills.filtered("company_id.dock_claim_payment_hold"):
            currency, disputed = bill.currency_id, bill.dock_claim_disputed_amount
            if (
                currency.is_zero(disputed)
                or currency.is_zero(settled[bill])
                or currency.compare_amounts(bill.amount_residual, disputed) >= 0
            ):
                continue
            payable = max(bill.amount_residual + settled[bill] - disputed, 0.0)
            raise UserError(
                self.env._(
                    "%(bill)s: %(disputed)s of this bill is under an open supplier claim. Pay at most %(payable)s on "
                    "it now, or settle the claim first.",
                    bill=bill.name,
                    disputed=currency.format(disputed),
                    payable=currency.format(payable),
                )
            )
