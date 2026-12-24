# Architecture

One addon, `dock_claim`, on top of `purchase_stock`. No change to Odoo core, no external service.

## Data model

Boxes with fields are tables of this addon. The others are Odoo's own tables, with only the columns DockClaim adds.

```mermaid
erDiagram
    PURCHASE_ORDER ||--|{ PURCHASE_ORDER_LINE : contains
    PURCHASE_ORDER_LINE ||--o{ STOCK_MOVE : "received by"
    PURCHASE_ORDER_LINE ||--o{ ACCOUNT_MOVE_LINE : "billed by"
    STOCK_PICKING ||--|{ STOCK_MOVE : contains
    ACCOUNT_MOVE ||--|{ ACCOUNT_MOVE_LINE : contains
    STOCK_PICKING ||--o{ DOCK_CLAIM : "raised on"
    DOCK_CLAIM ||--|{ DOCK_CLAIM_LINE : contains
    PURCHASE_ORDER_LINE ||--o{ DOCK_CLAIM_LINE : disputes
    DOCK_CLAIM_LINE ||--o{ DOCK_CLAIM_ALLOCATION : "reserves units"
    ACCOUNT_MOVE_LINE ||--o{ DOCK_CLAIM_ALLOCATION : "on a bill line"
    DOCK_CLAIM ||--o{ ACCOUNT_MOVE : "credit notes"
    DOCK_CLAIM_ALLOCATION ||--o{ ACCOUNT_MOVE_LINE : "credited by"
    DOCK_CLAIM_LINE ||--o{ STOCK_MOVE : "returned or replaced by"
    DOCK_CLAIM_LINE }o--o{ STOCK_LOT : "serial numbers"
    DOCK_CLAIM }o--o{ IR_ATTACHMENT : photos
    PURCHASE_ORDER_LINE ||--o{ DOCK_CLAIM_LOSS : "given up"

    DOCK_CLAIM {
        char name
        many2one picking_id FK
        selection resolution "refund, replacement"
        selection workflow_state "stored decision"
        selection document_state "computed"
        selection state "computed"
        selection credit_state "computed"
        date deadline_date
        monetary amount_disputed
    }
    DOCK_CLAIM_LINE {
        many2one claim_id FK
        many2one purchase_line_id FK
        selection kind "shortage, damaged, wrong_item"
        float quantity
        float qty_to_return "computed"
        float qty_to_replace "computed"
    }
    DOCK_CLAIM_ALLOCATION {
        many2one claim_line_id FK
        many2one bill_line_id FK
        float quantity
        float qty_to_credit "computed"
        monetary amount_total
        monetary amount_disputed "computed"
    }
    DOCK_CLAIM_LOSS {
        many2one purchase_line_id FK
        float quantity
        text reason
    }
    PURCHASE_ORDER_LINE {
        integer dock_claim_revision "raised by every claim step"
    }
    ACCOUNT_MOVE {
        many2one dock_claim_id FK "on credit notes"
    }
    ACCOUNT_MOVE_LINE {
        many2one dock_claim_allocation_id FK "on credit notes"
    }
    STOCK_MOVE {
        many2one dock_claim_line_id FK "return"
        many2one dock_claim_replaces_line_id FK "replacement"
    }
```

| Model | Role | File |
| --- | --- | --- |
| `dock.claim` | Decision, workflow, checks | [dock_claim.py](../addons/dock_claim/models/dock_claim.py) |
| | Return, credit notes, replacement receipt | [dock_claim_documents.py](../addons/dock_claim/models/dock_claim_documents.py) |
| | Figures of the overview | [dock_claim_overview.py](../addons/dock_claim/models/dock_claim_overview.py) |
| | Figures of the printed statements | [dock_claim_statements.py](../addons/dock_claim/models/dock_claim_statements.py) |
| `dock.claim.line` | Product, problem, quantity, serial numbers | [dock_claim_line.py](../addons/dock_claim/models/dock_claim_line.py) |
| `dock.claim.allocation` | Which unit comes from which bill line, at which price | [dock_claim_allocation.py](../addons/dock_claim/models/dock_claim_allocation.py) |
| `dock.claim.exposure` | Read-only query with the balance of every order line | [dock_claim_exposure.py](../addons/dock_claim/models/dock_claim_exposure.py) |
| `dock.claim.supplier.report` | Read-only query: billed and claimed value per supplier and month | [dock_claim_supplier_report.py](../addons/dock_claim/models/dock_claim_supplier_report.py) |
| `dock.claim.loss` | Units an approver stopped chasing | [dock_claim_loss.py](../addons/dock_claim/models/dock_claim_loss.py) |

## One definition of "claimable"

```
credit balance   = billed - credited - reserved by open claims
shortage balance = credit balance - (received - being returned) - still expected - accepted as lost
surplus balance  = credit balance - the smaller of ordered and (received - being returned)
```

The surplus balance only matters when more arrived than was ordered. Broken units of an unbilled surplus cost nothing, so
the supplier owes no credit for them. Expected replacement goods count as *still expected*.

