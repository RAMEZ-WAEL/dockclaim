from contextlib import contextmanager

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user

from odoo.addons.stock_account.tests.common import TestStockValuationCommon


class DockClaimCommon(TestStockValuationCommon):
    """Real purchase orders, receipts and vendor bills. Every claim action runs as an ordinary role user."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supplier = cls.env["res.partner"].create({"name": "Harbor Fasteners", "email": "claims@harbor.example"})
        cls.company_a = cls.env.company
        cls.bolt = cls._create_goods("Hex bolt M8")
        cls.nut = cls._create_goods("Lock nut M8")
        cls.tax = cls.env["account.tax"].create(
            {"name": "Purchase tax 10%", "amount": 10, "type_tax_use": "purchase", "company_id": cls.company_a.id}
        )
        cls.clerk = cls._create_role_user("dc_clerk", "dock_claim.group_dock_clerk")
        cls.other_clerk = cls._create_role_user("dc_clerk2", "dock_claim.group_dock_clerk")
        cls.approver = cls._create_role_user("dc_approver", "dock_claim.group_claim_approver")
        cls.accountant = cls._create_role_user("dc_accountant", "dock_claim.group_settlement_accountant")
        cls.employee = cls._create_role_user("dc_employee", "base.group_user")
        cls.company_a.dock_claim_approver_id = cls.approver

    @classmethod
    def _create_goods(cls, name, **values):
        return cls.env["product.product"].create(
            {"name": name, "is_storable": True, "purchase_method": "receive", "supplier_taxes_id": False, **values}
        )

    @classmethod
    def _create_role_user(cls, login, groups, companies=None):
        companies = companies or cls.company_a
        return new_test_user(
            cls.env,
            login=login,
            groups=groups,
            company_id=companies[0].id,
            company_ids=[Command.set(companies.ids)],
        )

    @staticmethod
    def _as(user, records):
        """``records`` as seen by ``user`` with all their companies selected."""
        return records.with_user(user).with_context(allowed_company_ids=user.company_ids.ids)

    @contextmanager
    def assertRefused(self, message, exception=UserError):
        """The call fails with ``message``, and everything it did before failing is rolled back."""
        with self.assertRaisesRegex(exception, message), self.cr.savepoint():
            yield

    @classmethod
    def _purchase(cls, lines, company=None, partner=None, uom=None, **values):
        """Confirmed purchase order. ``lines``: ``[(product, quantity, price), ...]``."""
        company = company or cls.company_a
        order = (
            cls.env["purchase.order"]
            .with_company(company)
            .create(
                {
                    "partner_id": (partner or cls.supplier).id,
                    "company_id": company.id,
                    "order_line": [
                        Command.create(
                            {
                                "product_id": product.id,
                                "product_qty": quantity,
                                "product_uom_id": (uom or product.uom_id).id,
                                "price_unit": price,
                                "tax_ids": [Command.set(cls.tax.ids if company == cls.company_a else [])],
                            }
                        )
                        for product, quantity, price in lines
                    ],
                    **values,
                }
            )
        )
        order.button_confirm()
        return order

    @classmethod
    def _receive(cls, order, quantities=None, backorder=False):
        """Validate the open receipt with the given quantities per product, natively."""
        receipt = order.picking_ids.filtered(lambda picking: picking.state not in ("done", "cancel"))
        for move in receipt.move_ids:
            if move.product_id in (quantities or {}):
                order_uom = move.purchase_line_id.product_uom_id
                move.quantity = order_uom._compute_quantity(quantities[move.product_id], move.product_uom)
            else:
                move.quantity = move.product_uom_qty
            move.picked = True
        context = {"skip_backorder": True}
        if not backorder:
            context["picking_ids_not_to_backorder"] = receipt.ids
        receipt.with_context(**context).button_validate()
        assert receipt.state == "done", receipt.state
        return receipt

    @classmethod
    def _bill(cls, order, quantities=None, invoice_date=None, post=True):
        """Post the bill the supplier sent, which by default covers the ordered quantity, received or not."""
        bill = (
            cls.env["account.move"]
            .with_company(order.company_id)
            .create(
                {
                    "move_type": "in_invoice",
                    "partner_id": order.partner_id.id,
                    "currency_id": order.currency_id.id,
                    "invoice_date": invoice_date or fields.Date.today(),
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "product_id": line.product_id.id,
                                "purchase_line_id": line.id,
                                "quantity": (quantities or {}).get(line.product_id, line.product_qty),
                                "product_uom_id": line.product_uom_id.id,
                                "price_unit": line.price_unit,
                                "tax_ids": [Command.set(line.tax_ids.ids)],
                            }
                        )
                        for line in order.order_line
                        if (quantities or {}).get(line.product_id, line.product_qty)
                    ],
                }
            )
        )
        if post:
            bill.action_post()
        return bill

    @classmethod
    def _claim(cls, receipt, lines, user=None, **values):
        """Draft claim raised by a clerk. ``lines``: ``[(product, kind, quantity), ...]``."""
        order_lines = {line.product_id: line for line in receipt.purchase_id.order_line}
        user = user or cls.clerk
        return (
            cls._as(user, cls.env["dock.claim"])
            .create(
                {
                    "picking_id": receipt.id,
                    "line_ids": [
                        Command.create(
                            {"purchase_line_id": order_lines[product].id, "kind": kind, "quantity": quantity}
                        )
                        for product, kind, quantity in lines
                    ],
                    **values,
                }
            )
        )

    @classmethod
    def _short_and_damaged(cls):
        """The reference case: 100 billed at 2.00, 90 received, 5 of those damaged."""
        order = cls._purchase([(cls.bolt, 100, 2.0)])
        receipt = cls._receive(order, {cls.bolt: 90})
        bill = cls._bill(order)
        claim = cls._claim(receipt, [(cls.bolt, "shortage", 10), (cls.bolt, "damaged", 5)])
        return order, receipt, bill, claim

    @classmethod
    def _exposure(cls, order_line):
        return cls.env["dock.claim.exposure"]._get_balances(order_line)[order_line.id]

    @classmethod
    def _ship_return(cls, picking, user=None):
        picking = picking.with_user(user or cls.clerk)
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.button_validate()
        assert picking.state == "done", picking.state
