"""Print what users see of every claim and order line. Runs in both versions, see upgrade.sh."""

CLAIM = [
    "name",
    "state",
    "workflow_state",
    "document_state",
    "is_late",
    "deadline_date",
    "amount_total",
    "amount_company",
    "amount_recovered",
]
LINE = ["purchase_line_id", "kind", "quantity", "qty_to_return"]
ALLOCATION = ["bill_id", "purchase_line_id", "qty_to_credit"]
EXPOSURE = [
    "qty_billed",
    "qty_credited",
    "qty_reserved",
    "qty_received",
    "qty_returning",
    "qty_incoming",
    "qty_lost",
    "credit_balance",
    "shortage_balance",
    "exposure_amount",
]


def show(records, names):
    for record in records.sorted("id"):
        print(record._name, record.id, [getattr(record[name], "ids", record[name]) for name in names])


companies = env["res.company"].search([]).ids
env = env(context={**env.context, "allowed_company_ids": companies})
claims = env["dock.claim"].search([])
show(claims, CLAIM)
show(claims.line_ids, LINE)
show(claims.line_ids.allocation_ids, ALLOCATION)
show(env["dock.claim.exposure"].search([]), EXPOSURE)
for claim in claims.sorted("id"):
    print("returns", claim.name, [(picking.name, picking.state) for picking in claim.return_picking_ids.sorted("id")])
    print("credit notes", claim.name, [(note.state, note.amount_total) for note in claim.credit_note_ids.sorted("id")])
