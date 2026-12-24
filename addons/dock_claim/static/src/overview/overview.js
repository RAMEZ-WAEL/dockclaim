import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { formatMonetary } from "@web/views/fields/formatters";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

export class DockClaimOverview extends Component {
    static template = "dock_claim.Overview";
    static components = { Layout };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ data: null });
        onWillStart(() => this.load());
    }

    async load() {
        this.state.data = await this.orm.call("dock.claim", "get_overview", []);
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

    formatRate(rate) {
        return _t("%s%% of claimed value", Math.round(rate * 100));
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
        const views = [[false, "list"]];
        if (resModel === "dock.claim") {
            views.push([false, "form"]);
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
