"""Synthetic demo data for DockClaim. Run by ``make demo`` through ``odoo shell``.

Every document goes through the native buttons, and every claim step runs as the user of the matching role, so the demo
history is made of real workflow transitions. All names are invented.

Safe to run again: each scenario is stored under an external id and skipped when it already exists, so nothing you
changed in the demo is overwritten.
"""

import base64
import io
import os
from contextlib import contextmanager
from datetime import datetime, time, timedelta

from freezegun import freeze_time
from odoo import Command
from PIL import Image, ImageDraw, ImageFont

MODULE = "dock_claim_demo"
TODAY = datetime.now().date()


def ref(key):
    return env.ref(f"{MODULE}.{key}", raise_if_not_found=False)


def remember(key, record):
    env["ir.model.data"].create(
        {"module": MODULE, "name": key, "model": record._name, "res_id": record.id, "noupdate": True}
    )
    return record


def once(key, create):
    return ref(key) or remember(key, create())


@contextmanager
def at(days_ago, hour=10):
    """Run a block as if it were one user request, ``days_ago`` days ago."""
    with freeze_time(datetime.combine(TODAY - timedelta(days=days_ago), time(hour)), tick=True):
        yield
        # What a request does before its commit. Without it the chatter would not log the status changes.
        env.flush_all()
        env.cr.precommit.run()


# ----------------------------------------------------------------------
# Companies, users, master data
# ----------------------------------------------------------------------


def draw_logo(text, color):
    image = Image.new("RGBA", (640, 160), (255, 255, 255, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 20, 120, 140), radius=24, fill=color)
    draw.polygon([(30, 100), (60, 48), (90, 100)], fill="white")
    draw.text((145, 48), text, fill=color, font=ImageFont.load_default(size=56))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue())


def draw_photo(caption):
    """A drawn crate with a broken corner. Obviously not a photograph, and it says so."""
    image = Image.new("RGB", (1200, 800), "#cbd5e1")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 620, 1200, 800), fill="#94a3b8")
    draw.rectangle((280, 220, 920, 660), fill="#b98b52", outline="#7c5a30", width=8)
    for y in (330, 440, 550):
        draw.line((280, y, 920, y), fill="#7c5a30", width=5)
    draw.polygon([(920, 220), (920, 420), (840, 350), (790, 300), (700, 220)], fill="#334155")
    draw.line([(700, 220), (735, 290), (790, 300), (810, 365), (870, 380), (920, 440)], fill="#7f1d1d", width=8)
    draw.text((40, 30), caption, fill="#0f172a", font=ImageFont.load_default(size=40))
    draw.text((40, 740), "Drawn for the demo, not a real photo", fill="#0f172a", font=ImageFont.load_default(size=28))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def configure_company(company, name, logo_text, color, currency, street, city, country):
    currency.active = True
    company.write(
        {
            "name": name,
            "logo": draw_logo(logo_text, color),
            "primary_color": color,
            "secondary_color": "#475569",
            "street": street,
            "city": city,
            "country_id": country.id,
            "email": "claims@" + name.split()[0].lower() + ".example",
            "phone": "+1 555 0100",
            "external_report_layout_id": env.ref("web.external_layout_standard").id,
        }
    )
    env["account.chart.template"].try_loading("generic_coa", company=company, install_demo=False)
    company.currency_id = currency
    return company


def create_user(name, login, groups, companies):
    return (
        env["res.users"]
        .with_context(no_reset_password=True)
        .create(
            {
                "name": name,
                "login": login,
                "email": f"{login}@demo.example",
                "password": os.environ["DEMO_PASSWORD"],
                "company_id": companies[0].id,
                "company_ids": [Command.set(companies.ids)],
                "group_ids": [Command.set([env.ref(group).id for group in groups])],
                "notification_type": "inbox",
            }
        )
    )


def prepare_environment(env):
    """Nothing in the demo may contact the outside world."""
    env["ir.cron"].with_context(active_test=False).search([]).filtered(
        lambda cron: any(word in (cron.code or "") for word in ("publisher_warranty", "update_notification", "iap"))
    ).active = False
    env["ir.mail_server"].search([]).active = False
    env.ref("base.user_admin").password = os.environ["DEMO_PASSWORD"]


