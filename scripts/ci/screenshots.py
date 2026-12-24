"""Walk through the demo as every role in a real browser and keep pictures, the claim notice and a silent film.

The walk follows docs/demo-script.md. Any uncaught browser error or missing element stops it, so an outdated picture
cannot go unnoticed.
"""

import contextlib
import os
import pathlib

from playwright.sync_api import expect, sync_playwright

BASE = os.environ["BASE_URL"]
MEDIA = pathlib.Path(os.environ["MEDIA"])
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
CAPTION = """text => {
    const bar = document.createElement("div");
    bar.id = "film-caption";
    bar.textContent = text;
    bar.style.cssText = "position:fixed;bottom:0;left:0;right:0;z-index:99999;padding:10px 20px;background:#0f172a;"
        + "color:white;font:16px sans-serif;pointer-events:none";
    document.body.append(bar);
}"""


class Walk:
    def __init__(self, browser):
        self.browser = browser
        self.sessions = {}
        self.errors = []
        self.parts = 0

    def _new_page(self, viewport, **options):
        context = self.browser.new_context(viewport=viewport, base_url=BASE, **options)
        page = context.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        return context, page

    def _login(self, login):
        if login not in self.sessions:
            context, page = self._new_page(DESKTOP)
            page.goto("/web/login")
            page.fill("input[name=login]", login)
            page.fill("input[name=password]", os.environ["DEMO_PASSWORD"])
            page.click("button[type=submit]")
            page.wait_for_selector(".o_web_client")
            self.sessions[login] = context.storage_state()
            context.close()
        return self.sessions[login]

    @contextlib.contextmanager
    def as_user(self, login, path, caption=None, viewport=None):
        """A page opened by ``login``. With a caption it becomes a part of the film."""
        options = {"storage_state": self._login(login)}
        if viewport == PHONE:
            options |= {"has_touch": True, "is_mobile": True, "device_scale_factor": 2}
        if caption:
            options |= {"record_video_dir": MEDIA / "raw", "record_video_size": DESKTOP}
        context, page = self._new_page(viewport or DESKTOP, **options)
        page.goto(path)
        settle(page)
        if caption:
            page.evaluate(CAPTION, caption)
            pause(page)
        yield page
        if caption:
            pause(page)
        video = page.video
        context.close()
        if caption:
            self.parts += 1
            video.save_as(MEDIA / f"film-{self.parts}.webm")
            video.delete()


def settle(page):
    page.wait_for_load_state("networkidle")
    expect(page.locator(".o_loading_indicator")).to_have_count(0)
    page.wait_for_timeout(400)


def pause(page):
    page.wait_for_timeout(1500)


def click(page, selector):
    page.locator(selector).first.click()
    settle(page)
    page.wait_for_timeout(500)


def shot(page, name):
    # The caption belongs to the film. A picture shows the product as it is.
    page.screenshot(path=MEDIA / f"{name}.png", style="#film-caption { display: none }")
    print(f"{name}.png")


def add_line(page, product, problem, quantity, note):
    click(page, ".o_field_widget[name=line_ids] .o_field_x2many_list_row_add a")
    row = ".o_field_widget[name=line_ids] .o_selected_row"
    page.locator(f"{row} [name=purchase_line_id] input").press_sequentially(product, delay=40)
    click(page, f".o-autocomplete--dropdown-item:has-text('{product}')")
    set_problem(page, row, problem)
    page.locator(f"{row} [name=quantity] input").fill(str(quantity))
    page.locator(f"{row} [name=note] input").fill(note)
    settle(page)


def set_problem(page, row, problem):
    click(page, f"{row} [name=kind]")
    field = page.locator(f"{row} [name=kind] select")
    if field.count():
        field.select_option(label=problem)
    else:
        click(page, f".o_select_menu_item:has-text('{problem}')")


def main(walk):
    with walk.as_user("approver", "/odoo/dockclaim", "Buyer: goods were billed but never arrived") as page:
        shot(page, "overview")
        click(page, ".o_dock_claim_card[data-card=exposure]")
        shot(page, "unclaimed-shortages")

    with walk.as_user("clerk", "/odoo/unclaimed-shortages", "Dock clerk: raises the claim, sees no amounts") as page:
        click(page, ".o_data_row:has-text('DB-4471') .o_list_record_selector input")
        click(page, ".o_control_panel button:has-text('Create Claims')")
        add_line(page, "Ball bearing", "Damaged", 5, "Box 7 crushed, rings bent")
        click(page, "button[name=action_submit]")
        expect(page.locator(".o_statusbar_status .o_arrow_button_current")).to_have_text("To Approve")
        claim_id = page.url.rstrip("/").rsplit("/", 1)[-1]
        shot(page, "clerk-claim")
    with walk.as_user("clerk", "/odoo/dockclaim") as page:
        shot(page, "clerk-overview")

    bills = "/odoo/action-account.action_move_in_invoice_type"
    with walk.as_user("accountant", bills, "Accountant: cannot pay the disputed part") as page:
        click(page, ".o_data_row:has-text('INV-DB-4471') td[name=invoice_partner_display_name]")
        shot(page, "disputed-bill")
        click(page, ".o_form_statusbar button:has-text('Pay')")
        click(page, ".o_dialog button[name=action_create_payments]")
        expect(page.locator(".o_dialog").last).to_contain_text("under an open supplier claim")
        shot(page, "payment-hold")

    with walk.as_user(
        "approver", "/odoo/supplier-claims?view_type=list", "Buyer: an approval the server refuses"
    ) as page:
        click(page, ".o_data_row:has-text('KP-0356') td[name=partner_id]")
        click(page, "button[name=action_approve]")
        expect(page.locator(".o_dialog .modal-body")).to_contain_text("only 0 are")
        shot(page, "blocked-approval")

    claim_path = f"/odoo/supplier-claims/{claim_id}"
    with walk.as_user("approver", claim_path, "Buyer: approves, Odoo creates return and credit note") as page:
        click(page, "button[name=action_approve]")
        expect(page.locator(".o_statusbar_status .o_arrow_button_current")).to_have_text("Approved")
        shot(page, "approved-claim")
        click(page, "button[name=action_open_returns]")
        shot(page, "return-transfer")

    with walk.as_user("accountant", claim_path, "Accountant: finds a native vendor credit note") as page:
        click(page, "button[name=action_open_credit_notes]")
        expect(page.locator(".o_last_breadcrumb_item").first).to_contain_text("Credit Note")
        shot(page, "vendor-credit-note")
        response = page.request.get(f"/report/pdf/dock_claim.report_claim_notice/{claim_id}")
        assert response.ok, response.status
        assert response.headers["content-type"] == "application/pdf"
        (MEDIA / "sample-claim-notice.pdf").write_bytes(response.body())

    with walk.as_user("approver", "/odoo/dockclaim", viewport=PHONE) as page:
        shot(page, "phone-overview")


MEDIA.mkdir(exist_ok=True)
with sync_playwright() as playwright:
    chromium = playwright.chromium.launch(args=["--no-sandbox"])
    current = Walk(chromium)
    main(current)
    chromium.close()
(MEDIA / "raw").rmdir()
if current.errors:
    raise SystemExit("Browser errors:\n" + "\n".join(current.errors))