All of them come from the SQL query behind `dock.claim.exposure`. The list of unclaimed shortages, the overview and the check
inside the workflow read the same query, so the figure on the screen is the figure the server enforces.

## Approving a claim

```mermaid
sequenceDiagram
    actor Approver
    participant Claim as dock.claim
    participant DB as PostgreSQL
    participant Stock as Inventory
    participant Acc as Accounting
    Approver->>Claim: action_approve()
    Claim->>Claim: role, record rule, not the requester
    Claim->>DB: lock the claim, check the state again
    Claim->>DB: lock the order lines, increase their revision
    Claim->>DB: read the balances, all must be zero or more
    Claim->>Stock: native return wizard, damaged and wrong units
    Stock-->>Claim: return transfer
    alt credit note
        Claim->>Acc: draft vendor credit note per bill
        Acc-->>Claim: linked to the bill it reverses
    else replacement
        Claim->>Stock: expected receipt on the same order lines
    end
    Note over Approver,Acc: One transaction. Any error undoes all of it.
```

Later the warehouse validates the transfer and the accountant posts the credit note, both on Odoo's own screens. The claim
notices and becomes settled. More sequences are in [workflows.md](workflows.md).

Why it is built this way:

- [ADR 1, balances and locking](adr/0001-verify-balances-after-reserving.md)
- [ADR 2, derived settlement](adr/0002-derive-settlement-from-documents.md)
- [ADR 3, payment hold](adr/0003-hold-payments-at-reconciliation.md)
- [ADR 4, replacement goods](adr/0004-replacement-is-a-receipt.md)

## Security

| Layer | What it does | Where |
| --- | --- | --- |
| Access rights | Which role may touch a model at all. Nobody may write allocations or losses | `security/ir.model.access.csv` |
| Record rules | Own company only. A clerk changes only own claims | `security/dock_claim_rules.xml` |
| Field groups | Amounts are neither sent nor searchable without a money role | `groups=` on the fields |
| Write guard | `create` and `write` accept a short list of fields. Everything else belongs to the workflow, including fields added later | `models/guards.py` |
| Transition checks | Role, record access and state are checked again on the server for every action | `_begin_transition` |
| Link constraints | A return or credit note cannot be detached from its claim or exceed it, whoever writes. Posting a credit note locks the order lines and checks the balances again | `models/stock_move.py`, `models/account_move.py` |
| Payment hold | Settling a bill beyond its undisputed part is refused where bills and payments are matched. [Every way to pay](accounting-flow.md#what-the-payment-hold-guarantees) is listed with its result | `models/account_partial_reconcile.py`, `models/account_payment.py` |
| Evidence | A file has to be uploaded to the claim itself, so a claim cannot reveal a document its author must not see | `_attach_evidence` |
| Printed statements | The exposure statement checks role and companies itself, because every employee may read companies | `ReportExposure` |

The write guard also drops `default_*` keys for protected fields from the context. The context comes from the browser, so
`default_workflow_state` would otherwise be a way around the guard.

### Where `sudo()` is used

| Place | Reason | Limit |
| --- | --- | --- |
| `_reserve_on_bills`, `_release_reservation` | A clerk submits without access to accounting | Only allocations of claims the clerk may submit |
| `exposure._get_balances`, `_dock_claim_returnable` | A clerk is told how many units can be claimed | Quantities of the requested order lines, no price and no bill |
| `_cancel_documents` | Cancelling a credit note makes Odoo read payments | Unposted credit notes of this claim |
| `dock.claim.loss._accept`, `action_revoke` | Nobody has write access to the ledger | After the approver check |
| `_get_reviewer`, link constraints, `_check_lots` | Checks must give the same result for every user | Reading only |
| `_attach_evidence` | Checks and ties an uploaded file to its claim | Files uploaded by the same user for a claim |
| `_dock_claim_report_late_arrival` | Whoever unloads the truck needs no claim role | Creates an activity for the approver |
| `dock_claim_disputed_amount`, `dock_claim_warning`, payment checks | A bookkeeper without a claim role has to see the hold | Amounts of bills and payments that user can open |

A native Odoo inventory user can already see purchase prices on some screens. DockClaim hides the amounts of claims and
bills. It does not change that native behavior.

## Speed

The balance of one order line is cheap: PostgreSQL follows the `purchase_line_id` indexes. Listing all shortages would
calculate it for every line, so the query first drops lines that cannot be short, using columns Odoo already stores
(`may_be_short`). `test_prefilter_never_hides_a_shortage` compares the fast and the complete list through every document
state. Figures and method are in [benchmarks.md](benchmarks.md), `make bench` repeats the measurement.

## Technology

| | Version |
| --- | --- |
| Odoo Community | 19.0, build 20261215, pinned by image digest |
| PostgreSQL | 16.15 |
| Python | 3.12 |
| Checks | ruff, pylint-odoo, shellcheck, actionlint, headless Chromium |
