from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL

from .guards import check_fields, without_forged_defaults

GROUP_CLERK = "dock_claim.group_dock_clerk"
GROUP_APPROVER = "dock_claim.group_claim_approver"
GROUP_ACCOUNTANT = "dock_claim.group_settlement_accountant"
MONEY_GROUPS = f"{GROUP_APPROVER},{GROUP_ACCOUNTANT}"

DRAFT_FIELDS = frozenset({"picking_id", "line_ids", "description", "resolution"})
OPEN_FIELDS = frozenset({"supplier_reference", "evidence_ids"})
CREATE_FIELDS = DRAFT_FIELDS | OPEN_FIELDS

REVIEW_ACTIVITY = "dock_claim.mail_activity_type_review"
DEADLINE_ACTIVITY = "dock_claim.mail_activity_type_deadline"


class DockClaim(models.Model):
    """A claim against a supplier for goods billed but received short, damaged or wrong.

    ``workflow_state`` stores the human decision. ``state`` is derived from that decision and from the native return
    and credit note, or from the return and the replacement receipt, so a claim is "settled" only for as long as the
    documents really say so.
    """

    _name = "dock.claim"
    _description = "Supplier Claim"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(string="Reference", required=True, readonly=True, copy=False, default="New", index="trigram")
    picking_id = fields.Many2one(
        "stock.picking",
        string="Receipt",
        required=True,
        index=True,
        check_company=True,
        ondelete="restrict",
        domain="[('picking_type_code', '=', 'incoming'), ('state', '=', 'done'), ('purchase_id', '!=', False)]",
    )
    purchase_id = fields.Many2one(
        "purchase.order",
        string="Purchase Order",
        compute="_compute_from_receipt",
        store=True,
        index=True,
        precompute=True,
    )
    company_id = fields.Many2one(
        "res.company", compute="_compute_from_receipt", store=True, index=True, precompute=True
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Supplier",
        compute="_compute_from_receipt",
        store=True,
        index=True,
        precompute=True,
    )
    currency_id = fields.Many2one("res.currency", compute="_compute_from_receipt", store=True, precompute=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company Currency")
    receipt_date = fields.Datetime(related="picking_id.date_done", string="Received On")
    description = fields.Text(string="What happened")
    evidence_ids = fields.Many2many(
        "ir.attachment",
        string="Attach photos for the supplier",
        copy=False,
        help="Photos of the damage. Unlike files in the chatter, they are printed in the claim notice.",
    )
    has_tracked_goods = fields.Boolean(compute="_compute_has_tracked_goods")
    needs_evidence = fields.Boolean(
        compute="_compute_needs_evidence", help="Damaged or wrong goods are claimed without any photo."
    )
    supplier_reference = fields.Char(help="Claim or return authorization number issued by the supplier.", copy=False)
    line_ids = fields.One2many("dock.claim.line", "claim_id", string="Claimed Goods", copy=True)
    resolution = fields.Selection(
        [("refund", "Credit note"), ("replacement", "Replacement goods")],
        string="Ask For",
        default="refund",
        required=True,
        tracking=True,
        help="Credit note: the supplier takes the units off the bill. Replacement: the bill stays as it is and the "
        "supplier delivers the units again.",
    )

    allocation_ids = fields.One2many(
        "dock.claim.allocation", "claim_id", string="Bill Allocations", groups=MONEY_GROUPS
    )

    requester_id = fields.Many2one(
        "res.users",
        string="Raised By",
        required=True,
        readonly=True,
        copy=False,
        default=lambda self: self.env.user,
        index=True,
    )
    workflow_state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "Submitted"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("cancelled", "Cancelled"),
        ],
        string="Decision",
        default="draft",
        required=True,
        readonly=True,
        copy=False,
    )
    document_state = fields.Selection(
        [
            ("none", "Not generated"),
            ("missing", "Needs repair"),
            ("pending", "In progress"),
            ("done", "Completed"),
        ],
        string="Documents",
        compute="_compute_document_state",
        store=True,
    )
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "To Approve"),
            ("approved", "Approved"),
            ("settled", "Settled"),
            ("rejected", "Rejected"),
            ("cancelled", "Cancelled"),
        ],
        string="Status",
        compute="_compute_state",
        store=True,
        index=True,
        tracking=True,
        group_expand=True,
    )
    submitted_on = fields.Datetime(readonly=True, copy=False)
    decided_by_id = fields.Many2one("res.users", string="Decided By", readonly=True, copy=False)
    decided_on = fields.Datetime(readonly=True, copy=False)
    decision_reason = fields.Text(readonly=True, copy=False)
    settled_on = fields.Datetime(compute="_compute_state", store=True)

    deadline_date = fields.Date(string="Claim Deadline", compute="_compute_deadline_date", store=True, index=True)
    is_late = fields.Boolean(compute="_compute_is_late", search="_search_is_late", string="Past Deadline")
    reminded_deadline = fields.Date(readonly=True, copy=False, help="Deadline for which a reminder was already sent.")

    credit_note_ids = fields.One2many("account.move", "dock_claim_id", string="Credit Notes", groups=MONEY_GROUPS)
    credit_note_count = fields.Integer(compute="_compute_credit_note_count", groups=MONEY_GROUPS)
    return_picking_ids = fields.Many2many("stock.picking", compute="_compute_return_picking_ids", string="Returns")
    return_picking_count = fields.Integer(compute="_compute_return_picking_ids")
    replacement_picking_ids = fields.Many2many(
        "stock.picking", compute="_compute_replacement_picking_ids", string="Replacements"
    )
    replacement_picking_count = fields.Integer(compute="_compute_replacement_picking_ids")
    credit_state = fields.Selection(
        [
            ("none", "No credit note"),
            ("draft", "Draft, not booked yet"),
            ("open", "Posted, not used yet"),
            ("used", "Posted and used"),
        ],
        string="Supplier Credit",
        compute="_compute_credit_state",
        store=True,
        groups=MONEY_GROUPS,
        help="A posted credit note is only worth its money once it is reconciled: with the disputed bill, with another "
        "bill of the supplier or with a refund.",
    )
    amount_open_credit = fields.Monetary(
        string="Credit Not Used Yet",
        compute="_compute_credit_state",
        store=True,
        currency_field="company_currency_id",
        groups=MONEY_GROUPS,
        help="Untaxed share, in company currency, of the credit note balance that is not reconciled yet.",
    )

    amount_untaxed = fields.Monetary(
        string="Claimed (untaxed)", compute="_compute_amounts", store=True, groups=MONEY_GROUPS
    )
    amount_total = fields.Monetary(
        string="Claimed (incl. tax)", compute="_compute_amounts", store=True, groups=MONEY_GROUPS
    )
    amount_company = fields.Monetary(
        string="Claimed Value",
        compute="_compute_amounts",
        store=True,
        currency_field="company_currency_id",
        groups=MONEY_GROUPS,
        help="Untaxed claimed value in company currency, at the rate of the disputed bill.",
    )
    amount_recovered = fields.Monetary(
        string="Recovered Value",
        compute="_compute_amount_recovered",
        store=True,
        currency_field="company_currency_id",
        groups=MONEY_GROUPS,
        help="Untaxed value in company currency of what the supplier made good: posted vendor credit notes, and "
        "replacement goods at the billed price.",
    )
    amount_disputed = fields.Monetary(
        string="Still Disputed",
        compute="_compute_amount_recovered",
        store=True,
        currency_field="company_currency_id",
        groups=MONEY_GROUPS,
        help="Untaxed billed value in company currency of the units that are neither credited nor replaced yet. Zero "
        "unless the claim is submitted or approved.",
    )
    days_to_settle = fields.Float(
        string="Days to Settle",
        compute="_compute_days_to_settle",
        store=True,
        aggregator="avg",
        digits=(16, 1),
        help="From submission to the last document of the settlement.",
    )

    _company_name_uniq = models.Constraint("UNIQUE(company_id, name)", "The claim reference must be unique.")

    # ------------------------------------------------------------------
    # Computed fields
    # ------------------------------------------------------------------

    @api.depends("picking_id")
    def _compute_from_receipt(self):
        for claim in self:
            order = claim.picking_id.purchase_id
            claim.purchase_id = order
            claim.company_id = claim.picking_id.company_id
            claim.partner_id = order.partner_id
            claim.currency_id = order.currency_id

    @api.depends("picking_id.date_done", "partner_id")
    def _compute_deadline_date(self):
        for claim in self:
            received = claim.picking_id.date_done
            company = claim.company_id
            window = claim.partner_id.with_company(company).dock_claim_window_days or company.dock_claim_window_days
            claim.deadline_date = received.date() + timedelta(days=window) if received else False

    @api.depends("deadline_date", "workflow_state", "submitted_on")
    def _compute_is_late(self):
        today = fields.Date.context_today(self)
        for claim in self:
            reference = claim.submitted_on.date() if claim.submitted_on else today
            claim.is_late = bool(claim.deadline_date and reference > claim.deadline_date)

    def _search_is_late(self, operator, value):
        if operator != "in":
            return NotImplemented
        self.flush_model(["submitted_on", "deadline_date"])
        query = SQL(
            "SELECT id FROM dock_claim WHERE COALESCE(submitted_on::date, %s) > deadline_date",
            fields.Date.context_today(self),
        )
        late = [("id", "in", query)]
        return late if True in value else [("id", "not in", query)]

    @api.depends(
        "workflow_state",
        "line_ids.qty_to_return",
        "line_ids.return_move_ids.state",
        "line_ids.qty_to_replace",
        "line_ids.replacement_move_ids.state",
        "line_ids.allocation_ids.qty_to_credit",
        "line_ids.allocation_ids.is_resolved",
    )
    def _compute_document_state(self):
        for claim in self:
            if claim.workflow_state != "approved":
                claim.document_state = "none"
                continue
            lines, allocations = claim.line_ids, claim.line_ids.allocation_ids
            transfers = (lines.return_move_ids | lines.replacement_move_ids).filtered(lambda m: m.state != "cancel")
            if (
                any(lines.mapped("qty_to_return"))
                or any(lines.mapped("qty_to_replace"))
                or any(allocations.mapped("qty_to_credit"))
            ):
                claim.document_state = "missing"
            elif all(move.state == "done" for move in transfers) and all(allocations.mapped("is_resolved")):
                claim.document_state = "done"
            else:
                claim.document_state = "pending"

    @api.depends("workflow_state", "document_state")
    def _compute_state(self):
        for claim in self:
            settled = claim.workflow_state == "approved" and claim.document_state == "done"
            claim.state = "settled" if settled else claim.workflow_state
            claim.settled_on = (claim.settled_on or fields.Datetime.now()) if settled else False

    @api.depends(
        "line_ids.quantity",
        "line_ids.purchase_line_id",
        "line_ids.allocation_ids.amount_untaxed",
        "line_ids.allocation_ids.amount_total",
        "line_ids.allocation_ids.amount_company",
    )
    def _compute_amounts(self):
        """Value the claim at billed prices once quantities are reserved, at order prices before that."""
        for claim in self:
            allocations = claim.line_ids.allocation_ids
            if allocations:
                claim.amount_untaxed = sum(row._in_claim_currency(row.amount_untaxed) for row in allocations)
                claim.amount_total = sum(row._in_claim_currency(row.amount_total) for row in allocations)
                claim.amount_company = sum(allocations.mapped("amount_company"))
                continue
            estimate = sum(line.quantity * line.purchase_line_id.price_unit_discounted for line in claim.line_ids)
            claim.amount_untaxed = claim.amount_total = estimate
            claim.amount_company = estimate / (claim.purchase_id.currency_rate or 1.0)

    @api.depends("submitted_on", "settled_on")
    def _compute_days_to_settle(self):
        for claim in self:
            settled = claim.settled_on and claim.submitted_on
            claim.days_to_settle = (claim.settled_on - claim.submitted_on) / timedelta(days=1) if settled else 0.0

    @api.depends("line_ids.allocation_ids.amount_recovered", "line_ids.allocation_ids.amount_disputed_company")
    def _compute_amount_recovered(self):
        for claim in self:
            allocations = claim.line_ids.allocation_ids
            claim.amount_recovered = sum(allocations.mapped("amount_recovered"))
            claim.amount_disputed = sum(allocations.mapped("amount_disputed_company"))

    @api.depends(
        "credit_note_ids.state",
        "credit_note_ids.amount_residual_signed",
        "credit_note_ids.amount_untaxed_signed",
        "credit_note_ids.amount_total_signed",
    )
    def _compute_credit_state(self):
        for claim in self:
            active = claim.credit_note_ids.filtered(lambda move: move.state != "cancel")
            posted = active.filtered(lambda move: move.state == "posted")
            # Untaxed like every other amount of a claim, so the three parts of the exposure can be added.
            claim.amount_open_credit = sum(
                abs(move.amount_residual_signed * move.amount_untaxed_signed / move.amount_total_signed)
                for move in posted
                if move.amount_total_signed
            )
            if not active:
                claim.credit_state = "none"
            elif active != posted:
                claim.credit_state = "draft"
            else:
                is_used = claim.company_currency_id.is_zero(claim.amount_open_credit)
                claim.credit_state = "used" if is_used else "open"

    @api.depends("credit_note_ids")
    def _compute_credit_note_count(self):
        for claim in self:
            claim.credit_note_count = len(claim.credit_note_ids)

    @api.depends("line_ids.return_move_ids.picking_id")
    def _compute_return_picking_ids(self):
        for claim in self:
            claim.return_picking_ids = claim.line_ids.return_move_ids.picking_id
            claim.return_picking_count = len(claim.return_picking_ids)

    @api.depends("line_ids.replacement_move_ids.picking_id")
    def _compute_replacement_picking_ids(self):
        for claim in self:
            claim.replacement_picking_ids = claim.line_ids.replacement_move_ids.picking_id
            claim.replacement_picking_count = len(claim.replacement_picking_ids)

    # ------------------------------------------------------------------
    # Constraints and guarded CRUD
    # ------------------------------------------------------------------

    @api.constrains("picking_id")
    def _check_receipt(self):
        for claim in self:
            receipt = claim.picking_id
            if receipt.state != "done" or receipt.picking_type_code != "incoming" or not receipt.purchase_id:
                raise ValidationError(
                    self.env._("%s is not a validated receipt of a purchase order.", receipt.display_name)
                )

    @api.constrains("picking_id", "line_ids")
    def _check_lines_belong_to_order(self):
        self.line_ids._check_origin()

    @api.model_create_multi
    def create(self, vals_list):
        records = without_forged_defaults(self, CREATE_FIELDS)
        for vals in vals_list:
            check_fields(self, vals, CREATE_FIELDS)
            receipt = self.env["stock.picking"].browse(vals.get("picking_id"))
            vals["name"] = self.env["ir.sequence"].with_company(receipt.company_id).next_by_code(
                "dock.claim"
            ) or self.env._("New")
        claims = super(DockClaim, records).create(vals_list)
        claims._attach_evidence()
        return claims

    def write(self, vals):
        check_fields(self, vals, CREATE_FIELDS)
        if DRAFT_FIELDS & vals.keys():
            self._require_state("draft")
        if OPEN_FIELDS & vals.keys():
            self._require_state("draft", "submitted", "approved")
        result = super().write(vals)
        if "evidence_ids" in vals:
            self._attach_evidence()
        return result

    def _attach_evidence(self):
        """Tie uploaded files to their claim, so whoever may read the claim may read them, and nobody else.

        A file of another record is refused. Otherwise a claim could show a document its author must not see.
        """
        for claim in self:
            for attachment in claim.evidence_ids.sudo():
                is_new = not attachment.res_id and attachment.create_uid == self.env.user
                if attachment.res_model != self._name or not (is_new or attachment.res_id == claim.id):
                    raise AccessError(self.env._("Evidence has to be uploaded to the claim itself."))
                if is_new:
                    attachment.res_id = claim.id

    @api.depends("line_ids.tracking")
    def _compute_has_tracked_goods(self):
        for claim in self:
            claim.has_tracked_goods = any(line.tracking not in (False, "none") for line in claim.line_ids)

    @api.depends("workflow_state", "evidence_ids", "line_ids.kind")
    def _compute_needs_evidence(self):
        for claim in self:
            claim.needs_evidence = (
                claim.workflow_state in ("draft", "submitted")
                and not claim.evidence_ids
                and any(line.requires_return for line in claim.line_ids)
            )

    def _workflow_write(self, vals):
        """Write protected fields from workflow code.

        Skips only the field guard of write(). Access rights and record rules of the acting user still apply. The
        leading underscore keeps the method out of reach of RPC clients.
        """
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        self._require_state("draft")

    def _require_state(self, *states):
        for claim in self:
            if claim.workflow_state not in states:
                labels = dict(self._fields["workflow_state"]._description_selection(self.env))
                raise UserError(
                    self.env._(
                        "Claim %(claim)s is %(current)s. This is only possible while it is: %(expected)s.",
                        claim=claim.name,
                        current=labels[claim.workflow_state],
                        expected=", ".join(labels[state] for state in states),
                    )
                )

    # ------------------------------------------------------------------
    # Workflow
    # ------------------------------------------------------------------

    def _begin_transition(self, group, *states):
        """Common entry of every transition: role, record access, row lock, then a fresh state check."""
        if not self.env.user.has_group(group):
            raise AccessError(self.env._("You do not have the role required for this step of a supplier claim."))
        self.check_access("write")
        self.env.flush_all()
        self.env.cr.execute(
            SQL("SELECT id FROM dock_claim WHERE id IN %s ORDER BY id FOR UPDATE", tuple(self.ids or [0]))
        )
        self.invalidate_recordset()
        self._require_state(*states)

    def action_submit(self):
        """Reserve the claimed quantities on the vendor bills and ask for a decision."""
        self._begin_transition(GROUP_CLERK, "draft")
        for claim in self:
            if claim.requester_id != self.env.user:
                raise AccessError(self.env._("Only %s can submit this claim.", claim.requester_id.name))
            if not claim.line_ids:
                raise UserError(self.env._("Add at least one line describing the missing or damaged goods."))
        self.line_ids.purchase_line_id._dock_claim_lock()
        self._workflow_write({"workflow_state": "submitted", "submitted_on": fields.Datetime.now()})
        self.line_ids._reserve_on_bills()
        self._check_quantities()
        for claim in self:
            reviewer = claim._get_reviewer()
            if reviewer:
                claim.activity_schedule(REVIEW_ACTIVITY, user_id=reviewer.id)
        return True

    def action_approve(self, reason=None):
        """Approve and generate the native return and credit notes, all in one transaction."""
        self._begin_transition(GROUP_APPROVER, "submitted")
        for claim in self:
            if claim.requester_id == self.env.user:
                raise UserError(self.env._("You raised claim %s, so someone else has to approve it.", claim.name))
            if claim.is_late and not (reason or "").strip():
                raise UserError(
                    self.env._(
                        "Claim %(claim)s was submitted after the supplier deadline of %(deadline)s. "
                        "Approve it as an exception and give a reason.",
                        claim=claim.name,
                        deadline=claim.deadline_date,
                    )
                )
        self.line_ids.purchase_line_id._dock_claim_lock()
        # Goods or credit notes may have arrived since submission.
        self._check_quantities()
        self._record_decision("approved", reason)
        self._ensure_documents()
        return True

    def action_reject(self, reason):
        self._begin_transition(GROUP_APPROVER, "submitted")
        self._require_reason(reason)
        self._record_decision("rejected", reason)
        self._release_reservation()
        return True

    def action_request_changes(self, reason):
        self._begin_transition(GROUP_APPROVER, "submitted")
        self._require_reason(reason)
        self._record_decision("draft", reason)
        self._workflow_write({"submitted_on": False})
        self._release_reservation()
        return True

    def action_cancel(self, reason):
        """Withdraw a claim. Once goods left or the credit note is posted, those documents have to be reversed."""
        self._begin_transition(GROUP_CLERK, "draft", "submitted", "approved")
        self._require_reason(reason)
        is_approver = self.env.user.has_group(GROUP_APPROVER)
        for claim in self:
            if claim.workflow_state == "approved":
                if not is_approver:
                    raise AccessError(self.env._("Only a claims approver can cancel an approved claim."))
                claim._cancel_documents()
        self._record_decision("cancelled", reason)
        self._release_reservation()
        return True

    def action_repair_documents(self):
        """Create again whatever document is missing, for example after someone cancelled the return."""
        self._begin_transition(GROUP_APPROVER, "approved")
        self.line_ids.purchase_line_id._dock_claim_lock()
        self._check_quantities()
        self._ensure_documents()
        return True

    def action_change_resolution(self, reason):
        """Ask for the other settlement: the supplier has no stock left, or prefers to send the goods again.

        Whatever already arrived or was booked stays. Only open documents of the old settlement are cancelled, and
        ``_ensure_documents`` creates what the new one needs for the rest.
        """
        self._begin_transition(GROUP_APPROVER, "submitted", "approved")
        self._require_reason(reason)
        labels = dict(self._fields["resolution"]._description_selection(self.env))
        self.line_ids.purchase_line_id._dock_claim_lock()
        for claim in self:
            resolution = "refund" if claim.resolution == "replacement" else "replacement"
            if claim.workflow_state == "approved":
                claim._drop_open_settlement_documents()
            claim._workflow_write({"resolution": resolution})
            claim.message_post(
                body=self.env._(
                    "Settlement changed to %(resolution)s: %(reason)s",
                    resolution=labels[resolution],
                    reason=reason.strip(),
                ),
                subtype_xmlid="mail.mt_comment",
            )
        self._check_quantities()
        self.filtered(lambda claim: claim.workflow_state == "approved")._ensure_documents()
        return True

    def _require_reason(self, reason):
        if not (reason or "").strip():
            raise UserError(
                self.env._("Give a reason: the requester and the auditor need to understand this decision.")
            )

    def _record_decision(self, workflow_state, reason):
        self._workflow_write(
            {
                "workflow_state": workflow_state,
                "decided_by_id": self.env.user.id,
                "decided_on": fields.Datetime.now(),
                "decision_reason": (reason or "").strip() or False,
            }
        )
        labels = dict(self._fields["workflow_state"]._description_selection(self.env))
        for claim in self:
            if reason:
                claim.message_post(
                    body=self.env._("%(decision)s: %(reason)s", decision=labels[workflow_state], reason=reason.strip()),
                    subtype_xmlid="mail.mt_comment",
                )
        self.activity_unlink([REVIEW_ACTIVITY, DEADLINE_ACTIVITY])

    def _get_reviewer(self):
        """The buyer if they may approve claims, otherwise the approver configured on the company."""
        self.ensure_one()
        candidates = self.purchase_id.user_id | self.company_id.sudo().dock_claim_approver_id
        return candidates.sudo().filtered(
            lambda user: user.active
            and user != self.requester_id
            and user.has_group(GROUP_APPROVER)
            and self.company_id in user.company_ids
        )[:1]

    # ------------------------------------------------------------------
    # Quantities
    # ------------------------------------------------------------------

    def _release_reservation(self):
        # sudo: allocations expose bill data, so no role can edit them and a clerk cannot even read them. The
        # transition itself is already authorized.
        self.sudo().line_ids.allocation_ids.unlink()

    def _check_quantities(self):
        """Verify the result instead of predicting it.

        The claim is already part of the balances when this runs. If it asks for more than was billed, or for goods
        that arrived after all, a balance is negative and the raised error rolls the whole transition back.
        """
        self.env.flush_all()
        order_lines = self.line_ids.purchase_line_id
        balances = self.env["dock.claim.exposure"]._get_balances(order_lines)
        returnable = self.line_ids.move_id._dock_claim_returnable()
        for line in self.line_ids:
            balance = balances.get(line.purchase_line_id.id)
            if not balance:
                raise UserError(
                    self.env._(
                        "%s cannot be claimed. Its purchase order is not confirmed, or it is a kit that is received as "
                        "separate components.",
                        line.product_id.display_name,
                    )
                )
            uom = line.uom_id
            if uom.compare(balance.credit_balance, 0) < 0:
                raise UserError(line._message_over_billed(balance))
            if line.kind == "shortage" and uom.compare(balance.shortage_balance, 0) < 0:
                raise UserError(line._message_not_short(balance))
            if line.requires_return and uom.compare(balance.surplus_balance, 0) < 0:
                raise UserError(line._message_surplus(balance))
            if line.requires_return and uom.compare(returnable[line.move_id.id], 0) < 0:
                raise UserError(line._message_not_returnable(returnable[line.move_id.id]))
        self.line_ids._check_lots()

    # ------------------------------------------------------------------
    # Scheduled action
    # ------------------------------------------------------------------

    @api.model
    def _cron_remind_deadlines(self):
        """Remind the responsible user once per deadline of every undecided claim.

        ``reminded_deadline`` makes the job safe to run any number of times.
        """
        today = fields.Date.context_today(self)
        reminded = self.browse()
        for company in self.env["res.company"].search([]):
            claims = self.search(
                [
                    ("company_id", "=", company.id),
                    ("workflow_state", "in", ("draft", "submitted")),
                    ("deadline_date", "<=", today + timedelta(days=company.dock_claim_reminder_days)),
                ]
            ).filtered(lambda claim: claim.reminded_deadline != claim.deadline_date)
            for claim in claims:
                user = claim.requester_id if claim.workflow_state == "draft" else claim._get_reviewer()
                claim.activity_schedule(
                    DEADLINE_ACTIVITY,
                    date_deadline=claim.deadline_date,
                    user_id=(user or claim.requester_id).id,
                )
                claim._workflow_write({"reminded_deadline": claim.deadline_date})
            reminded |= claims
        return reminded

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def action_open_returns(self):
        self.ensure_one()
        return self._document_action(self.return_picking_ids, self.env._("Returns"))

    def action_open_replacements(self):
        self.ensure_one()
        return self._document_action(self.replacement_picking_ids, self.env._("Replacements"))

    def action_open_credit_notes(self):
        self.ensure_one()
        return self._document_action(self.credit_note_ids, self.env._("Vendor Credit Notes"))

    def _document_action(self, records, name):
        action = {"type": "ir.actions.act_window", "name": name, "res_model": records._name}
        if len(records) == 1:
            return {**action, "view_mode": "form", "res_id": records.id}
        return {**action, "view_mode": "list,form", "domain": [("id", "in", records.ids)]}

    def action_send_notice(self):
        """Open the composer with the claim notice attached. Nothing is sent before the user confirms."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_model": self._name,
                "default_res_ids": self.ids,
                "default_template_id": self.env.ref("dock_claim.mail_template_claim_notice").id,
                "default_composition_mode": "comment",
                "default_email_layout_xmlid": "mail.mail_notification_light",
            },
        }
