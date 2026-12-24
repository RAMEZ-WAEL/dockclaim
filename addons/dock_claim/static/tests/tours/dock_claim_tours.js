import { registry } from "@web/core/registry";

const tours = registry.category("web_tour.tours");

const state = (label) => ({
    content: `The claim is ${label}`,
    trigger: `.o_statusbar_status .o_arrow_button_current:contains("${label}")`,
});

/** Starts on a validated receipt that is ten units short. */
tours.add("dock_claim_clerk_raises_claim", {
    steps: () => [
        {
            content: "Raise a claim from the receipt",
            trigger: "button[name=action_create_dock_claim]",
            run: "click",
        },
        {
            content: "The missing quantity is filled in",
            trigger: ".o_field_widget[name=line_ids] .o_data_row td[name=quantity]:contains('10.00')",
        },
        {
            content: "Dock clerks see no amounts",
            trigger: ".o_form_view:not(:has(.o_field_widget[name=amount_total]))",
        },
        {
            content: "Edit the quantity",
            trigger: ".o_field_widget[name=line_ids] .o_data_row td[name=quantity]",
            run: "click",
        },
        {
            content: "Claim more than is missing",
            trigger: ".o_field_widget[name=line_ids] .o_field_widget[name=quantity] input",
            run: "edit 11",
        },
        { content: "Submit it", trigger: "button[name=action_submit]", run: "click" },
        {
            content: "The server refuses and explains the numbers",
            trigger: ".o_dialog .modal-body:contains('11 units are claimed as missing, but only 10 are')",
        },
        { content: "Close the message", trigger: ".o_dialog button:contains('Close')", run: "click" },
        {
            content: "Edit the quantity again",
            trigger: "body:not(:has(.o_dialog)) .o_field_widget[name=line_ids] .o_data_row td[name=quantity]",
            run: "click",
        },
        {
            content: "Claim what is missing",
            trigger: ".o_field_widget[name=line_ids] .o_field_widget[name=quantity] input",
            run: "edit 10",
        },
        { content: "Submit it", trigger: "button[name=action_submit]", run: "click" },
        state("To Approve"),
        {
            content: "A dock clerk cannot approve",
            trigger: ".o_form_statusbar:not(:has(button[name=action_approve]))",
        },
    ],
});

/** Starts on the overview with one submitted claim. */
tours.add("dock_claim_approver_approves", {
    steps: () => [
        {
            content: "Open the claims waiting for a decision",
            trigger: ".o_dock_claim_card[data-card=to_approve]:contains('1')",
            run: "click",
        },
        { content: "Open the claim", trigger: ".o_list_view .o_data_row td[name=partner_id]", run: "click" },
        state("To Approve"),
        { content: "Approve", trigger: "button[name=action_approve]", run: "click" },
        state("Approved"),
        {
            content: "Open the generated credit note",
            trigger: "button[name=action_open_credit_notes]",
            run: "click",
        },
        {
            content: "It is a native draft vendor credit note",
            trigger: ".o_form_view .o_last_breadcrumb_item:contains('Draft Vendor Credit Note')",
        },
    ],
});

/** Starts on the shortages list with one unclaimed shortage. */
tours.add("dock_claim_approver_accepts_loss", {
    steps: () => [
        { content: "Select the shortage", trigger: ".o_data_row .o_list_record_selector input", run: "click" },
        {
            content: "Accept the loss",
            trigger: ".o_control_panel button:contains('Accept Loss')",
            run: "click",
        },
        {
            content: "Say why",
            trigger: ".o_dialog .o_field_widget[name=reason] textarea",
            run: "edit Supplier refused, delivery note was signed.",
        },
        {
            content: "Confirm",
            trigger: ".o_dialog button[name=action_confirm]",
            run: "click",
        },
        {
            content: "The list is empty and explains itself",
            trigger: ".o_view_nocontent:contains('Nothing is billed and missing')",
        },
    ],
});

/** Starts on the overview address, typed in by a user without a claim role. */
tours.add("dock_claim_employee_is_denied", {
    steps: () => [
        {
            content: "The server denies the figures",
            trigger: ".o_dialog .modal-body:contains('not allowed to access')",
        },
        { content: "Close the message", trigger: ".o_dialog button:contains('Close')", run: "click" },
        { content: "Open the app menu", trigger: ".o_navbar_apps_menu button", run: "click" },
        {
            content: "DockClaim is not offered",
            trigger: ".o-dropdown--menu:not(:contains('DockClaim'))",
        },
    ],
});

/** Runs in a 390 pixel wide window. */
tours.add("dock_claim_phone", {
    steps: () => [
        {
            content: "Nothing overflows the screen",
            trigger: ".o_dock_claim_overview .o_dock_claim_card",
            run() {
                const page = document.scrollingElement;
                if (page.scrollWidth > window.innerWidth) {
                    throw new Error(`The page is ${page.scrollWidth} px wide on a ${window.innerWidth} px screen`);
                }
            },
        },
        {
            content: "Open the claims waiting for a decision",
            trigger: ".o_dock_claim_card[data-card=to_approve]",
            run: "click",
        },
        {
            content: "Open the claim",
            trigger: ".o_kanban_record:contains('Harbor Fasteners'), .o_data_row td[name=partner_id]",
            run: "click",
        },
        {
            content: "The claim is readable",
            trigger: ".o_form_view .o_field_widget[name=line_ids]:contains('Hex bolt')",
        },
    ],
});
