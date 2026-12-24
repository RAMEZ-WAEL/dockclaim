from datetime import timedelta

from odoo import api, fields, models

from .dock_claim import GROUP_ACCOUNTANT, GROUP_APPROVER, GROUP_CLERK
from .dock_claim_exposure import SHORTAGE_DOMAIN

RECOVERY_PERIOD_DAYS = 90
LIST_LIMIT = 6


class DockClaim(models.Model):
    _inherit = "dock.claim"

    @api.model
    def get_overview(self):
        """Figures of the operational overview, for the current user and the selected companies.

        No sudo: every figure is an ordinary ORM query, so record rules and field groups shape the result exactly as
        they shape the list a card opens. Each card carries the domain it was counted with.
        """
        self.check_access("read")
        user = self.env.user
        is_approver = user.has_group(GROUP_APPROVER)
        sees_money = is_approver or user.has_group(GROUP_ACCOUNTANT)
        soon = fields.Date.context_today(self) + timedelta(days=self.env.company.dock_claim_reminder_days)
        undecided = [("state", "in", ("draft", "submitted"))]

        cards = [self._overview_exposure_card(sees_money)]
        if is_approver:
            cards.append(
                self._overview_card(
                    "to_approve", self.env._("Waiting for a decision"), [("state", "=", "submitted")], True
                )
            )
        elif user.has_group(GROUP_CLERK):
            cards.append(
                self._overview_card(
                    "my_drafts",
                    self.env._("My drafts to submit"),
                    [("state", "=", "draft"), ("requester_id", "=", user.id)],
                    sees_money,
                )
            )
        cards.append(
            self._overview_card(
                "deadline", self.env._("Deadline at risk"), [*undecided, ("deadline_date", "<=", soon)], sees_money
            )
        )
        cards.append(
            self._overview_card(
                "to_ship",
                self.env._("Returns to ship"),
                [("state", "=", "approved"), ("line_ids.return_move_ids.state", "not in", ("done", "cancel", False))],
                sees_money,
            )
        )
        if sees_money:
            cards.append(
                self._overview_card(
                    "to_credit",
                    self.env._("Credit notes to post"),
                    [("state", "=", "approved"), ("credit_note_ids.state", "=", "draft")],
                    True,
                )
            )
            cards.append(self._overview_recovery_card())
        if is_approver:
            missing = self._overview_card(
                "missing", self.env._("Documents to repair"), [("document_state", "=", "missing")], True
            )
            if missing["count"]:
                cards.append(missing)
        return {
            "currency_id": self.env.company.currency_id.id,
            "cards": cards,
            "deadlines": self._overview_deadlines(undecided),
            "suppliers": self._overview_suppliers() if sees_money else [],
        }

    def _overview_card(self, key, label, domain, with_amount):
        card = {
            "key": key,
            "label": label,
            "count": self.search_count(domain),
            "res_model": self._name,
            "domain": domain,
        }
        if with_amount:
            card["amount"] = self._overview_sum(self._name, domain, "amount_company")
        return card

    def _overview_exposure_card(self, with_amount):
        domain = SHORTAGE_DOMAIN
        card = {
            "key": "exposure",
            "label": self.env._("Billed, missing, unclaimed"),
            "count": self.env["dock.claim.exposure"].search_count(domain),
            "res_model": "dock.claim.exposure",
            "domain": domain,
        }
        if with_amount:
            card["amount"] = self._overview_sum("dock.claim.exposure", domain, "exposure_amount")
        return card

    def _overview_recovery_card(self):
        since = fields.Datetime.now() - timedelta(days=RECOVERY_PERIOD_DAYS)
        domain = [("state", "=", "settled"), ("settled_on", ">=", fields.Datetime.to_string(since))]
        card = self._overview_card(
            "recovery", self.env._("Recovered in %s days", RECOVERY_PERIOD_DAYS), domain, with_amount=False
        )
        claimed = self._overview_sum(self._name, domain, "amount_company")
        card["amount"] = self._overview_sum(self._name, domain, "amount_recovered")
        card["rate"] = card["amount"] / claimed if claimed else None
        return card

    def _overview_sum(self, model, domain, field):
        """Sum a company-currency amount across companies, converted to the currency of the current company."""
        company = self.env.company
        today = fields.Date.context_today(self)
        groups = self.env[model]._read_group(domain, ["company_id"], [f"{field}:sum"])
        return sum(
            source.currency_id._convert(amount, company.currency_id, company, today) for source, amount in groups
        )

    def _overview_deadlines(self, undecided):
        today = fields.Date.context_today(self)
        claims = self.search([*undecided, ("deadline_date", "!=", False)], order="deadline_date, id", limit=LIST_LIMIT)
        return [
            {
                "id": claim.id,
                "name": claim.name,
                "supplier": claim.partner_id.display_name,
                "state": claim.state,
                "days_left": (claim.deadline_date - today).days,
            }
            for claim in claims
        ]

    def _overview_suppliers(self):
        """Suppliers ranked by claimed value, with the share recovered so far."""
        company = self.env.company
        today = fields.Date.context_today(self)
        totals = {}
        groups = self._read_group(
            [("state", "in", ("approved", "settled"))],
            ["partner_id", "company_id"],
            ["amount_company:sum", "amount_recovered:sum", "__count"],
        )
        for partner, source, claimed, recovered, count in groups:
            total = totals.setdefault(
                partner.id,
                {"id": partner.id, "name": partner.display_name, "claimed": 0.0, "recovered": 0.0, "count": 0},
            )
            total["claimed"] += source.currency_id._convert(claimed, company.currency_id, company, today)
            total["recovered"] += source.currency_id._convert(recovered, company.currency_id, company, today)
            total["count"] += count
        return sorted(totals.values(), key=lambda total: -total["claimed"])[:LIST_LIMIT]
