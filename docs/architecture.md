# Architecture

One addon, `dock_claim`, on top of `purchase_stock`. No change to Odoo core, no external service.

## Data model

```mermaid
erDiagram
    PURCHASE_ORDER_LINE ||--o{ STOCK_MOVE : "received by"
    PURCHASE_ORDER_LINE ||--o{ ACCOUNT_MOVE_LINE : "billed by"
    STOCK_PICKING ||--o{ DOCK_CLAIM : "raised on"
    DOCK_CLAIM ||--|{ DOCK_CLAIM_LINE : contains
    PURCHASE_ORDER_LINE ||--o{ DOCK_CLAIM_LINE : disputes
    DOCK_CLAIM_LINE ||--o{ DOCK_CLAIM_ALLOCATION : "reserves units"
    ACCOUNT_MOVE_LINE ||--o{ DOCK_CLAIM_ALLOCATION : "on a bill line"
    DOCK_CLAIM ||--o{ ACCOUNT_MOVE : "credit notes"
    DOCK_CLAIM_LINE ||--o{ STOCK_MOVE : "return moves"
    PURCHASE_ORDER_LINE ||--o{ DOCK_CLAIM_LOSS : "given up"
    PURCHASE_ORDER_LINE ||--|| DOCK_CLAIM_EXPOSURE : "balance of"
```

| Model | Role | File |
| --- | --- | --- |
| `dock.claim` | Decision, workflow, document creation | [dock_claim.py](../addons/dock_claim/models/dock_claim.py) |
| `dock.claim.line` | Product, problem and quantity | [dock_claim_line.py](../addons/dock_claim/models/dock_claim_line.py) |
| `dock.claim.allocation` | Which unit comes from which bill line, at which price | [dock_claim_allocation.py](../addons/dock_claim/models/dock_claim_allocation.py) |
| `dock.claim.exposure` | Read-only query with the balance of every order line | [dock_claim_exposure.py](../addons/dock_claim/models/dock_claim_exposure.py) |
| `dock.claim.loss` | Units an approver stopped chasing | [dock_claim_loss.py](../addons/dock_claim/models/dock_claim_loss.py) |

## One definition of "claimable"

```
credit balance   = billed - credited - reserved by open claims
shortage balance = credit balance - (received - being returned) - still expected - accepted as lost
```

Both come from the SQL query behind `dock.claim.exposure`. The list of unclaimed shortages, the overview and the check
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
    Claim->>Stock: native return wizard
    Stock-->>Claim: return transfer
    Claim->>Acc: draft vendor credit note per bill
    Acc-->>Claim: linked to the bill it reverses
    Note over Approver,Acc: One transaction. Any error undoes all of it.
```

Later the warehouse validates the transfer and the accountant posts the credit note, both on Odoo's own screens. The claim
notices and becomes settled.

Why it is built this way:
[ADR 1, balances and locking](adr/0001-verify-balances-after-reserving.md) and
[ADR 2, derived settlement](adr/0002-derive-settlement-from-documents.md).

## Security

| Layer | What it does | Where |
| --- | --- | --- |
| Access rights | Which role may touch a model at all. Nobody may write allocations or losses | `security/ir.model.access.csv` |
| Record rules | Own company only. A clerk changes only own claims | `security/dock_claim_rules.xml` |
| Field groups | Amounts are neither sent nor searchable without a money role | `groups=` on the fields |
| Write guard | `create` and `write` accept a short list of fields. Everything else belongs to the workflow, including fields added later | `models/guards.py` |
| Transition checks | Role, record access and state are checked again on the server for every action | `_begin_transition` |
| Link constraints | A return or credit note cannot be detached from its claim or exceed it, whoever writes. Posting a credit note locks the order lines and checks the balances again | `models/stock_move.py`, `models/account_move.py` |
| Payment hold | Settling a bill beyond its undisputed part is refused where bills and payments are matched, so it covers the payment wizard, manual matching and journal entries | `models/account_partial_reconcile.py` |

The write guard also drops `default_*` keys for protected fields from the context. The context comes from the browser, so
`default_workflow_state` would otherwise be a way around the guard.

### Where `sudo()` is used

| Place | Reason | Limit |
| --- | --- | --- |
| `_reserve_on_bills`, `_release_reservation` | A clerk submits without access to accounting | Only allocations of claims the clerk may submit |
| `exposure._get_balances`, `_dock_claim_returnable` | A clerk is told how many units can be claimed | Quantities of the requested order lines, no price and no bill |
| `_cancel_documents` | Cancelling a credit note makes Odoo read payments | Unposted credit notes of this claim |
| `dock.claim.loss._accept`, `action_revoke` | Nobody has write access to the ledger | After the approver check |
| `_get_reviewer`, link constraints | Checks must give the same result for every user | Reading only |

A native Odoo inventory user can already see purchase prices on some screens. DockClaim hides the amounts of claims and
bills. It does not change that native behavior.

## Speed

The balance of one order line is cheap: PostgreSQL follows the `purchase_line_id` indexes. Listing all shortages would
calculate it for every line, so the query first drops lines that cannot be short, using columns Odoo already stores
(`may_be_short`). `test_prefilter_never_hides_a_shortage` compares the fast and the complete list through every document
state. Figures are in [verification.md](verification.md), `make bench` repeats the measurement.

## Technology

| | Version |
| --- | --- |
| Odoo Community | 19.0, build 20261215, pinned by image digest |
| PostgreSQL | 16.15 |
| Python | 3.12 |
| Checks | ruff, pylint-odoo, shellcheck, actionlint, headless Chromium |
