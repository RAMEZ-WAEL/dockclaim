import io

from odoo.tests import HttpCase, tagged
from odoo.tools.pdf import PdfFileReader

from .common import DockClaimCommon


@tagged("post_install", "-at_install")
class TestClaimNotice(HttpCase, DockClaimCommon):
    # HttpCase, because wkhtmltopdf loads the stylesheets from the running server.

    def test_pdf_is_rendered_with_the_figures_of_the_claim(self):
        _order, receipt, bill, claim = self._short_and_damaged()
        claim.supplier_reference = "RMA-778"
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        report = self.env["ir.actions.report"].with_user(self.approver).with_context(force_report_rendering=True)
        content, content_type = report._render_qweb_pdf("dock_claim.report_claim_notice", claim.ids)
        self.assertEqual(content_type, "pdf")
        pages = PdfFileReader(io.BytesIO(content)).pages
        text = " ".join(" ".join(page.extract_text() for page in pages).split())
        for expected in (claim.name, receipt.name, bill.name, "RMA-778", "Hex bolt M8", "30.00", "33.00"):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        self.assertEqual(len(pages), 1)

    def test_notice_does_not_announce_a_cancelled_return(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        cancelled = claim.return_picking_ids
        cancelled.action_cancel()
        claim.with_user(self.approver).action_repair_documents()
        report = self.env["ir.actions.report"].with_user(self.approver)
        html = report._render_qweb_html("dock_claim.report_claim_notice", claim.ids)[0].decode()
        self.assertIn((claim.return_picking_ids - cancelled).name, html)
        self.assertNotIn(cancelled.name, html)

    def test_notice_composer_is_prepared_but_nothing_is_sent(self):
        _order, _receipt, _bill, claim = self._short_and_damaged()
        claim.action_submit()
        claim.with_user(self.approver).action_approve()
        before = self.env["mail.mail"].search_count([])
        action = claim.with_user(self.approver).action_send_notice()
        composer = (
            self.env["mail.compose.message"].with_user(self.approver).with_context(**action["context"]).create({})
        )
        self.assertEqual(composer.partner_ids, self.supplier)
        self.assertIn(claim.name, composer.subject)
        self.assertEqual(len(composer.attachment_ids), 1)
        self.assertEqual(self.env["mail.mail"].search_count([]), before)