# ----------------------------------------------------------------------
# Purchase flow
# ----------------------------------------------------------------------


class Flow:
    def __init__(self, env, company, supplier, clerk, approver, accountant):
        self.env = env(context={**env.context, "allowed_company_ids": [company.id]})
        self.company = company
        self.supplier = supplier
        self.clerk, self.approver, self.accountant = clerk, approver, accountant

    def as_user(self, user, records):
        return records.with_user(user).with_context(allowed_company_ids=[self.company.id])

    def purchase(self, lines, received_days_ago, received, reference, billed=None, serials=()):
        """Order, receive and bill. ``lines``: ``[(product, quantity, price)]``; ``received``: quantity by product."""
        with at(received_days_ago + 8):
            order = self.env["purchase.order"].create(
                {
                    "partner_id": self.supplier.id,
                    "company_id": self.company.id,
                    "partner_ref": reference,
                    "user_id": self.approver.id,
                    "order_line": [
                        Command.create({"product_id": product.id, "product_qty": quantity, "price_unit": price})
                        for product, quantity, price in lines
                    ],
                }
            )
            order.button_confirm()
        with at(received_days_ago, 9):
            receipt = order.picking_ids
            for move in receipt.move_ids:
                move.quantity = received.get(move.product_id, move.product_uom_qty)
                if move.product_id.tracking == "serial":
                    for line, serial in zip(move.move_line_ids, serials, strict=True):
                        line.lot_name = serial
                move.picked = True
            receipt.with_context(skip_backorder=True, picking_ids_not_to_backorder=receipt.ids).button_validate()
        with at(received_days_ago, 11):
            action = order.action_create_invoice()
            bill = self.env["account.move"].browse(action["res_id"])
            for line in bill.invoice_line_ids:
                line.quantity = (billed or {}).get(line.product_id, line.purchase_line_id.product_qty)
            bill.write({"invoice_date": TODAY - timedelta(days=received_days_ago), "ref": f"INV-{reference}"})
            bill.action_post()
        return order, receipt, bill

    def pay(self, days_ago, bill=None, amount=0.0, memo=""):
        """Pay one bill in full, or send money that names no bill."""
        with at(days_ago, 12):
            if bill:
                self.as_user(self.accountant, self.env["account.payment.register"]).with_context(
                    active_model="account.move", active_ids=bill.ids
                ).create({}).action_create_payments()
                return None
            payment = self.as_user(self.accountant, self.env["account.payment"]).create(
                {
                    "payment_type": "outbound",
                    "partner_type": "supplier",
                    "partner_id": self.supplier.id,
                    "amount": amount,
                    "memo": memo,
                }
            )
            payment.action_post()
            return payment

    def claim(self, receipt, lines, days_ago, description, **values):
        """``lines``: ``[(product, problem, quantity, observation)]``."""
        order_lines = {line.product_id: line for line in receipt.purchase_id.order_line}
        with at(days_ago, 13):
            return self.as_user(self.clerk, self.env["dock.claim"]).create(
                {
                    "picking_id": receipt.id,
                    "description": description,
                    **values,
                    "line_ids": [
                        Command.create(
                            {
                                "purchase_line_id": order_lines[product].id,
                                "kind": kind,
                                "quantity": quantity,
                                "note": note,
                            }
                        )
                        for product, kind, quantity, note in lines
                    ],
                }
            )

    def submit(self, claim, days_ago):
        with at(days_ago, 14):
            self.as_user(self.clerk, claim).action_submit()

    def approve(self, claim, days_ago, reason=None):
        with at(days_ago, 15):
            self.as_user(self.approver, claim).action_approve(reason)

    def settle(self, claim, days_ago, accepted=None):
        """Ship the return and post the credit note, for fewer units when the supplier accepted only a part."""
        with at(days_ago, 16):
            for picking in claim.return_picking_ids:
                for move in picking.move_ids:
                    move.quantity = move.product_uom_qty
                    move.picked = True
                self.as_user(self.clerk, picking).button_validate()
            for credit_note in self.as_user(self.accountant, claim).credit_note_ids:
                for line in credit_note.invoice_line_ids:
                    if accepted and line.product_id in accepted:
                        line.quantity = accepted[line.product_id]
                credit_note.action_post()


