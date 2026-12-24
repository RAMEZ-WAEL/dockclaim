# Demo script, three minutes

**Prepare:** `make demo`, then `make credentials`. Use four browser profiles, signed in as `clerk`, `approver`,
`accountant` and `employee`, so that switching roles takes one click. Start everyone in the **DockClaim** app, except the
accountant, who starts in **Invoicing**. All records are part of the seeded data. Find them by the supplier reference, for
example `DB-4471`, which is the same on every installation.

| # | Time | Login | Click | Expected | Say |
| --- | --- | --- | --- | --- | --- |
| 1 | 0:00 | `approver` | The card **Billed, missing, unclaimed** | Six order lines, 841.00. First line `DB-4471`: billed 100, received 90, missing 10 | "We were billed for goods that never arrived, and nobody has reacted yet." |
| 2 | 0:20 | `clerk` | **Unclaimed Shortages**, tick `DB-4471`, **Create Claims**. **Add a line**: Ball bearing, Damaged, 5. **Submit** | 10 missing and 5 damaged, status To Approve. No amounts anywhere | "The dock reports what it sees. Prices are not its business, so the server does not send them." |
| 3 | 0:50 | `accountant` | **Vendors**, **Bills**, `INV-DB-4471`, **Pay**. Type 2400, **Create Payment** | Odoo offers 2,040.00 and says why. 2,400.00 is refused | "This is the moment money is usually lost. The undisputed part can still be paid." |
| 4 | 1:15 | `approver` | **Claims**, list view, `KP-0356`, **Approve** | Refused: 10 units are claimed as missing, but only 0 are. Billed 50, received 50 | "These cartons arrived after the claim was raised. Without this check we would claim goods we have." |
| 5 | 1:35 | `approver` | **Claims**, list view, `DB-4471`, **Approve**. Then **Returns** | Returns 1, Credit Notes 1. The transfer sends 5 units back. **Print Notice** gives the PDF for the supplier | "One decision, one transaction. Both documents exist, or neither." |
| 6 | 2:00 | `accountant` | **DockClaim**, **Claims**, list view, `DB-4471`, **Credit Notes**, **Confirm** | A vendor credit note for 15 units, 360.00, posted | "A normal Odoo document. Odoo knows nothing about my module here." |
| 7 | 2:20 | `clerk` | **Claims**, list view, `DB-4471`, **Returns**, **Validate**, back to the claim | Status Settled | "Nobody clicked Settled. It is calculated from the two documents, and it would reopen if one were cancelled." |
| 8 | 2:45 | `employee` | Open `/odoo/dockclaim` | Access Error | "Hiding a menu is not security. The server refuses." |

**The prevented loss:** 360.00 of a 2,400.00 bill (15 units at 24.00). Step 4 also stops a wrong claim over 320.00.

**Replay:** `make clean`, type the project name it shows, then `make demo`.

**Rehearsal:** `make screenshots` makes these clicks in a fresh stack, except printing: it downloads the notice directly.
It stops at the first difference in the refusals and statuses. The times are a plan for a speaker, not a measurement.

## If there are questions

| Question | Login | Show |
| --- | --- | --- |
| What if they send new goods? | `approver` | Claim for `KP-0349`: a return and an expected replacement, no credit note |
| How do you know which unit is broken? | `approver` | Claim for `OE-7795`: two of twelve serial numbers, and the same two on the return |
| Where is the proof? | `approver` | Claim for `OE-7802`: the photo is printed in the notice. It is drawn for the demo |
| What if the bill was already paid? | `accountant` | Claim for `HF-2052`: settled, but **Credit Not Used Yet** 185.00 |
| What if somebody pays without naming a bill? | `accountant` | **Payments to Check**: 6,500.00 to Kestrel, more than is open without a dispute |
| What if a document gets lost? | `approver` | Claim for `OE-7690`: **Repair Documents** creates the cancelled return again |
| Which supplier is the problem? | `approver` | **Reporting**, **Supplier Discrepancies** |

## Thirty seconds for a recruiter

> Companies pay supplier invoices for goods that arrived broken or not at all, because the warehouse and accounting look at
> different screens. DockClaim is an Odoo addon that connects them. The warehouse reports the problem, a buyer approves,
> and Odoo creates the return and the credit note in one step. The interesting part is underneath: two people cannot claim
> the same goods, nobody can approve their own claim, and automated tests prove both.
