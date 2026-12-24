# Product brief

**DockClaim gets money back for goods that were billed but arrived short, damaged or wrong.**

## The problem

A supplier bills 100 units. The dock counts 90, and 5 of those are broken. The warehouse knows it, accounting does not.
The bill is paid in full. Weeks later the supplier refuses the claim because its deadline has passed.

## Actors

| Actor | Wants to | Group |
| --- | --- | --- |
| Dock clerk | Report what arrived, without an accounting course | Dock Clerk |
| Buyer | Decide which claims to send, and send them in time | Claims Approver |
| Accountant | Post the right credit note and not pay disputed goods | Settlement Accountant |
| Supplier | Get a clear notice with reference, bill and quantities | no login |
| Ordinary employee | Nothing here. Must not see claims or amounts | none |

## Scope

- Claims for short delivery, damaged goods and wrong items on validated purchase receipts
- Native return and native vendor credit notes, created together at approval
- Payment hold for the disputed part of a bill
- Supplier deadlines, reminders and a claim notice as PDF
- A list of billed and missing goods that nobody claimed yet, and accepted losses
- Several companies, currencies, units of measure and bills per order

## Not in scope

- Customer returns, supplier portal, supplier rating
- Kits and manufacturing
- Goods that were never billed: these need a plain return, not a claim

## Rules that must always hold

| # | Rule |
| --- | --- |
| R1 | No unit is credited twice, across claims, manual credit notes and simultaneous users |
| R2 | A unit is only claimed as missing if it was billed, did not arrive and is not expected any more |
| R3 | No more units are returned than were received |
| R4 | Nobody approves their own claim, administrators included |
| R5 | Return and credit notes are created together or not at all, and never twice |
| R6 | "Settled" is true only while the return is done and the credit note is posted |
| R7 | The disputed part of a bill is not paid while the claim is open |
| R8 | Companies never mix, even for a user with access to both |
| R9 | People without a money role never receive amounts, whichever way they ask |

## States

```mermaid
stateDiagram-v2
    [*] --> Draft: raised on a receipt
    Draft --> ToApprove: submit, units are reserved on bills
    ToApprove --> Draft: request changes
    ToApprove --> Rejected: reject, with a reason
    ToApprove --> Approved: approve, return and credit notes are created
    Approved --> Settled: return done and credit note posted
    Settled --> Approved: credit note reset to draft
    Draft --> Cancelled
    ToApprove --> Cancelled: withdraw
    Approved --> Cancelled: only while no document is final
    ToApprove: To approve
```

Settled is not a button. It is calculated from the native documents.

## Permissions

| | Dock Clerk | Claims Approver | Settlement Accountant | Employee |
| --- | --- | --- | --- | --- |
| Read claims of the own company | yes | yes | yes | no |
| Create and edit a draft | own | own | no | no |
| Submit | own | own | no | no |
| Withdraw before approval | own | any | no | no |
| Approve, reject, request changes | no | any but own | no | no |
| Cancel an approved claim, repair documents | no | yes | no | no |
| Accept or revoke a loss | no | yes | no | no |
| See claim amounts and bills | no | yes | yes | no |
| Post the credit note | no | no | yes | no |
| Validate the return transfer | yes | yes | no | no |
| Delete a claim | own drafts | own drafts | no | no |

The groups build on Odoo's own: the clerk is an inventory user, the approver is also a purchase user, the accountant is
an invoicing user.

## Requirements, tests and demo

Tests are in [addons/dock_claim/tests](../addons/dock_claim/tests). Demo steps refer to
[demo-script.md](demo-script.md).

| Requirement | Tests | Demo |
| --- | --- | --- |
| Complete path to the native documents | `test_reference_case_reaches_native_documents`, tours in `test_ui.py` | 2 to 7 |
| R1 no double credit | `test_manual_credit_note_between_submission_and_approval_blocks_a_double_credit`, `TestConcurrency` | |
| R2 only missing goods | `test_shortage_boundary`, `test_goods_on_an_open_backorder_are_late_not_missing`, `test_goods_arriving_between_submission_and_approval_block_the_credit` | 4 |
| R3 only received goods go back | `test_damaged_units_cannot_exceed_what_was_received`, `test_native_return_reduces_what_can_be_claimed`, `test_receipt_steps.py` | |
| R4 four eyes | `test_nobody_approves_their_own_claim`, `test_administrator_is_no_exception` | |
| R5 all or nothing | `test_failure_after_the_return_was_created_leaves_nothing_behind`, `test_repair_without_damage_creates_nothing` | |
| R6 derived settlement | `test_resetting_the_credit_note_reopens_the_claim` | 7 |
| R7 payment hold | `test_disputed_amount_cannot_be_paid`, `test_payment_entered_by_hand_cannot_settle_the_disputed_amount` | 3 |
| R8 companies | `test_multi_company.py` | |
| R9 amounts | `test_clerk_never_sees_amounts`, `test_report_url_follows_the_same_access_rules` | 2, 8 |
| Rejection, correction, cancellation | `test_rejection_needs_a_reason_and_frees_the_units`, `test_correction_route`, `test_cancelling_an_approved_claim_cancels_open_documents` | |
| Partial acceptance and accepted loss | `test_supplier_accepts_only_a_part`, `test_loss.py` | |
| Deadlines | `test_late_claim_is_only_approved_as_a_reasoned_exception`, `TestDeadlineCron` | |
| Figures match the records | `test_cards_reconcile_with_the_records_they_open` | 1 |
| Claim notice | `test_report.py` | 5 |
