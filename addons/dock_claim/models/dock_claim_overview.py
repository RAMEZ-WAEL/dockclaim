from datetime import timedelta

from dateutil.relativedelta import relativedelta
from odoo import api, fields, models

from .dock_claim import GROUP_ACCOUNTANT, GROUP_APPROVER, GROUP_CLERK
from .dock_claim_exposure import SHORTAGE_DOMAIN

RECOVERY_PERIOD_DAYS = 90
DISCREPANCY_MONTHS = 12
# A claim enters the next age group on this day. The last group is open.
AGING_DAYS = (7, 14, 30)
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
        still_open = ("done", "cancel", False)
        cards.append(
            self._overview_card(
                "to_ship",
                self.env._("Returns to ship"),
                [("state", "=", "approved"), ("line_ids.return_move_ids.state", "not in", still_open)],
                sees_money,
            )
        )
        cards.append(
            self._overview_card(
                "to_receive",
                self.env._("Replacements to receive"),
                [("state", "=", "approved"), ("line_ids.replacement_move_ids.state", "not in", still_open)],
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
        if user.has_group(GROUP_ACCOUNTANT):
            cards.append(self._overview_payments_card())
        if is_approver:
            missing = self._overview_card(
                "missing", self.env._("Documents to repair"), [("document_state", "=", "missing")], True
            )
            if missing["count"]:
                cards.append(missing)
        if sees_money:
            cards += self._overview_result_cards()
        return {
            "currency_id": self.env.company.currency_id.id,
            "cards": cards,
            "exposure": self._overview_exposure(cards[0]) if sees_money else None,
            "aging": self._overview_aging(sees_money),
            "deadlines": self._overview_deadlines(undecided),
            "suppliers": self._overview_suppliers() if sees_money else [],
        }

    def _overview_card(self, key, label, domain, with_amount):
        amount_field = "amount_company" if with_amount else None
        return self._overview_count(self._name, key, label, domain, amount_field)

    def _overview_exposure_card(self, with_amount):
        return self._overview_count(
            "dock.claim.exposure",
            "exposure",
            self.env._("Billed, missing, unclaimed"),
            SHORTAGE_DOMAIN,
            "exposure_amount" if with_amount else None,
        )

    def _overview_count(self, model, key, label, domain, amount_field):
        """A card with the number of records, and their amount if ``amount_field`` is given, from one query."""
        card = {"key": key, "label": label, "res_model": model, "domain": domain}
        if amount_field:
            card["count"], card["amount"] = self._overview_totals(model, domain, amount_field)
        else:
            card["count"] = self.env[model].search_count(domain)
        return card

    def _overview_payments_card(self):
        """Money sent without naming a bill, larger than what is undisputed. See ``account.move.line``."""
        lines = self.env["account.move.line"]._dock_claim_payments_to_check(self.env.companies)
        return self._overview_count(
            "account.move.line",
            "payments",
            self.env._("Payments to check"),
            [("id", "in", lines.ids)],
            "amount_residual",
        )

    # What came out of it --------------------------------------------------

    def _overview_result_cards(self):
        since = fields.Datetime.now() - timedelta(days=RECOVERY_PERIOD_DAYS)
        settled = [("state", "=", "settled"), ("settled_on", ">=", fields.Datetime.to_string(since))]
        recovery = self._overview_card(
            "recovery", self.env._("Recovered in %s days", RECOVERY_PERIOD_DAYS), settled, with_amount=False
        )
        _count, claimed, recovery["amount"] = self._overview_totals(
            self._name, settled, "amount_company", "amount_recovered"
        )
        recovery["rate"] = recovery["amount"] / claimed if claimed else None

        speed = self._overview_card("days_to_settle", self.env._("Average days to settle"), settled, with_amount=False)
        speed["days"] = self._read_group(settled, [], ["days_to_settle:avg"])[0][0] or None

        Report = self.env["dock.claim.supplier.report"]
        first_month = fields.Date.start_of(
            fields.Date.context_today(self) - relativedelta(months=DISCREPANCY_MONTHS - 1), "month"
        )
        billed = [("month", ">=", fields.Date.to_string(first_month))]
        count, claimed, billed_value = self._overview_totals(Report._name, billed, "claimed_value", "billed_value")
        discrepancy = {
            "key": "discrepancy",
            "label": self.env._("Supplier discrepancy rate"),
            "count": count,
            "res_model": Report._name,
            "domain": billed,
            "rate": claimed / billed_value if billed_value else None,
            "billed": billed_value,
            "claimed": claimed,
            "months": DISCREPANCY_MONTHS,
        }
        return [recovery, speed, discrepancy]

    def _overview_exposure(self, unclaimed):
        """Money that is still at stake, untaxed. A unit is in exactly one part, so the parts can be added.

        An unclaimed unit is in no open claim. A disputed one has no posted credit note. A credit that is not used yet
        belongs to a posted credit note.
        """
        parts = [
            {**unclaimed, "label": self.env._("Not claimed yet")},
            self._overview_count(
                self._name,
                "disputed",
                self.env._("In open claims"),
                [("state", "in", ("submitted", "approved")), ("amount_disputed", ">", 0)],
                "amount_disputed",
            ),
            self._overview_count(
                self._name,
                "open_credit",
                self.env._("Credited, not used yet"),
                [("amount_open_credit", ">", 0)],
                "amount_open_credit",
            ),
        ]
        return {"total": sum(part["amount"] for part in parts), "parts": parts}

    def _overview_aging(self, with_amount):
        """Submitted and approved claims by the days since their submission. Every claim is in one bucket."""
        now = fields.Datetime.now()
        buckets = []
        newer_than = 0
        for days in (*AGING_DAYS, None):
            domain = [("state", "in", ("submitted", "approved"))]
            if newer_than:
                domain.append(("submitted_on", "<=", fields.Datetime.to_string(now - timedelta(days=newer_than))))
            if days:
                domain.append(("submitted_on", ">", fields.Datetime.to_string(now - timedelta(days=days))))
            if not newer_than:
                label = self.env._("Less than %s days", days)
            elif days:
                label = self.env._("%(first)s to %(last)s days", first=newer_than, last=days - 1)
            else:
                label = self.env._("%s days or more", newer_than)
            amount_field = "amount_disputed" if with_amount else None
            buckets.append(self._overview_count(self._name, f"age_{newer_than}", label, domain, amount_field))
            newer_than = days
        return buckets

    def _overview_totals(self, model, domain, *names):
        """Number of records, and sums of company-currency amounts in the currency of the current company."""
        company = self.env.company
        today = fields.Date.context_today(self)
        count, sums = 0, [0.0] * len(names)
        for source, records, *amounts in self.env[model]._read_group(
            domain, ["company_id"], ["__count", *(f"{name}:sum" for name in names)]
        ):
            count += records
            for index, amount in enumerate(amounts):
                sums[index] += source.currency_id._convert(amount, company.currency_id, company, today)
        return count, *sums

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
