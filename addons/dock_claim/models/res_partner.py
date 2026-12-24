from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    dock_claim_window_days = fields.Integer(
        string="Claim Window (days)",
        company_dependent=True,
        help="Contractual number of days to raise a claim after receipt. Leave at 0 to use the company default.",
    )
