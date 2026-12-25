import base64
import io

from freezegun import freeze_time
from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged
from odoo.tools.pdf import PdfFileReader
from PIL import Image

from .common import DockClaimCommon

LONG_NAME = (
    "Harbor and Hinterland Precision Fasteners, Bearings and Industrial Consumables Trading Company (Holding) Ltd"
)


def photo(color="red"):
    content = io.BytesIO()
    Image.new("RGB", (1600, 1200), color).save(content, "JPEG")
    return content.getvalue()


class StatementCommon(DockClaimCommon):
    def _html(self, report, records, user=None):
        reports = self.env["ir.actions.report"].with_user(user or self.approver)
        return " ".join(reports._render_qweb_html(f"dock_claim.{report}", records.ids)[0].decode().split())

    def _approved(self, **values):
        order, receipt, bill, claim = self._short_and_damaged()
        if values:
            claim.write(values)
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        return order, receipt, bill, claim


@tagged("post_install", "-at_install")
class TestStatements(StatementCommon):
    def test_settlement_rows_follow_the_documents(self):
        claim = self._approved()[3].with_user(self.approver)
        shortage, damaged = claim.line_ids.sorted("kind", reverse=True)

        def figures(line):
            row = next(row for row in claim._settlement_rows() if row["line"] == line)
            return row["returned"], row["credited"], row["replaced"], row["open"], row["recovered_value"]

        self.assertEqual(figures(shortage), (0, 0, 0, 10, 0))
        self.assertEqual(figures(damaged), (0, 0, 0, 5, 0))
        self._ship_return(claim.return_picking_ids)
        self.assertEqual(figures(damaged), (5, 0, 0, 5, 0), "sent back is not credited")
        self.assertEqual(figures(shortage), (0, 0, 0, 10, 0), "missing goods are never sent back")
        claim.sudo().credit_note_ids.with_user(self.accountant).action_post()
        self.assertEqual(figures(shortage), (0, 10, 0, 0, 20))
        self.assertEqual(figures(damaged), (5, 5, 0, 0, 10))
        html = self._html("report_claim_settlement", claim)
        for expected in (claim.name, claim.credit_note_ids.name, claim.return_picking_ids.name, "never arrived"):
            self.assertIn(expected, html)

    def test_exposure_statement_shows_the_figures_of_the_overview(self):
        self._approved()
        claims = self.env["dock.claim"].with_user(self.approver)
        # The filters hold the current time to the second, so both have to be calculated in the same one.
        with freeze_time(fields.Datetime.now()):
            statement = claims._exposure_statement(self.company_a)
            overview = claims.get_overview()
        self.assertEqual(statement["exposure"], overview["exposure"])
        self.assertEqual(statement["aging"], overview["aging"])
        by_age = [sum(column) for column in zip(*(row["amounts"] for row in statement["suppliers"]), strict=True)]
        self.assertEqual(by_age, [bucket["amount"] for bucket in overview["aging"]])
        self.assertAlmostEqual(sum(statement["claims"].mapped("amount_disputed")), sum(by_age))

    def test_exposure_statement_is_refused_without_the_role_or_the_company(self):
        foreign = self.env["res.company"].create({"name": "Somebody Else"})
        no_role = "do not have the role required to see the amounts"
        for user, company, reason in (
            (self.clerk, self.company_a, no_role),
            (self.employee, self.company_a, no_role),
            (self.approver, foreign, "do not work for all of the selected companies"),
        ):
            # Field groups would refuse as well. The message shows that the report itself decided.
            with self.subTest(user=user.login), self.assertRefused(reason, AccessError):
                self._html("report_exposure", company, user)

    def test_exposure_statement_separates_companies_and_currencies(self):
        euro_company = self.env["res.company"].create(
            {"name": "DockClaim Euro", "currency_id": self.env.ref("base.EUR").id}
        )
        self.approver.company_ids += euro_company
        self._approved()
        claims = self.env["dock.claim"].with_user(self.approver)
        statement = claims._exposure_statement(euro_company)
        self.assertEqual(statement["currency"], self.env.ref("base.EUR"))
        self.assertFalse(statement["claims"])
        self.assertEqual(statement["exposure"]["total"], 0.0)
        action = claims.with_context(allowed_company_ids=(self.company_a | euro_company).ids).action_print_exposure()
        self.assertEqual(action["context"]["active_ids"], (self.company_a | euro_company).ids)

    # Supplier discrepancy analysis ---------------------------------------

    def test_supplier_rate_is_weighted_by_value(self):
        """100 % of a small bill and 0 % of a large one are not 50 %."""
        small = self._purchase([(self.bolt, 10, 1.0)])
        receipt = self._receive(small, {self.bolt: 1})
        self._bill(small, invoice_date="2026-01-10")
        self._claim(receipt, [(self.bolt, "shortage", 9)]).action_submit()
        large = self._purchase([(self.bolt, 990, 1.0)])
        self._receive(large)
        self._bill(large, invoice_date="2026-02-10")
        Report = self.env["dock.claim.supplier.report"].with_user(self.approver)
        rows = Report.search([("partner_id", "=", self.supplier.id)], order="month")
        self.assertRecordValues(
            rows,
            [
                {"month": fields.Date.to_date("2026-01-01"), "billed_value": 10, "claimed_value": 9, "bill_count": 1},
                {"month": fields.Date.to_date("2026-02-01"), "billed_value": 990, "claimed_value": 0, "bill_count": 1},
            ],
        )
        self.assertEqual(rows.mapped("discrepancy_rate"), [0.9, 0.0])
        groups = Report._read_group(
            [("id", "in", rows.ids)], ["partner_id"], ["discrepancy_rate:avg", "disputed_bill_count:sum"]
        )
        self.assertEqual(groups, [(self.supplier, 0.009, 1)])
        opened = self.env["dock.claim"].search(rows[0].action_open_claims()["domain"])
        self.assertEqual(opened.line_ids.quantity, 9)
        self.assertFalse(self.env["dock.claim"].search(rows[1].action_open_claims()["domain"]))

    def test_supplier_analysis_ignores_what_cannot_be_short(self):
        service = self.env["product.product"].create(
            {"name": "Freight", "type": "service", "purchase_method": "purchase"}
        )
        order = self._purchase([(self.bolt, 10, 2.0), (service, 1, 500.0)])
        self._receive(order, {self.bolt: 10})
        self._bill(order)
        draft = self._purchase([(self.bolt, 10, 2.0)])
        self._bill(draft, post=False)
        row = self.env["dock.claim.supplier.report"].search([("partner_id", "=", self.supplier.id)])
        self.assertEqual((row.billed_value, row.bill_count), (20.0, 1))

    def test_supplier_analysis_is_for_money_roles(self):
        self._approved()
        for user in (self.clerk, self.employee):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.env["dock.claim.supplier.report"].with_user(user).search([])
        other = self.env["res.company"].create({"name": "Other"})
        self.accountant.write({"company_ids": [Command.link(other.id)]})
        Report = self.env["dock.claim.supplier.report"].with_user(self.accountant)
        self.assertTrue(Report.with_context(allowed_company_ids=self.company_a.ids).search([]))
        self.assertFalse(Report.with_context(allowed_company_ids=other.ids).search([]))

    # Evidence ------------------------------------------------------------

    def _upload(self, user, content=None, **values):
        return (
            self.env["ir.attachment"]
            .with_user(user)
            .create({"name": "pallet.jpg", "raw": content or photo(), "res_model": "dock.claim", "res_id": 0, **values})
        )

    def test_evidence_becomes_readable_with_its_claim(self):
        claim = self._short_and_damaged()[3]
        attachment = self._upload(self.clerk)
        with self.assertRaises(AccessError):
            attachment.with_user(self.approver).read(["raw"])
        self.assertTrue(claim.needs_evidence)
        claim.with_user(self.clerk).evidence_ids = attachment
        self.assertFalse(claim.needs_evidence)
        self.assertEqual(attachment.res_id, claim.id)
        self.assertTrue(attachment.with_user(self.approver).read(["raw"]))
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        html = self._html("report_claim_notice", claim)
        self.assertIn("pallet.jpg", html)
        self.assertIn("data:image/jpg;base64,", html)

    def test_evidence_of_somebody_else_is_refused(self):
        claim = self._short_and_damaged()[3]
        other_claim = self._short_and_damaged()[3]
        payslip = self.env["ir.attachment"].create({"name": "payslip.pdf", "raw": b"x", "res_model": "res.partner"})
        used = self._upload(self.clerk, res_id=other_claim.id)
        foreign_upload = self._upload(self.other_clerk)
        for attachment in (payslip, used, foreign_upload):
            with self.subTest(attachment=attachment.name), self.assertRefused("claim itself|access", AccessError):
                claim.with_user(self.clerk).write({"evidence_ids": [Command.link(attachment.id)]})

    def test_unreadable_photo_does_not_stop_the_notice(self):
        claim = self._short_and_damaged()[3]
        broken = self._upload(self.clerk, content=b"\xff\xd8\xff\xe0 not really a photo")
        text = self._upload(self.clerk, content=b"packing list", name="list.txt")
        claim.with_user(self.clerk).evidence_ids = broken | text
        self.assertFalse(claim._evidence_images())

    def test_shortage_needs_no_photo(self):
        _order, receipt, _bill, _claim = self._short_and_damaged()
        self.assertFalse(self._claim(receipt, [(self.bolt, "shortage", 1)]).needs_evidence)

    def test_notice_of_a_replacement_does_not_ask_for_a_credit_note(self):
        claim = self._approved(resolution="replacement")[3]
        html = self._html("report_claim_notice", claim)
        self.assertIn("send the goods below again", html)
        self.assertNotIn("credit note", html.lower().replace("credit notes", ""))


