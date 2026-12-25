"""Walk through the demo as every role in a real browser and keep pictures, the claim notice and a silent film.

The walk makes the clicks of docs/demo-script.md, so taking the pictures also rehearses the demo. Any uncaught browser
error or missing element stops it, so an outdated picture or script cannot go unnoticed.
"""

import contextlib
import os
import pathlib
import re
import time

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
        self.waiting = {}
        page.on("request", lambda request: self.waiting.update({request: time.monotonic()}))
        for event in ("requestfinished", "requestfailed"):
            page.on(event, lambda request: self.waiting.pop(request, None))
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

    def explain(self):
        """What the last page was waiting for, and whether the whole machine was busy."""
        for request, since in self.waiting.items():
            print(f"waiting for {time.monotonic() - since:.0f}s: {request.method} {request.url}")
        for resource in ("cpu", "io", "memory"):
            pressure = pathlib.Path("/proc/pressure") / resource
            if pressure.exists():
                print(f"{resource} pressure: {pressure.read_text().splitlines()[0]}")

    @contextlib.contextmanager
    def as_user(self, login, path, caption=None, viewport=None):
        """A page opened by ``login``. With a caption it becomes a part of the film."""
        options = {"storage_state": self._login(login)}
        if viewport == PHONE:
            options |= {"has_touch": True, "is_mobile": True, "device_scale_factor": 2}
        if caption:
            options |= {"record_video_dir": "/tmp/film", "record_video_size": DESKTOP}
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


def menu(page, *names):
    for name in names:
        click(page, f".o_menu_sections :text-is('{name}'), .o-dropdown--menu .o-dropdown-item:text-is('{name}')")


def open_app(page, name):
    click(page, ".o_navbar_apps_menu button")
    click(page, f".o_app:has-text('{name}')")


def open_claim(page, reference):
    menu(page, "Claims")
    click(page, ".o_switch_view.o_list")
    click(page, f".o_data_row:has-text('{reference}') td[name=partner_id]")


def expect_status(page, name):
    expect(page.locator(".o_statusbar_status .o_arrow_button_current")).to_have_text(name)


def shot(page, name):
    # Away from every element, so that no tooltip covers the screen.
    page.mouse.move(1, page.viewport_size["height"] - 1)
    page.wait_for_timeout(300)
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


def dispute(walk):
    """Steps 1 to 4: raise the claim, then try to pay the bill and to approve a wrong claim. Returns the claim id."""
    with walk.as_user("approver", "/odoo/dockclaim", "Buyer: goods were billed but never arrived") as page:
        shot(page, "overview")
        click(page, ".o_dock_claim_card[data-card=exposure]")
        shot(page, "unclaimed-shortages")

    with walk.as_user("clerk", "/odoo/dockclaim", "Dock clerk: raises the claim, sees no amounts") as page:
        menu(page, "Unclaimed Shortages")
        click(page, ".o_data_row:has-text('DB-4471') .o_list_record_selector input")
        click(page, ".o_control_panel button:has-text('Create Claims')")
        add_line(page, "Ball bearing", "Damaged", 5, "Box 7 crushed, rings bent")
        click(page, "button[name=action_submit]")
        expect_status(page, "To Approve")
        claim_id = page.url.rstrip("/").rsplit("/", 1)[-1]
        shot(page, "clerk-claim")
    with walk.as_user("clerk", "/odoo/dockclaim") as page:
        shot(page, "clerk-overview")

    with walk.as_user("accountant", "/odoo", "Accountant: cannot pay the disputed part") as page:
        open_app(page, "Invoicing")
        menu(page, "Vendors", "Bills")
        click(page, ".o_data_row:has-text('INV-DB-4471') td[name=invoice_partner_display_name]")
        shot(page, "disputed-bill")
        click(page, ".o_form_statusbar button:has-text('Pay')")
        amount = page.locator(".o_dialog .o_field_widget[name=amount] input")
        expect(amount).to_have_value(re.compile(r"2,040\.00"))
        expect(page.locator(".o_dialog .alert")).to_contain_text("not payable yet")
        shot(page, "payment-proposal")
        pause(page)
        amount.fill("2400")
        amount.press("Tab")
        settle(page)
        click(page, ".o_dialog button[name=action_create_payments]")
        expect(page.locator(".o_dialog").last).to_contain_text("under an open supplier claim")
        shot(page, "payment-hold")

    with walk.as_user("approver", "/odoo/dockclaim", "Buyer: an approval the server refuses") as page:
        open_claim(page, "KP-0356")
        click(page, "button[name=action_approve]")
        expect(page.locator(".o_dialog .modal-body")).to_contain_text("only 0 are")
        shot(page, "blocked-approval")
    return claim_id


