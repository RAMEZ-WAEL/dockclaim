from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    dock_claim_window_days = fields.Integer(
        string="Supplier Claim Window (days)",
        default=14,
        help="Days after receipt during which suppliers accept claims, unless the supplier has its own window.",
    )
    dock_claim_reminder_days = fields.Integer(
        string="Claim Reminder Lead Time (days)",
        default=3,
        help="How many days before the claim deadline the responsible user is reminded.",
    )
    dock_claim_payment_hold = fields.Boolean(
        string="Hold Payment of Disputed Amounts",
        default=True,
        help="Refuse to pay the disputed part of a vendor bill while a claim on it is open.",
    )
    dock_claim_approver_id = fields.Many2one(
        "res.users",
        string="Default Claim Approver",
        help="Receives the review activity when the buyer of the purchase order cannot approve claims.",
    )

    _dock_claim_window_positive = models.Constraint(
        "CHECK(dock_claim_window_days >= 0 AND dock_claim_reminder_days >= 0)",
        "Claim window and reminder lead time cannot be negative.",
    )
