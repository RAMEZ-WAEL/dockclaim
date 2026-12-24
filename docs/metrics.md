# Figures and their definitions

Amounts are untaxed and in the currency of the current company. Several selected companies are converted at today's rate.
Every card opens the records it counts, with the access rights of the user.
[`test_overview.py`](../addons/dock_claim/tests/test_overview.py) compares each figure with those records.

| Figure | Definition | Opens |
| --- | --- | --- |
| **Money still at stake** | Not claimed yet + in open claims + credited, not used yet | |
| Not claimed yet | Units billed, not received, not expected, not credited, not in an open claim and not accepted as lost, at their average billed price | Unclaimed shortages |
| In open claims (total disputed) | Units of submitted and approved claims without a posted credit note that were not replaced, at the price of their bill line | Claims |
| Credited, not used yet | Untaxed share of the open balance of posted credit notes from claims | Claims |
| **Recovered in 90 days** | Posted credit notes plus the value of replaced units, of claims settled in the last 90 days. The percentage divides by the claimed value of the same claims | Settled claims |
| **Average days to settle** | From submission to the moment the last document was completed, for the same claims | Settled claims |
| **Supplier discrepancy rate** | Claimed value divided by billed value, for goods on vendor bills dated in the current month and the 11 before | Supplier discrepancies |
| Waiting for a decision | Submitted claims | Claims |
| Deadline at risk | Draft and submitted claims whose supplier deadline has passed or is within the reminder days | Claims |
| Returns to ship | Approved claims with an open return | Claims |
| Replacements to receive | Approved claims with an open replacement receipt | Claims |
| Credit notes to post | Approved claims with a draft credit note | Claims |
| Payments to check | Payments to a supplier that settle no bill, if together they exceed what is open without a dispute. Accountants only | Journal items |
| Documents to repair | Approved claims with a cancelled, deleted or incomplete document. Shown only when there are any | Claims |
| **Open claims by age** | Submitted and approved claims by full days since submission: under 7, 7 to 13, 14 to 29, 30 or more | Claims |

## No double counting

A unit is in exactly one part of the money at stake. Submitting a claim moves it from the first part to the second,
posting the credit note from the second to the third, and using the credit takes it out.
`test_exposure_counts_every_unit_once` follows the same goods through all of them.

The work cards overlap on purpose. A claim can wait for a decision and be close to its deadline, so these cards must not be
added up.

## Average or total?

The discrepancy rate of a group is the rate of its totals. One claim for 9 of 10 units on a 10.00 bill, next to a clean
bill of 990.00, is 0.9 % and not 45 %. Claimed units count in the month of their bill, so the rate cannot exceed 100 %.

A figure without data is shown as a dash. Zero days to settle would be a claim about something nobody measured.