def settle_claim(walk, claim_id):
    """Steps 5 to 8: approve, post, ship, and be refused without a role."""
    with walk.as_user("approver", "/odoo/dockclaim", "Buyer: approves, Odoo creates return and credit note") as page:
        open_claim(page, "DB-4471")
        click(page, "button[name=action_approve]")
        expect_status(page, "Approved")
        shot(page, "approved-claim")
        click(page, "button[name=action_open_returns]")
        shot(page, "return-transfer")

    with walk.as_user("accountant", "/odoo/dockclaim", "Accountant: posts a native vendor credit note") as page:
        open_claim(page, "DB-4471")
        click(page, "button[name=action_open_credit_notes]")
        expect(page.locator(".o_last_breadcrumb_item").first).to_contain_text("Credit Note")
        shot(page, "vendor-credit-note")
        save_report(page, "sample-claim-notice", "report_claim_notice", claim_id)
        click(page, "button[name=action_post]")
        expect_status(page, "Posted")

    with walk.as_user("clerk", "/odoo/dockclaim", "Dock clerk: ships the damaged goods, the claim settles") as page:
        open_claim(page, "DB-4471")
        click(page, "button[name=action_open_returns]")
        click(page, "button[name=button_validate]")
        expect_status(page, "Done")
        click(page, ".breadcrumb-item:has-text('DCL/') a")
        expect_status(page, "Settled")
        shot(page, "settled-claim")

    with walk.as_user("employee", "/odoo/dockclaim") as page:
        shot(page, "employee-refused")

    with walk.as_user("approver", "/odoo/dockclaim", viewport=PHONE) as page:
        shot(page, "phone-overview")


def tour(walk):
    """Screens outside the three-minute script: replacement goods, serial numbers, evidence, payments and reports."""
    with walk.as_user("approver", "/odoo/dockclaim") as page:
        open_claim(page, "OE-7802")
        page.locator(".o_field_widget[name=evidence_ids]").scroll_into_view_if_needed()
        shot(page, "claim-with-photo")
    with walk.as_user("approver", "/odoo/dockclaim") as page:
        open_claim(page, "KP-0349")
        expect(page.locator("button[name=action_open_replacements]")).to_be_visible()
        shot(page, "replacement-claim")
    with walk.as_user("approver", "/odoo/dockclaim") as page:
        open_claim(page, "OE-7795")
        expect(page.locator(".o_field_widget[name=line_ids]")).to_contain_text("SCN-26-0414")
        shot(page, "serial-numbers")
    with walk.as_user("approver", "/odoo/supplier-discrepancies") as page:
        shot(page, "supplier-discrepancies")
    with walk.as_user("accountant", "/odoo/dockclaim") as page:
        shot(page, "accountant-overview")
        click(page, ".o_dock_claim_card[data-card=payments]")
        click(page, ".o_data_row td[name=partner_id]")
        expect(page.locator(".alert-warning")).to_contain_text("settles no bill")
        shot(page, "payment-to-check")
        for name, report, record in (
            ("sample-claim-settlement", "report_claim_settlement", 14),
            ("sample-exposure", "report_exposure", 1),
        ):
            save_report(page, name, report, record)


def save_report(page, name, report, record):
    response = page.request.get(f"/report/pdf/dock_claim.{report}/{record}")
    assert response.ok, response.status
    assert response.headers["content-type"] == "application/pdf"
    (MEDIA / f"{name}.pdf").write_bytes(response.body())
    print(f"{name}.pdf")


MEDIA.mkdir(exist_ok=True)
with sync_playwright() as playwright:
    chromium = playwright.chromium.launch(args=["--no-sandbox"])
    current = Walk(chromium)
    try:
        settle_claim(current, dispute(current))
        tour(current)
    except Exception:
        current.explain()
        raise
    chromium.close()
if current.errors:
    raise SystemExit("Browser errors:\n" + "\n".join(current.errors))
