from odoo import fields, models


class DockClaimDecision(models.TransientModel):
    """Asks for the reason of a decision. The rules live in the claim methods, not here."""

    _name = "dock.claim.decision"
    _description = "Supplier Claim Decision"

    claim_id = fields.Many2one("dock.claim", required=True, readonly=True, ondelete="cascade")
    decision = fields.Selection(
        [
            ("approve", "Approve as exception"),
            ("request_changes", "Request changes"),
            ("reject", "Reject"),
            ("cancel", "Cancel claim"),
            ("change_resolution", "Change settlement"),
        ],
        required=True,
        readonly=True,
    )
    resolution = fields.Selection(related="claim_id.resolution")
    reason = fields.Text(required=True)

    def action_confirm(self):
        self.ensure_one()
        handlers = {
            "approve": self.claim_id.action_approve,
            "request_changes": self.claim_id.action_request_changes,
            "reject": self.claim_id.action_reject,
            "cancel": self.claim_id.action_cancel,
            "change_resolution": self.claim_id.action_change_resolution,
        }
        handlers[self.decision](self.reason)
        return {"type": "ir.actions.act_window_close"}