# ----------------------------------------------------------------------
# Scenarios
# ----------------------------------------------------------------------


def seed(env):
    prepare_environment(env)
    us, de = env.ref("base.us"), env.ref("base.de")
    usd, eur = env.ref("base.USD"), env.ref("base.EUR")

    north = ref("company_north")
    if not north:
        north = configure_company(
            env.ref("base.main_company"),
            "Northwind Components",
            "Northwind",
            "#0F766E",
            usd,
            "12 Dock Road",
            "Portland",
            us,
        )
        env["stock.warehouse"].search([("company_id", "=", north.id)], limit=1).name = "Portland"
        remember("company_north", north)
    south = ref("company_south")
    if not south:
        south = env["res.company"].create({"name": "Southgate Trading"})
        env.user.company_ids |= south
        configure_company(south, "Southgate Trading", "Southgate", "#B45309", eur, "4 Hafenstrasse", "Hamburg", de)
        env["stock.warehouse"].create({"name": "Hamburg", "code": "HAM", "company_id": south.id})
        env["res.currency.rate"].create(
            {"name": "2020-01-01", "rate": 0.9, "currency_id": eur.id, "company_id": north.id}
        )
        env["res.currency.rate"].create(
            {"name": "2020-01-01", "rate": 1.11, "currency_id": usd.id, "company_id": south.id}
        )
        remember("company_south", south)
    env.user.company_ids |= north | south
    env = env(context={**env.context, "allowed_company_ids": [north.id, south.id]})

    clerk = once("user_clerk", lambda: create_user("Casey Dockhand", "clerk", ["dock_claim.group_dock_clerk"], north))
    approver = once(
        "user_approver", lambda: create_user("Avery Buyer", "approver", ["dock_claim.group_claim_approver"], north)
    )
    accountant = once(
        "user_accountant",
        lambda: create_user("Morgan Ledger", "accountant", ["dock_claim.group_settlement_accountant"], north | south),
    )
    once("user_employee", lambda: create_user("Riley Officer", "employee", ["base.group_user"], north))
    south_clerk = once(
        "user_clerk_south", lambda: create_user("Sam Wharf", "clerk.south", ["dock_claim.group_dock_clerk"], south)
    )
    south_approver = once(
        "user_approver_south",
        lambda: create_user("Jordan Quay", "approver.south", ["dock_claim.group_claim_approver"], south),
    )
    if not north.dock_claim_approver_id:
        north.dock_claim_approver_id = approver
    if not south.dock_claim_approver_id:
        south.dock_claim_approver_id = south_approver

    env.ref("base.group_user")._apply_group(env.ref("stock.group_production_lot"))

    def product(key, name, code, cost, tracking="none"):
        return once(
            f"product_{key}",
            lambda: env["product.product"].create(
                {
                    "name": name,
                    "default_code": code,
                    "is_storable": True,
                    "tracking": tracking,
                    "standard_price": cost,
                    "list_price": cost * 1.6,
                    "purchase_method": "receive",
                    "supplier_taxes_id": [Command.clear()],
                    "taxes_id": [Command.clear()],
                }
            ),
        )

    bearing = product("bearing", "Ball bearing 6204", "BRG-6204", 24)
    bolt = product("bolt", "Hex bolt M8 x 40, box of 200", "BLT-M8", 18.5)
    motor = product("motor", "Conveyor motor 0.75 kW", "MTR-075", 310)
    carton = product("carton", "Shipping carton 60x40, bundle", "CTN-6040", 32)
    sensor = product("sensor", "Photoelectric sensor", "SNS-PE12", 58)
    cable = product("cable", "Control cable 4x0.75, 100 m", "CBL-475", 96)

    scanner = product("scanner", "Handheld scanner", "SCN-20", 240, tracking="serial")

    def supplier(key, name, city, country, window=0):
        def create():
            partner = env["res.partner"].create(
                {
                    "name": name,
                    "is_company": True,
                    "supplier_rank": 1,
                    "email": f"claims@{key}.example",
                    "city": city,
                    "country_id": country.id,
                }
            )
            for company in (north, south):
                partner.with_company(company).dock_claim_window_days = window
            return partner

        return once(f"supplier_{key}", create)

    harbor = supplier("harbor", "Harbor Fasteners", "Baltimore", us, window=7)
    delta = supplier("delta", "Delta Bearings", "Schweinfurt", de)
    kestrel = supplier("kestrel", "Kestrel Packaging", "Columbus", us, window=10)
    orion = supplier("orion", "Orion Electricals", "Detroit", us, window=21)

    def north_flow(partner):
        return Flow(env, north, partner, clerk, approver, accountant)

    def south_flow(partner):
        return Flow(env, south, partner, south_clerk, south_approver, accountant)

    # The order used in the walkthrough: 100 billed, 90 received, 5 of those damaged. Nobody has noticed yet.
    def walkthrough():
        return north_flow(delta).purchase([(bearing, 100, 24)], 1, {bearing: 90}, "DB-4471")[0]

    # Shortages nobody claimed yet.
    def unclaimed_bolts():
        return north_flow(harbor).purchase([(bolt, 60, 18.5), (cable, 10, 96)], 4, {bolt: 52}, "HF-2093")[0]

    def unclaimed_sensors():
        return north_flow(orion).purchase([(sensor, 40, 58)], 6, {sensor: 37}, "OE-7718")[0]

    def draft_near_deadline():
        flow = north_flow(harbor)
        _order, receipt, _bill = flow.purchase([(bolt, 80, 18.5)], 5, {bolt: 74}, "HF-2101")
        return flow.claim(
            receipt,
            [(bolt, "shortage", 6, "Pallet label says 80, counted twice")],
            4,
            "Two layers missing on pallet 3.",
        )

    def waiting_for_decision():
        flow = north_flow(orion)
        _order, receipt, _bill = flow.purchase([(motor, 12, 310), (sensor, 20, 58)], 3, {}, "OE-7802")
        claim = flow.claim(
            receipt,
            [
                (motor, "damaged", 2, "Housing cracked, serials 0817 and 0822"),
                (sensor, "wrong_item", 4, "NPN type delivered, PNP ordered"),
            ],
            2,
            "Crate arrived with a broken corner. Driver signed the damage note.",
        )
        with at(2, 13):
            upload = flow.as_user(clerk, env["ir.attachment"]).create(
                {
                    "name": "crate-OE-7802.jpg",
                    "raw": draw_photo("Crate OE-7802, Portland dock"),
                    "res_model": "dock.claim",
                    "res_id": claim.id,
                }
            )
            claim.evidence_ids = upload
        flow.submit(claim, 2)
        return claim

    # The missing cartons arrived after the claim was raised. Approving it now would claim goods we have.
    def goods_arrived_meanwhile():
        flow = north_flow(kestrel)
        order, receipt, _bill = flow.purchase([(carton, 50, 32)], 6, {carton: 40}, "KP-0356")
        claim = flow.claim(
            receipt, [(carton, "shortage", 10, "One pallet not on the truck")], 5, "Short by one pallet."
        )
        flow.submit(claim, 5)
        with at(1, 9):
            late_receipt = receipt.copy({"origin": order.name})
            late_receipt.move_ids.product_uom_qty = 10
            late_receipt.action_confirm()
            late_receipt.move_ids.write({"quantity": 10, "picked": True})
            late_receipt.button_validate()
        return claim

    def submitted_after_deadline():
        flow = north_flow(harbor)
        _order, receipt, _bill = flow.purchase([(cable, 30, 96)], 11, {cable: 28}, "HF-2077")
        claim = flow.claim(
            receipt, [(cable, "shortage", 2, "Found during cycle count")], 2, "Noticed only at the weekly cycle count."
        )
        flow.submit(claim, 2)
        return claim

    def approved_documents_open():
        flow = north_flow(delta)
        _order, receipt, _bill = flow.purchase([(bearing, 200, 23.5)], 8, {bearing: 192}, "DB-4419")
        claim = flow.claim(
            receipt,
            [(bearing, "shortage", 8, "Box 14 empty"), (bearing, "damaged", 12, "Corrosion on the outer ring")],
            7,
            "One empty box, one box with water damage.",
        )
        flow.submit(claim, 7)
        flow.approve(claim, 6)
        return claim

    # Someone cancelled the generated return by hand. The claim reports it and can repair itself.
    def return_cancelled_by_hand():
        flow = north_flow(orion)
        _order, receipt, _bill = flow.purchase([(motor, 6, 305)], 12, {}, "OE-7690")
        claim = flow.claim(receipt, [(motor, "damaged", 1, "Shaft bent")], 11, "Dropped during unloading at origin.")
        flow.submit(claim, 11)
        flow.approve(claim, 10)
        with at(3):
            flow.as_user(clerk, claim).return_picking_ids.action_cancel()
        return claim

    def settled(
        partner, lines, received, claim_lines, days_ago, reference, description, accepted=None, flow=north_flow
    ):
        def create():
            current = flow(partner)
            _order, receipt, _bill = current.purchase(lines, days_ago, received, reference)
            claim = current.claim(receipt, claim_lines, days_ago - 1, description)
            current.submit(claim, days_ago - 1)
            current.approve(claim, days_ago - 2)
            current.settle(claim, days_ago - 7, accepted)
            return claim

        return create

    # Kestrel sends new goods instead of a credit note. The damaged ones left, the new ones are on their way.
    def replacement_on_its_way():
        flow = north_flow(kestrel)
        _order, receipt, _bill = flow.purchase([(carton, 60, 32)], 9, {carton: 56}, "KP-0349")
        claim = flow.claim(
            receipt,
            [(carton, "shortage", 4, "Counted at the gate"), (carton, "damaged", 6, "Bottom layer soaked")],
            8,
            "Four bundles short, six wet.",
            resolution="replacement",
        )
        flow.submit(claim, 8)
        flow.approve(claim, 7)
        with at(5):
            for move in claim.return_picking_ids.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            flow.as_user(clerk, claim.return_picking_ids).button_validate()
        return claim

    # Two scanners of twelve are broken. Exactly these two go back, not any two from the shelf.
    def serial_numbers():
        flow = north_flow(orion)
        serials = [f"SCN-26-{number:04d}" for number in range(411, 423)]
        _order, receipt, _bill = flow.purchase([(scanner, 12, 240)], 5, {}, "OE-7795", serials=serials)
        broken = receipt.move_line_ids.lot_id.filtered(lambda lot: lot.name in ("SCN-26-0414", "SCN-26-0419"))
        claim = flow.claim(receipt, [(scanner, "damaged", 2, "Display broken")], 4, "Two units do not start.")
        claim.line_ids.lot_ids = broken
        flow.submit(claim, 4)
        flow.approve(claim, 3)
        return claim

    # The bill was paid before anybody opened the boxes. The credit note is booked, but nobody has used it yet.
    def credit_not_used():
        flow = north_flow(harbor)
        _order, receipt, bill = flow.purchase([(bolt, 100, 18.5)], 26, {bolt: 90}, "HF-2052")
        flow.pay(25, bill)
        claim = flow.claim(receipt, [(bolt, "shortage", 10, "")], 24, "Ten boxes short, found after the payment.")
        flow.submit(claim, 24)
        flow.approve(claim, 23)
        flow.settle(claim, 17)
        return claim

    # Money sent without naming a bill. It is more than what Kestrel can claim undisputedly.
    def payment_without_bill():
        return north_flow(kestrel).pay(1, amount=6500, memo="Kestrel, December account")

    # The supplier refused a shortage and the approver closed it.
    def accepted_loss():
        flow = north_flow(harbor)
        order, _receipt, _bill = flow.purchase([(cable, 24, 96)], 40, {cable: 23}, "HF-2031")
        shortage = env["dock.claim.exposure"].browse(order.order_line.id)
        with at(25):
            flow.as_user(approver, env["dock.claim.loss"])._accept(
                flow.as_user(approver, shortage), "Below the 100 dollar limit in our agreement with Harbor."
            )
        return order

    def rejected():
        flow = north_flow(kestrel)
        _order, receipt, _bill = flow.purchase([(carton, 45, 32)], 16, {carton: 42}, "KP-0341")
        claim = flow.claim(receipt, [(carton, "shortage", 3, "")], 15, "Three bundles short.")
        flow.submit(claim, 15)
        with at(14):
            flow.as_user(approver, claim).action_reject(
                "The delivery note signed at the gate already lists 42. Kestrel announced a replacement delivery."
            )
        return claim

    def withdrawn():
        flow = north_flow(delta)
        _order, receipt, _bill = flow.purchase([(bearing, 40, 24)], 20, {}, "DB-4390")
        claim = flow.claim(receipt, [(bearing, "damaged", 3, "Grease leaking")], 19, "Seals look damaged.")
        flow.submit(claim, 19)
        with at(18):
            flow.as_user(clerk, claim).action_cancel("Quality check passed: it is only preservation oil.")
        return claim

    def south_waiting():
        flow = south_flow(delta)
        _order, receipt, _bill = flow.purchase([(bearing, 60, 22)], 4, {bearing: 55}, "DB-S118")
        claim = flow.claim(
            receipt, [(bearing, "shortage", 5, "Seal of box 3 broken")], 3, "Box 3 was opened in transit."
        )
        flow.submit(claim, 3)
        return claim

    def south_unclaimed():
        return south_flow(orion).purchase([(cable, 25, 88)], 2, {cable: 21}, "OE-S042")[0]

    scenarios = {
        "walkthrough_order": walkthrough,
        "unclaimed_bolts": unclaimed_bolts,
        "unclaimed_sensors": unclaimed_sensors,
        "claim_settled_bearings": settled(
            delta,
            [(bearing, 150, 23.5)],
            {bearing: 141},
            [(bearing, "shortage", 9, "Counted at the gate")],
            62,
            "DB-4302",
            "Nine pieces short against the delivery note.",
        ),
        "claim_settled_motors": settled(
            orion,
            [(motor, 10, 305)],
            {},
            [(motor, "damaged", 2, "Terminal box broken")],
            48,
            "OE-7533",
            "Two motors damaged in transit.",
        ),
        "claim_partly_accepted": settled(
            harbor,
            [(bolt, 120, 18)],
            {bolt: 108},
            [(bolt, "shortage", 12, "")],
            35,
            "HF-2040",
            "One pallet layer missing. Harbor accepted 8 of the 12 boxes.",
            accepted={bolt: 8},
        ),
        "accepted_loss": accepted_loss,
        "claim_rejected": rejected,
        "claim_withdrawn": withdrawn,
        "claim_return_cancelled": return_cancelled_by_hand,
        "claim_documents_open": approved_documents_open,
        "claim_goods_arrived": goods_arrived_meanwhile,
        "claim_late": submitted_after_deadline,
        "claim_draft": draft_near_deadline,
        "claim_waiting": waiting_for_decision,
        "claim_replacement": replacement_on_its_way,
        "claim_serials": serial_numbers,
        "claim_credit_open": credit_not_used,
        "payment_without_bill": payment_without_bill,
        "claim_south_settled": settled(
            delta,
            [(bearing, 80, 22)],
            {bearing: 76},
            [(bearing, "shortage", 4, "")],
            30,
            "DB-S097",
            "Four pieces short.",
            flow=south_flow,
        ),
        "claim_south_waiting": south_waiting,
        "south_unclaimed": south_unclaimed,
    }
    created = 0
    for key, create in scenarios.items():
        if not ref(key):
            remember(key, create())
            created += 1
    env["dock.claim"]._cron_remind_deadlines()
    if created:
        # History is not news: start with an empty inbox.
        env["mail.notification"].search([("is_read", "=", False)]).is_read = True
    claims = env["dock.claim"].search([])
    print(f"Demo data: {created} scenarios created, {len(scenarios) - created} already present, {len(claims)} claims.")


seed(env)
env.cr.commit()
