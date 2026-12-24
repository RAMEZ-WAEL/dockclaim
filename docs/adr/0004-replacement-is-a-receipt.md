# ADR 4: A replacement is a receipt on the same order line

Status: accepted

## Context

Some suppliers send the goods again instead of a credit note. The claim then needs another outcome, without a second rule
for what is billed, received and claimable.

## Decision

The approval creates an ordinary incoming transfer on the original purchase order lines, with a link to the claim line.

- The units count as *expected*, like an open backorder, so the shortage list does not offer them again.
- The bill stays. When the units arrive, received and billed match, and the hold on them ends.
- An approver can switch between credit note and replacement while the claim is open. Units that already arrived are kept.
  Only open documents of the old outcome are cancelled, and only what is still open gets new ones.

## Alternatives

| Alternative | Why not |
| --- | --- |
| Odoo's **Return for Exchange** | It creates the replacement from the return. Goods that never arrived have no return |
| A new purchase order at price zero | Received and billed quantities of the first order would never match |
| Credit note and a new order | Correct for the books, but the supplier did not issue a credit note |

## Consequences

- The balance query needed one more term, not a second query.
- A replacement through a two-step receipt creates a follow-up transfer. The link is removed from that copy, otherwise the
  same units would count twice (`models/stock_rule.py`).
