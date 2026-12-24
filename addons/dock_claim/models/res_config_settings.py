from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    dock_claim_window_days = fields.Integer(related="company_id.dock_claim_window_days", readonly=False)
    dock_claim_reminder_days = fields.Integer(related="company_id.dock_claim_reminder_days", readonly=False)
    dock_claim_payment_hold = fields.Boolean(related="company_id.dock_claim_payment_hold", readonly=False)
    dock_claim_approver_id = fields.Many2one(related="company_id.dock_claim_approver_id", readonly=False)
