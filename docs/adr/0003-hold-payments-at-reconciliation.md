# ADR 3: Hold payments where they meet the bill

Status: accepted

## Context

The disputed part of a bill must not be paid. Odoo has many ways to pay: the wizard, a group of bills, a payment matched
later, a bank statement line, a journal entry. A payment can also name no bill at all, which is normal for a prepayment.

## Decision

1. **The check sits in `account.partial.reconcile.create`.** Every way to settle a bill with a journal entry ends there. It
   compares the open balance after the reconciliation with the disputed amount. Vendor credit notes are exempt.
2. **Payments without a journal entry are checked when they are confirmed.** With the Enterprise Accounting app a payment
   can be "in process" without an entry. The reconciliation would then come weeks after the money has left.
3. **The wizard offers the undisputed amount.** This is comfort. The two checks above still decide.
4. **A payment that names no bill is reported, not refused.** The form warns before it is confirmed, and **Payments to
   Check** lists it afterwards.
5. **A new claim touches the bill row.** A payment only reads the claims, so a claim and a payment running at the same
   moment would both commit. The payment does write to the bill. With an update of the same row, PostgreSQL refuses the
   second one, and Odoo repeats it on fresh data.

## Alternatives

| Alternative | Why not |
| --- | --- |
| Hide or block the **Pay** button | One way of many, and the undisputed part is due |
| Block the supplier (`invoice_warn`, or a flag) | Stops payments that have nothing to do with the claim |
| Refuse every payment without a bill while a claim is open | Prepayments and other bills of the supplier are legitimate |
| Check only in the payment wizard | A later reconciliation would go around it |

## Consequences

- The hold is as good as the bookkeeping in Odoo. A transfer made at the bank, and never recorded, is invisible to it.
- A claim raised after the payment is not wrong. Its credit note stays open until it is used, and the overview shows it.
- One payment for several bills is matched with the undisputed bills first.
