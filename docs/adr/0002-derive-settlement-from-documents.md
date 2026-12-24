# ADR 2: Store the decision, derive the settlement

Status: accepted

## Context

After approval the claim depends on documents other people work with: a transfer in Inventory and a credit note in
Accounting. They can be cancelled, deleted, reset to draft, shipped partly or posted for a smaller amount, without opening
the claim. A status that is set by a button would soon say "Settled" while the money is still missing.

## Decision

Two fields instead of one:

- `workflow_state` stores what a person decided. Only workflow methods write it.
- `state` is computed and stored. It becomes `settled` when every return move is done and every credit note is posted, and
  falls back to `approved` when that stops being true.

`document_state` tells whether something is missing. **Repair Documents** calls the same `_ensure_documents()` as the
approval. It compares the approved quantities with the active documents and creates only the difference, so calling it
again changes nothing.

The link from claim to bill is a small ledger, `dock.claim.allocation`: which claim line takes how many units from which
bill line. It keeps the price of every unit when an order has several bills, and shows which bill is under dispute.

## Alternatives

| Alternative | Why not |
| --- | --- |
| A "Settle" button | Correct only until someone touches a document |
| Overriding every method of transfers and moves to push a status | Many entry points, easy to miss one |
| A nightly job that compares | Wrong until the job runs |
| Creating documents only once and never repairing | One deleted draft blocks the claim for ever |

## Consequences

- The status is right without anyone maintaining it, and lists can filter on it because it is stored.
- The compute dependencies cross three apps. They need tests for every way a document can change, see
  `test_settlement.py`.
- A credit note for fewer units settles the claim. The refused units appear as unclaimed again, and an approver either
  claims them again or accepts the loss.
