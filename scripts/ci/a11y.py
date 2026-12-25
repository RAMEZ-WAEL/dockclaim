"""Scan the screens of the addon with axe-core as every role, on desktop and phone, and use the overview by keyboard.

A page of Odoo holds elements of three owners, and only the first one can fail this check:

  dockclaim  inside an element with the class prefix ``o_dock_claim``, or in the content of a DockClaim view and not
             found on Odoo's own screens
  odoo       in the content of a view, but the same finding exists on a native purchase or inventory screen, or it is
             inside the chatter or the pivot table, whose markup no addon controls
  webclient  the navigation bar, the search bar and everything else around the view
"""

import json
import os
import pathlib
import sys

from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

BASE = os.environ["BASE_URL"]
ARTIFACTS = pathlib.Path("/artifacts/a11y")
SIZES = {"desktop": {"width": 1366, "height": 768}, "phone": {"width": 390, "height": 844}}
ROLES = ["approver", "clerk", "accountant"]
MONEY = ["approver", "accountant"]
# On a phone Odoo shows cards instead of a list.
RECORD = ".o_data_row td.o_data_cell, .o_kanban_record:not(.o_kanban_ghost)"
VIEW = ".o_list_view, .o_kanban_view, .o_form_view, .o_pivot_view, .o_graph_view"
# Everything on the overview that opens records.
CARDS = ".o_dock_claim_overview :is([data-card], [data-part], [data-bucket])"
# Name: address, the elements to click before the scan, the roles that may open it. Add a screen here to scan it.
SCREENS = {
    "overview": ("/odoo/dockclaim", [], ROLES),
    "claims kanban": ("/odoo/supplier-claims", [], ROLES),
    "claims list": ("/odoo/supplier-claims?view_type=list", [], ROLES),
    "claim form": ("/odoo/supplier-claims?view_type=list", [RECORD], ROLES),
    "unclaimed shortages": ("/odoo/unclaimed-shortages", [], ROLES),
    "accepted losses": ("/odoo/accepted-losses", [], ROLES),
    "supplier discrepancies": ("/odoo/supplier-discrepancies", [], MONEY),
    "payments to check": ("/odoo/dockclaim", ["[data-card=payments]"], ["accountant"]),
}
# What stock Odoo views look like to axe, to tell its findings from ours.
NATIVE = {
    "purchase orders list": ("/odoo/purchase-orders?view_type=list", []),
    "purchase order form": ("/odoo/purchase-orders?view_type=list", [RECORD]),
    "purchase orders kanban": ("/odoo/purchase-orders?view_type=kanban", []),
    "transfers list": ("/odoo/action-stock.action_picking_tree_all?view_type=list", []),
    "transfers kanban": ("/odoo/action-stock.action_picking_tree_all?view_type=kanban", []),
}
AXE_OPTIONS = {"runOnly": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]}
FAILING = ("serious", "critical")
OWNER = """selector => {
    const element = document.querySelector(selector);
    if (element?.closest("[class*=o_dock_claim]")) return "dockclaim";
    if (element?.closest(".o-mail-Chatter, .o_pivot")) return "odoo";
    return element?.closest(".o_content") && !element.closest(".o_control_panel") ? "view" : "webclient";
}"""
IDENTITY = """selector => {
    const element = document.querySelector(selector);
    if (!element) return selector;
    const names = [...element.classList].filter((name) => /^(o_|oe_|fa$)/.test(name) && !/_\\d+$/.test(name));
    return element.tagName.toLowerCase() + names.sort().map((name) => "." + name).join("");
}"""


def settle(page):
    page.wait_for_load_state("networkidle")
    page.wait_for_function("!document.querySelector('.o_loading_indicator')")
    page.wait_for_timeout(300)


def open_screen(page, address, clicks):
    page.goto(address)
    page.wait_for_selector(".o_action_manager > *")
    settle(page)
    for selector in clicks:
        page.locator(selector).first.click()
        page.wait_for_selector(VIEW)
        settle(page)


def signature(page, rule, node, selector):
    """The same for two elements that fail for the same reason, whatever screen they are on."""
    if rule == "color-contrast":
        data = node["any"][0]["data"]
        return f"{rule} {data.get('fgColor')} on {data.get('bgColor')}"
    return f"{rule} {page.evaluate(IDENTITY, selector)}"


def scan(page):
    """Violations of the open page, one entry per element."""
    response = Axe().run(page, options=AXE_OPTIONS).response
    found = []
    for violation in response["violations"]:
        for node in violation["nodes"]:
            selector = node["target"][-1]
            selector = selector if isinstance(selector, str) else selector[-1]
            found.append(
                {
                    "rule": violation["id"],
                    "impact": node["impact"] or violation["impact"],
                    "help": violation["help"],
                    "selector": selector,
                    "html": node["html"][:200],
                    "owner": page.evaluate(OWNER, selector),
                    "signature": signature(page, violation["id"], node, selector),
                    "summary": node["failureSummary"].replace("\n", " ")[:300],
                }
            )
    return found


