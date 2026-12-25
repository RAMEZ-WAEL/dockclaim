from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResPartner(models.Model):
    _inherit = "res.partner"

    dock_claim_window_days = fields.Integer(
        string="Claim Window (days)",
        company_dependent=True,
        help="Contractual number of days to raise a claim after receipt. Leave at 0 to use the company default.",
    )

    @api.constrains("dock_claim_window_days")
    def _check_dock_claim_window_days(self):
        # A company-dependent field is stored as JSON, so no SQL constraint as on the company.
        if any(partner.dock_claim_window_days < 0 for partner in self):
            raise ValidationError(self.env._("The claim window cannot be negative."))