@tagged("post_install", "-at_install")
class TestStatementLayout(HttpCase, StatementCommon):
    """Real PDF files with the content that breaks layouts."""

    def _pdf(self, report, records):
        reports = self.env["ir.actions.report"].with_user(self.approver).with_context(force_report_rendering=True)
        content, _type = reports._render_qweb_pdf(f"dock_claim.{report}", records.ids)
        return [" ".join(page.extract_text().split()) for page in PdfFileReader(io.BytesIO(content)).pages]

    def test_long_claim_with_a_long_supplier_name(self):
        self.supplier.name = LONG_NAME
        products = [
            self._create_goods(f"Stainless flange bolt with washer and nylon insert, size {size}") for size in range(45)
        ]
        order = self._purchase([(product, 10, 12345.67) for product in products])
        receipt = self._receive(order, dict.fromkeys(products, 8))
        self._bill(order)
        claim = self._claim(receipt, [(product, "shortage", 2) for product in products])
        evidence = (
            self.env["ir.attachment"]
            .with_user(self.clerk)
            .create({"name": "pallet.jpg", "datas": base64.b64encode(photo()), "res_model": "dock.claim", "res_id": 0})
        )
        claim.with_user(self.clerk).evidence_ids = evidence
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        for report, header in (("report_claim_notice", "Your bill"), ("report_claim_settlement", "Sent back")):
            with self.subTest(report=report):
                pages = self._pdf(report, claim)
                text = " ".join(pages)
                self.assertGreater(len(pages), 1)
                self.assertIn(LONG_NAME, text)
                for size in range(45):
                    self.assertIn(f"size {size}", text)
                self.assertTrue(all(header in page for page in pages[:2]), "the table header is repeated")
        exposure = " ".join(self._pdf("report_exposure", self.company_a))
        self.assertIn(LONG_NAME, exposure)
        self.assertIn(claim.name, exposure)
