import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { formatMonetary } from "@web/views/fields/formatters";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

/** Cards about results. All others ask somebody to do something. */
const RESULT_CARDS = ["recovery", "days_to_settle", "discrepancy"];
const ALERT_CARDS = ["exposure", "deadline", "missing", "payments"];

export class DockClaimOverview extends Component {
    static template = "dock_claim.Overview";
    static components = { Layout };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null, loading: false });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("dock.claim", "get_overview", []);
        } finally {
            this.state.loading = false;
        }
    }

    print() {
        return this.action.doAction("dock_claim.action_dock_claim_print_exposure");
    }

    get workCards() {
        return this.state.data.cards.filter((card) => !RESULT_CARDS.includes(card.key));
    }

    get resultCards() {
        return this.state.data.cards.filter((card) => RESULT_CARDS.includes(card.key));
    }

    get largestAge() {
        return Math.max(...this.state.data.aging.map((bucket) => bucket.count), 1);
    }

    get openClaimCount() {
        return this.state.data.aging.reduce((total, bucket) => total + bucket.count, 0);
    }

    isAlert(card) {
        return card.count > 0 && ALERT_CARDS.includes(card.key);
    }

    /** Width of one part of the exposure bar. An empty part takes no space, a small one stays visible. */
    partStyle(part) {
        return `flex: ${part.amount} 1 0; min-width: ${part.amount > 0 ? 6 : 0}px`;
    }

    /** Headline and explanation of a result card. A missing figure is shown as a dash, not as zero. */
    result(card) {
        if (card.key === "recovery") {
            return {
                figure: this.formatAmount(card.amount),
                note:
                    card.rate === null
                        ? _t("No claim was settled")
                        : _t("%s%% of what was claimed", Math.round(card.rate * 100)),
            };
        }
        if (card.key === "days_to_settle") {
            return {
                figure: card.days === null ? "–" : card.days.toFixed(1),
                note: _t("%s claims, from submission to the last document", card.count),
            };
        }
        return {
            figure: card.rate === null ? "–" : `${(card.rate * 100).toFixed(1)}%`,
            note: _t("%s claimed of %s billed in %s months", ...[
                this.formatAmount(card.claimed),
                this.formatAmount(card.billed),
                card.months,
            ]),
        };
    }

    get display() {
        return { controlPanel: {} };
    }

    get largestClaimedAmount() {
        return Math.max(...this.state.data.suppliers.map((supplier) => supplier.claimed), 1);
    }

    formatAmount(amount) {
        return formatMonetary(amount, { currencyId: this.state.data.currency_id });
    }

    deadlineLabel(claim) {
        if (claim.days_left < 0) {
            return _t("%s days late", -claim.days_left);
        }
        return claim.days_left === 0 ? _t("Today") : _t("%s days left", claim.days_left);
    }

    deadlineClass(claim) {
        if (claim.days_left < 0) {
            return "text-bg-danger";
        }
        return claim.days_left <= 3 ? "text-bg-warning" : "text-bg-light";
    }

    /** Open exactly the records the figure was computed from. */
    openCard(card) {
        this.openList(card.label, card.res_model, card.domain);
    }

    openSupplier(supplier) {
        this.openList(supplier.name, "dock.claim", [
            ["partner_id", "=", supplier.id],
            ["state", "in", ["approved", "settled"]],
        ]);
    }

    openList(name, resModel, domain) {
        if (resModel === "account.move.line") {
            return this.action.doAction("dock_claim.action_dock_claim_open_payments_to_check");
        }
        const views = [[false, "list"]];
        if (resModel === "dock.claim") {
            views.push([false, "form"]);
        } else if (resModel === "dock.claim.supplier.report") {
            views.unshift([false, "pivot"]);
        }
        return this.action.doAction({ type: "ir.actions.act_window", name, res_model: resModel, domain, views });
    }

    openClaim(claim) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "dock.claim",
            res_id: claim.id,
            views: [[false, "form"]],
        });
    }
}

registry.category("actions").add("dock_claim.overview", DockClaimOverview);