def check_keyboard(page):
    """Reach every card of the overview with the Tab key and open it with Enter. Returns the problems."""
    overview = SCREENS["overview"][0]
    open_screen(page, overview, [])
    name = "Object.values({name}.dataset)[0]"
    cards = page.locator(CARDS).evaluate_all(f"cards => cards.map((card) => {name.format(name='card')})")
    if not cards:
        return ["the overview has no cards"]
    problems = []
    for card in cards:
        open_screen(page, overview, [])
        for _step in range(80):
            page.keyboard.press("Tab")
            if page.evaluate(name.format(name="document.activeElement")) == card:
                break
        else:
            problems.append(f"card '{card}' cannot be reached with Tab")
            continue
        visible = "getComputedStyle(document.activeElement)"
        if page.evaluate(f"{visible}.outlineStyle === 'none' && {visible}.boxShadow === 'none'"):
            problems.append(f"card '{card}' shows no focus")
        page.keyboard.press("Enter")
        try:
            page.wait_for_selector(VIEW, timeout=10_000)
        except PlaywrightError as error:
            problems.append(f"card '{card}' does not open with Enter: {str(error).splitlines()[0]}")
    print(f"  {len(cards)} cards: {', '.join(cards)}")
    return problems


def login(browser, name):
    context = browser.new_context(base_url=BASE)
    page = context.new_page()
    page.goto("/web/login")
    page.fill("input[name=login]", name)
    page.fill("input[name=password]", os.environ["DEMO_PASSWORD"])
    page.click("button[type=submit]")
    page.wait_for_selector(".o_web_client")
    state = context.storage_state()
    context.close()
    return state


def new_page(browser, session, size):
    phone = {"has_touch": True, "is_mobile": True} if size == "phone" else {}
    context = browser.new_context(viewport=SIZES[size], base_url=BASE, storage_state=session, **phone)
    return context, context.new_page()


def scan_all(browser, sessions):
    """``(findings, problems)`` of all screens, with every finding assigned to its owner."""
    findings, native, problems = [], {size: set() for size in SIZES}, []
    for role in ROLES:
        for size in SIZES:
            context, page = new_page(browser, sessions[role], size)
            for name, (address, clicks) in (NATIVE if role == ROLES[0] else {}).items():
                open_screen(page, address, clicks)
                native[size] |= {finding["signature"] for finding in scan(page)}
                print(f"  native: {name}, {size}")
            for name, (address, clicks, roles) in SCREENS.items():
                if role not in roles:
                    continue
                open_screen(page, address, clicks)
                if page.locator(".o_dialog, .o_error_dialog").count():
                    problems.append(f"{name}, {role}, {size}: a dialog covers the screen")
                page.screenshot(path=ARTIFACTS / f"{name.replace(' ', '-')}-{role}-{size}.png")
                found = scan(page)
                findings += [{"screen": name, "role": role, "size": size, **finding} for finding in found]
                print(f"  {name}, {role}, {size}: {len(found)} elements with a finding", flush=True)
            context.close()
    for finding in findings:
        if finding["owner"] == "view":
            finding["owner"] = "odoo" if finding["signature"] in native[finding["size"]] else "dockclaim"
    return findings, problems


def report(findings):
    """One paragraph per distinct finding, with all the places it occurs."""
    lines = []
    for owner in ("dockclaim", "odoo", "webclient"):
        groups = {}
        for finding in findings:
            if finding["owner"] == owner:
                groups.setdefault((finding["impact"], finding["signature"]), []).append(finding)
        lines.append(f"{owner}: {len(groups)} distinct findings")
        for (impact, distinct), group in sorted(groups.items()):
            lines.append(f"  [{impact}] {distinct}: {group[0]['help']} ({len(group)} times)")
            if owner == "dockclaim":
                screens = {f"{finding['screen']} ({finding['size']})" for finding in group}
                lines.append(f"      on: {', '.join(sorted(screens))}")
                lines.append(f"      selector: {group[0]['selector']}")
                lines.append(f"      html: {group[0]['html']}")
                lines.append(f"      {group[0]['summary']}")
    return "\n".join(lines)


def main():
    ARTIFACTS.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(args=["--no-sandbox"])
        sessions = {role: login(browser, role) for role in ROLES}
        findings, problems = scan_all(browser, sessions)
        for role in ROLES:
            print(f"Keyboard, {role}")
            context, page = new_page(browser, sessions[role], "desktop")
            problems += [f"keyboard, {role}: {problem}" for problem in check_keyboard(page)]
            context.close()
        browser.close()
    (ARTIFACTS / "a11y.json").write_text(json.dumps(findings, indent=1) + "\n")
    text = report(findings)
    (ARTIFACTS / "a11y.txt").write_text(text + "\n")
    print("\n" + text)
    failing = [finding for finding in findings if finding["owner"] == "dockclaim" and finding["impact"] in FAILING]
    if failing:
        problems.append(f"{len(failing)} elements of DockClaim have a serious or critical violation")
    sys.exit("FAIL\n" + "\n".join(problems) if problems else print("PASS"))


main()
