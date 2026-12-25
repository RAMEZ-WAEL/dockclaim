import base64

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.image import image_data_uri, image_process

from .dock_claim import MONEY_GROUPS

PHOTO_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp")
PHOTO_SIZE = (900, 900)


class DockClaim(models.Model):
    """Figures of the printed statements. Each one is a stored field of the records or a sum of them."""

    _inherit = "dock.claim"

    def _evidence_images(self):
        """Photos of the claim as small inline pictures. A file that is not a readable photo is left out."""
        self.ensure_one()
        images = []
        for attachment in self.evidence_ids:
            if attachment.mimetype not in PHOTO_TYPES:
                continue
            try:
                photo = image_process(attachment.raw, size=PHOTO_SIZE, quality=80)
            except UserError:
                continue
            images.append({"name": attachment.name, "src": image_data_uri(base64.b64encode(photo))})
        return images

    def _settlement_rows(self):
        """Claimed units and what became of them, per claim line, in the unit of the order."""
        self.ensure_one()
        rows = []
        for line in self.line_ids:
            uom = line.uom_id
            posted = line.allocation_ids.refund_line_ids.filtered(lambda row: row.parent_state == "posted")
            returned = line.return_move_ids.filtered(lambda move: move.state == "done")
            credited = uom.round(sum(row._dock_claim_qty_in(uom) for row in posted))
            rows.append(
                {
                    "line": line,
                    "returned": uom.round(sum(move._dock_claim_active_qty(uom) for move in returned)),
                    "credited": credited,
                    "replaced": line.qty_replaced,
                    "open": max(uom.round(line.quantity - credited - line.qty_replaced), 0.0),
                    "claimed_value": sum(line.allocation_ids.mapped("amount_company")),
                    "recovered_value": sum(line.allocation_ids.mapped("amount_recovered")),
                }
            )
        return rows

    @api.model
    def action_print_exposure(self):
        """Exposure and aging of the selected companies, one page set per company in its own currency."""
        return self.env.ref("dock_claim.action_report_exposure").report_action(self.env.companies)

    @api.model
    def _exposure_statement(self, company):
        """The figures of the overview for one company, and the open claims behind them, by supplier and age."""
        claims = self.with_company(company).with_context(allowed_company_ids=company.ids)
        exposure = claims._overview_exposure(claims._overview_exposure_card(with_amount=True))
        aging = claims._overview_aging(with_amount=True)
        rows = {}
        for index, bucket in enumerate(aging):
            for supplier, count, amount in claims._read_group(
                bucket["domain"], ["partner_id"], ["__count", "amount_disputed:sum"]
            ):
                row = rows.setdefault(supplier, {"supplier": supplier, "count": 0, "amounts": [0.0] * len(aging)})
                row["count"] += count
                row["amounts"][index] += amount
        for row in rows.values():
            row["total"] = sum(row["amounts"])
        open_claims = claims.search([("state", "in", ("submitted", "approved"))], order="submitted_on, id")
        return {
            "company": company,
            "currency": company.currency_id,
            "exposure": exposure,
            "aging": aging,
            "suppliers": sorted(rows.values(), key=lambda row: -row["total"]),
            "claims": open_claims,
            "today": fields.Date.context_today(claims),
        }


class ReportExposure(models.AbstractModel):
    _name = "report.dock_claim.report_exposure"
    _description = "Supplier Claim Exposure Statement"

    @api.model
    def _get_report_values(self, docids, data=None):
        # Every employee may read companies, so the report has to check the role and the companies itself.
        if not self.env.user.has_groups(MONEY_GROUPS):
            raise AccessError(self.env._("You do not have the role required to see the amounts of supplier claims."))
        companies = self.env["res.company"].browse(docids)
        if companies - self.env.user.company_ids:
            raise AccessError(self.env._("You do not work for all of the selected companies."))
        return {
            "doc_ids": docids,
            "doc_model": "res.company",
            "docs": companies,
            "statements": [self.env["dock.claim"]._exposure_statement(company) for company in companies],
        }
