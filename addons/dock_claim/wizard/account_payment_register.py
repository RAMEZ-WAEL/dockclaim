from odoo import api, models
from odoo.exceptions import UserError


class AccountPaymentRegister(models.TransientModel):
    """Offers the undisputed amount instead of only refusing the full one.

    Comfort, not the safeguard: whatever amount is entered, the reconciliation checks it again.
    """

    _inherit = "account.payment.register"

    def _dock_claim_held(self, lines):
        """Amount per disputed bill, in the currency of the bill, that these journal items must leave open."""
        bills = lines.move_id.filtered(lambda move: move.move_type == "in_invoice")
        held = {bill: bill._dock_claim_held_amount() for bill in bills}
        return {bill: amount for bill, amount in held.items() if amount}

    @api.depends("line_ids")
    def _compute_actionable_errors(self):
        super()._compute_actionable_errors()
        for wizard in self:
            held = wizard._dock_claim_held(wizard.line_ids)
            if held:
                wizard.actionable_errors = {
                    **(wizard.actionable_errors or {}),
                    "dock_claim_hold": {
                        "message": self.env._(
                            "Under an open supplier claim and not payable yet: %s. The rest can be paid now.",
                            ", ".join(
                                f"{bill.name} {bill.currency_id.format(amount)}" for bill, amount in held.items()
                            ),
                        ),
                        "level": "warning",
                    },
                }

    def _compute_amount(self):
        super()._compute_amount()
        for wizard in self:
            if not wizard.can_edit_wizard or wizard.custom_user_amount or not wizard.currency_id:
                continue
            held = wizard._dock_claim_held(wizard.line_ids)
            if not held:
                continue
            on_hold = sum(
                bill.currency_id._convert(amount, wizard.currency_id, wizard.company_id, wizard.payment_date)
                for bill, amount in held.items()
            )
            # Without an early payment discount: it would close the whole bill, including the part on hold.
            full = wizard._get_total_amounts_to_pay(wizard.batches)["full_amount_for_difference"]
            wizard.amount = max(min(wizard.amount, wizard.currency_id.round(full - on_hold)), 0.0)

    def _create_payment_vals_from_batch(self, batch_result):
        vals = super()._create_payment_vals_from_batch(batch_result)
        held = sum(self._dock_claim_held(batch_result["lines"]).values())
        if held:
            # All bills of a batch share one currency, and the payment uses it. No early payment discount, see above.
            full = self._get_wizard_values_from_batch(batch_result)["source_amount_currency"]
            vals.update(amount=max(full - held, 0.0), write_off_line_vals=[])
        return vals

    def _init_payments(self, to_process, edit_mode=False):
        nothing_payable = [vals for vals in to_process if not vals["create_vals"]["amount"]]
        if nothing_payable and any(self._dock_claim_held(vals["to_reconcile"]) for vals in nothing_payable):
            to_process[:] = [vals for vals in to_process if vals["create_vals"]["amount"]]
            if not to_process:
                raise UserError(
                    self.env._("Everything still open on this bill is under an open supplier claim. Settle it first.")
                )
        return super()._init_payments(to_process, edit_mode)

    def _reconcile_payments(self, to_process, edit_mode=False):
        """One payment for several bills: settle the undisputed bills first, the disputed one gets the rest."""
        for vals in to_process:
            disputed = self.env["account.move"].union(*self._dock_claim_held(vals["to_reconcile"]))
            others = vals["to_reconcile"].filtered(lambda line, disputed=disputed: line.move_id not in disputed)
            if disputed and others:
                payment_lines = vals["payment"].move_id.line_ids.filtered(
                    lambda line, others=others: line.account_id in others.account_id
                    and line.parent_state == "posted"
                    and not line.reconciled
                )
                lines = payment_lines | others
                for account in payment_lines.account_id:
                    lines.filtered(lambda line, account=account: line.account_id == account).reconcile()
        return super()._reconcile_payments(to_process, edit_mode)
