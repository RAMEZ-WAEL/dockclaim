# What happens to the money and the goods

Money and goods are two different questions, and mixing them up is the usual mistake. Goods that never arrived cannot be
sent back. They can only be credited.

## The reference case

100 bolts are ordered and billed at 2.00 plus 10 % tax. 90 arrive, 5 of them damaged. This is
[`TestReferenceCase`](../addons/dock_claim/tests/test_scenarios.py), and every figure below is asserted there or in
`test_settlement.py`.

| | Units | Untaxed | With tax |
| --- | --- | --- | --- |
| Billed | 100 | 200.00 | 220.00 |
| Received | 90 | | |
| Missing | 10 | 20.00 | 22.00 |
| Damaged | 5 | 10.00 | 11.00 |
| **Disputed** (missing and damaged) | **15** | **30.00** | **33.00** |
| **Sent back** (damaged only) | **5** | | |
| Good units to pay for | 85 | 170.00 | 187.00 |

## Journal entries

| Step | Entry | Bill still open |
| --- | --- | --- |
| Vendor bill posted | Expense or stock 200.00 and tax 20.00, against payable 220.00 | 220.00 |
| Claim submitted | None. 15 units are reserved on the bill, 33.00 may not be paid | 220.00 |
| Claim approved | None. A return transfer for 5 units and a **draft** credit note for 15 units exist | 220.00 |
| Undisputed part paid | Payable 187.00, against outstanding payments 187.00 | 33.00 |
| Credit note posted | Payable 33.00, against expense or stock 30.00 and tax 3.00. Odoo reconciles it with the bill | 0.00 |

The order line ends with 85 received and 85 billed. If the payment comes after the credit note, the result is the same.

## Four things that are not the same

| State | What it means | Where to see it |
| --- | --- | --- |
| Draft credit note | A plan. The supplier owes nothing yet and the hold stays | **Supplier Credit**: Draft, not booked yet |
| Posted credit note | The supplier owes the money. The hold ends | **Supplier Credit**: Posted, not used yet |
| Return done | The damaged goods have left. It says nothing about money | **Returns** |
| Credit used | The credit note was reconciled with a bill, or paid out by the supplier. Now the money is back | **Supplier Credit**: Used |

A claim is *settled* when its documents are complete. If the bill was already paid in full, the settled claim still shows
**Credit Not Used Yet**, and the amount stays in the exposure until somebody uses it.

## Nothing is adjusted twice

- Every claimed unit is reserved on one posted bill line, in `dock.claim.allocation`. The credit note takes price,
  discount, tax and exchange rate from that line.
- If the bill is corrected while the claim is open, the claim, its draft credit note and the payment hold follow the new
  price. A settled claim keeps its value.
- Reserved, credited and replaced units are subtracted before anything new can be claimed, including credit notes that were
  entered by hand.
- The credit note may be posted for less than the claim, never for more. The balances are checked again at that moment.
- PostgreSQL accepts one active credit note per claim and bill.

## Replacement instead of a credit

The supplier may send the goods again. The approval then creates a receipt on the same order lines instead of a credit
note. The bill stays as it is, and the hold shrinks with every unit that arrives. If the supplier cannot deliver after all,
an approver switches to a credit note for what is still missing. [ADR 4](adr/0004-replacement-is-a-receipt.md) explains why.

## What the payment hold guarantees

The hold is a setting per company, on by default. [ADR 3](adr/0003-hold-payments-at-reconciliation.md) explains the design.

| Way to pay | What happens |
| --- | --- |
| **Pay** on one bill | Offers the undisputed amount. More is refused |
| **Pay** on several bills | Pays every bill except its disputed part, as one payment or as several |
| Instalments | Each one is possible until only the disputed part is open |
| Early payment discount | Not applied while a part is disputed, because it would close the whole bill |
| Write-off of the difference | Refused for the disputed part |
| Outstanding payment, bank statement line or journal entry matched later | Refused at the moment it is matched with the disputed part |
| Payment method without a journal entry, as Odoo Enterprise allows | Refused when the payment is confirmed. Tested with a payment prepared in that state, not on Enterprise |
| Vendor credit note, also of another claim | Always possible. It is not a payment. The disputed part of this claim stays on hold |
| Payment and new claim at the same moment | One of them is repeated on fresh data. If the payment was first, the claim is still valid |
| Payment that names no bill | **Not refused.** The payment form warns, and the payment appears under **Payments to Check** |
| Bank transfer, cheque or cash outside Odoo | **Not visible, therefore not prevented** |

A payment without a bill is often a legitimate prepayment. It is listed when all such payments to a supplier exceed what is
open with that supplier without a dispute. Other suppliers, and undisputed bills of the same supplier, are never affected.
