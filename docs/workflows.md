# Workflows

## From receipt to settlement

```mermaid
flowchart TB
    R[Receipt is validated] --> Q{All billed<br/>goods good?}
    Q -->|yes| E[Nothing to do]
    Q -->|no| D[Clerk drafts a claim<br/>problem, quantity, serial numbers, photo]
    L[List of unclaimed shortages] --> D
    D -->|submit| S[Units reserved on bill lines<br/>disputed part on hold]
    S --> A{Approver}
    A -->|request changes| D
    A -->|reject| X[Units are free again]
    A -->|approve| T{Asked for}
    T -->|credit note| C[Draft credit note<br/>missing and damaged units]
    T -->|replacement| N[Expected receipt<br/>missing and damaged units]
    A -->|approve| B[Return transfer<br/>damaged and wrong units only]
    C -->|accountant posts| F[Settled]
    N -->|goods arrive| F
    B -->|clerk ships| F
```

The states and who may trigger each step are in the [product brief](product-brief.md#states).

## Two people claim the same goods

```mermaid
sequenceDiagram
    actor A as Clerk A
    actor B as Clerk B
    participant O as Odoo
    participant P as PostgreSQL
    A->>O: submit 10 missing
    O->>P: lock order line, revision + 1, reserve
    B->>O: submit the same 10
    O->>P: lock the same order line
    Note over P: B waits
    O->>P: A: balance is 0, commit
    P-->>O: B: serialization failure
    O->>P: B again, on a fresh snapshot
    O->>P: reserve, balance is negative
    O-->>B: 10 units are claimed as missing, but only 0 are
```

## A payment and a claim at the same moment

```mermaid
sequenceDiagram
    actor C as Clerk
    actor A as Accountant
    participant O as Odoo
    participant P as PostgreSQL
    A->>O: pay the bill in full
    Note over O,P: reads the bill, sees no claim yet
    C->>O: submit the claim
    O->>P: reserve units, touch the bill row, commit
    O->>P: payment writes the open balance of the bill
    P-->>O: serialization failure
    O->>P: payment again, on a fresh snapshot
    O-->>A: refused, 33.00 is under an open claim
```

The other order works as well: the payment is first, the claim is repeated and accepted, and its credit note becomes a
credit with the supplier. Both are in [`test_concurrency.py`](../addons/dock_claim/tests/test_concurrency.py).

## Something goes wrong during an approval

```mermaid
sequenceDiagram
    actor A as Approver
    participant O as Odoo
    participant P as PostgreSQL
    A->>O: approve
    O->>P: return transfer
    O->>P: draft credit note
    Note over O: error, or the worker is killed
    P->>P: roll back everything
    A->>O: approve again
    O->>P: return transfer and credit note, commit
```

The tests stop the approval after the return, after the credit note, and by ending the database connection. Each time
nothing is left, and the next click creates each document once.

## Goods arrive after all

| When they arrive | What happens |
| --- | --- |
| Before the submission | The claim is refused, the units are not missing |
| Between submission and approval | The approval is refused with the current quantities |
| Between approval and posting of the credit note | The posting is refused |
| After the credit note was posted | The approver gets an activity. The supplier may bill these units again |
