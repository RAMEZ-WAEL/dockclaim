# ADR 1: Reserve first, then verify the balance under a row lock

Status: accepted

## Context

Two clerks can claim the same missing units at the same moment. An accountant can credit the bill by hand while an
approver decides. Each request alone looks correct. Together they would credit goods twice.

Odoo runs PostgreSQL transactions at `REPEATABLE READ`. A transaction keeps the snapshot it started with. If it waits for
`SELECT ... FOR UPDATE` and then gets the lock, it still reads the old quantities. The usual "lock, check, write" is
therefore not enough.

## Decision

Every transition that takes units does this in one transaction:

1. Lock the affected purchase order lines in id order and increase a revision number on them
   (`purchase.order.line._dock_claim_lock`).
2. Write the reservation.
3. Read the balances, which now include it, and raise an error if one is negative (`dock.claim._check_quantities`).

Step 1 writes to the row, so PostgreSQL refuses the waiting transaction with a serialization error instead of letting it
continue on old data. Odoo then repeats that request on a fresh snapshot, and step 3 gives the user a clear message.
Native receipts and bills update the same order line, so they conflict as well.

A unique partial index allows one active credit note per claim and bill. It is a second barrier below the ORM.

## Alternatives

| Alternative | Why not |
| --- | --- |
| Check before writing | Correct only without a second user |
| `FOR UPDATE` without the write | Lets the waiting transaction use its old snapshot |
| `SERIALIZABLE` for these requests | Odoo sets the isolation level per cursor. Changing it affects unrelated code |
| Advisory locks | Native documents would not take them, so a manual credit note could still slip through |

## Consequences

- The rule is written once and holds for claims, manual credit notes, late receipts and losses.
- One competing request is repeated, which costs time. Claims on the same order line at the same moment are rare.
- The tests need real, committed transactions. `test_concurrency.py` holds the first one open until the second one waits,
  and checks that the second ran exactly twice. Removing the row update makes those tests fail (`make mutants`).
