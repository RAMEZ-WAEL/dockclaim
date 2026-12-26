# Case study: getting money back for goods that never arrived

## The situation

A supplier bills 100 units, 90 arrive, 5 are broken. In Odoo the warehouse sees the receipt, purchasing sees the order, and
accounting sees the bill. Each screen is correct, but none of them shows that 15 units should not be paid.

Odoo has all the documents to solve this: the return, the vendor credit note, the reconciliation. What is missing is the
connection between them, and one answer to the question "how many units can still be claimed?".

## What standard Odoo gives, and what it does not

| | Odoo Community | Odoo Enterprise, 3-way matching | DockClaim |
| --- | --- | --- | --- |
| Shows billed and received quantity | On each order | On each order | As one list of everything that is billed and missing |
| Decides if a bill should be paid | No | Yes, no or exception, for the bill as a whole. A person can overrule it | Holds the disputed amount, the rest can be paid |
| Damaged goods | Return and credit note by hand | Return and credit note by hand | Part of the claim |
| Creates return and credit note | Two separate steps | Two separate steps | One approval, one transaction |
| Follows up the supplier | No | No | Deadline, reminder, notice, exposure by age |
| Knows when the money is back | No | No | Settled, and separately whether the credit was used |

The table describes documented standard behavior, not a test of Enterprise. If an Enterprise customer only wants to be
warned before paying, 3-way matching is enough, and simpler. DockClaim is for the part after the warning.

Alternatives in the OCA and in the app store are compared in [selection.md](selection.md#what-already-exists).

## The hard parts

**Two people, one shortage.** Checking the quantity before writing is not enough, and neither is a row lock: at
PostgreSQL's `REPEATABLE READ`, the transaction that waited still reads its old snapshot. The solution is to write first,
raise a revision number on the order line, and check the result. The second transaction then fails by design, and Odoo
repeats it on fresh data. [ADR 1](adr/0001-verify-balances-after-reserving.md)

**A payment that never looks at claims.** The payment wizard reads the bill and writes its balance. A claim reads the bill
and writes a reservation. They touch no common row, so both would commit, and the disputed money would be gone. Submitting
a claim therefore also updates the bill row, without changing it. [ADR 3](adr/0003-hold-payments-at-reconciliation.md)

**A status that stays true.** A credit note can be reset to draft weeks later, by someone who never heard of claims. So
there is no "Settle" button. The status is calculated from the documents, and the claim reopens by itself.
[ADR 2](adr/0002-derive-settlement-from-documents.md)

**Speed.** The exact balance needs five aggregations per order line. Listing all shortages would do
that for every line. A cheap condition on two stored columns drops most of them first, and a test proves on every document
state that it never drops a real shortage. [Measurements](benchmarks.md)

## Bugs I found on the way

| What happened | Found by | Now guarded by |
| --- | --- | --- |
| A claim with missing *and* damaged units of one product could not get its replacement: Odoo merged the two transfer lines into one | The first test of replacement goods. The same bug was already in the released version, for damaged and wrong units of one product | `test_two_problems_of_one_product_stay_apart` |
| An accountant got an access error on every claim as soon as serial numbers were enabled | Clicking through the demo as every role. All automated tests were green | `test_every_role_can_open_and_print_a_claim_with_serial_numbers` |
| Removing the revision number, the core of ADR 1, broke no test any more: the new lock on the bill also covered the tested cases | The mutation check | `test_two_approvers_accept_the_same_loss`. Accepting a loss touches no bill, so only the revision protects it |
| A supplier corrected the price on a bill that was already disputed. The hold stayed at the old amount, and the payment wizard offered 33.00 too much | A last review before publishing, by asking what can change *after* a claim is submitted. 190 tests were green | `test_a_corrected_bill_price_moves_the_hold` |
| Summing the disputed amount from the cached rows of a bill instead of the database counted every row twice | Nine tests, within a minute of the change. It never left my machine | `test_disputed_amount_cannot_be_paid` |

## What I would do next

- Ask a real warehouse and an accountant to use it. The rules come from documentation and reasoning, not from customers.
- Support kits, by comparing components with the bill of materials.
- Let the supplier confirm a claim through Odoo's portal.
- Run the payment tests on Odoo Enterprise, where payments without a journal entry exist.

## About this project

DockClaim is a portfolio project. It has no customers and has not saved anybody money. All companies, people and figures in the
demo are invented.
