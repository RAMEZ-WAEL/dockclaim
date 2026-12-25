# Changelog

## 19.0.2.0.1

**Fixed**

- When a bill was reset, repriced and posted again, the payment hold of an open claim kept the old amount, so a part of
  the disputed units could be paid. The claim and its draft credit note now follow the new price. A settled claim keeps
  its value.
- A bill line with a negative quantity raised the money at risk instead of lowering it.
- A supplier could have a negative claim window, which made every claim late. It is refused now, as on the company.
- An archived buyer was asked to review claims. The approver of the company gets the activity instead.

**Update:** `odoo -d <database> -u dock_claim`. No manual step.

## 19.0.2.0.0

**New**

- A claim can ask for replacement goods instead of a credit note. An approver can switch while the claim is open.
- Lots and serial numbers: the claimed units go back, not any others.
- Units of an unbilled surplus are recognised and go back without a credit.
- The payment wizard offers the undisputed amount, for one or several bills.
- **Payments to Check** lists payments that settle no bill and exceed what is open without a dispute.
- Overview with the money at stake, claims by age, time to settle and the supplier discrepancy rate.
- Supplier discrepancy analysis, claim settlement report, exposure and aging statement.
- Photos for the supplier, printed in the claim notice.
- An activity for the approver when goods arrive that were already credited.

**Fixed**

- A claim with damaged *and* wrong units of one product could not be approved, because Odoo joined the two moves.
- A payment and a claim submitted at the same moment could both succeed.
- A grouped payment was refused as a whole when one of its bills was disputed. Now only the disputed part stays open.
- Payments without a journal entry, possible in Odoo Enterprise, were not covered by the hold.
- `make demo` on an existing demo updated the database but kept running the previous code.

**Update:** `odoo -d <database> -u dock_claim`. No manual step.

## 19.0.1.0.0

First release: claims, reservations on bills, return and credit note in one transaction, payment hold, deadlines, notice.
