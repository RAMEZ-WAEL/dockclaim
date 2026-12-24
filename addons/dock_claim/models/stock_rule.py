from odoo import models


class StockRule(models.Model):
    _inherit = "stock.rule"

    def _push_prepare_move_copy_values(self, move_to_copy, new_date):
        # The next step of a two or three step receipt moves the goods on. It is not a second replacement.
        vals = super()._push_prepare_move_copy_values(move_to_copy, new_date)
        vals["dock_claim_replaces_line_id"] = False
        return vals
