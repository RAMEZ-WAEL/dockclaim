# DockClaim

**An Odoo 19 addon that gets money back for goods a supplier billed but delivered short, damaged or wrong.**

![Overview with the money at risk, open decisions and recovered value](docs/img/overview.png)

A supplier bills 100 units. The dock counts 90, and 5 of them are broken. Odoo has a receipt, a return and a vendor credit
note, but nothing connects them, so the bill is easily paid in full. With DockClaim the dock clerk raises a claim on the
receipt, a buyer approves it, and Odoo creates the return and the credit note together. Until the credit note is posted,
the disputed part of the bill cannot be paid.

## Quick start

You need Linux with Docker, the Compose plugin and about 10 GB of free disk space.

```sh
make doctor        # checks the prerequisites, picks a free port
make demo          # builds, seeds two companies, prints the address
make credentials   # shows the demo logins
```

`make demo` can be repeated: it keeps the data. `make stop` stops the demo, `make clean` deletes it after a confirmation.
Everything listens on 127.0.0.1 and no e-mail leaves the machine. All names and figures in the demo are invented.

| Login | Role |
| --- | --- |
| `clerk` | Dock clerk: raises claims, sees no amounts |
| `approver` | Buyer: decides on claims |
| `accountant` | Posts credit notes, works in both companies |
| `employee` | No claim role, is refused |
| `clerk.south`, `approver.south` | The second company |

The [three-minute walkthrough](docs/demo-script.md) shows the main path, a refused payment and a refused approval. There is
also a [silent recording](docs/img/main-flow.mp4) of it.

| The server refuses to approve goods that arrived later | The native credit note after approval |
| --- | --- |
| ![Blocked approval](docs/img/blocked-approval.png) | ![Vendor credit note](docs/img/vendor-credit-note.png) |
| **The disputed part of the bill cannot be paid** | **Settled, because both documents are done** |
| ![Payment hold](docs/img/payment-hold.png) | ![Settled claim](docs/img/settled-claim.png) |

## How it works

```mermaid
flowchart LR
    R[Receipt<br/>90 of 100] --> C[Claim<br/>10 missing, 5 damaged]
    B[Vendor bill<br/>100 units] --> C
    C -->|submit| H[Units reserved<br/>payment on hold]
    H -->|approve| T[Return transfer<br/>5 units]
    H -->|approve| N[Vendor credit note<br/>15 units]
    T --> S[Settled]
    N --> S
```

What makes it more than a status field:

- **No unit is credited twice.** The balance is verified under a row lock inside the transaction, also when two people
  click at the same moment or someone credits the bill by hand. [How](docs/adr/0001-verify-balances-after-reserving.md)
- **Settled means settled.** The status is calculated from the return and the credit note. If one is cancelled, the claim
  reopens and can repair itself. [Why](docs/adr/0002-derive-settlement-from-documents.md)
- **Late is not missing.** Goods on an open backorder cannot be claimed.
- **Four eyes.** Nobody approves their own claim, and rules are enforced on the server, not by hiding buttons.
- **Real purchasing cases.** Several bills per order, units of measure, currencies, partial acceptance, supplier deadlines.

## Tests

```sh
make verify    # static checks, tests, and install / update / uninstall, in parallel
make mutants   # removes safeguards one by one and expects a test to fail
make bench     # times the balance query on about 100,000 order lines
make screenshots  # clicks through the demo script in a fresh stack and takes the pictures
make package      # builds and inspects the source ZIP from the last commit
```

The results of the last run are in [docs/verification.md](docs/verification.md). The most telling tests:

- [test_concurrency.py](addons/dock_claim/tests/test_concurrency.py): two committed PostgreSQL transactions compete
- [test_access.py](addons/dock_claim/tests/test_access.py): direct calls, forged values and context keys, per role
- [test_settlement.py](addons/dock_claim/tests/test_settlement.py): everything that can happen to the documents later
- [test_ui.py](addons/dock_claim/tests/test_ui.py): tours in a real browser, one at phone width

## Documentation

| | |
| --- | --- |
| [Product brief](docs/product-brief.md) | Actors, rules, states, permissions, requirement-to-test map |
| [Architecture](docs/architecture.md) | Data model, approval sequence, security layers |
| [Selection](docs/selection.md) | Market sample, compared ideas, existing modules |
| [Sample claim notice](docs/sample-claim-notice.pdf) | The PDF a supplier receives |

## Limitations

- The payment hold works when a payment is matched to a bill, whichever way that happens. Money sent to a supplier without
  naming a bill cannot be recognised. A grouped payment that includes a disputed bill may be refused as a whole.
- A claim needs a validated receipt and goods that were billed. Kits are refused with a message.
- With receipts in two or three steps, returns leave from where the goods are. A shortage found in a later step needs the
  receipt to be corrected first.
- Deadlines count in UTC days.
- The speed was measured on synthetic data on one machine. PostgreSQL's JIT is off in the Compose files. With JIT on, the
  shortage list is much slower at that volume.
- The GitHub Actions workflow was checked with actionlint, and its commands were run locally. It has not run on GitHub.

## Troubleshooting

| Problem | Solution |
| --- | --- |
| `port ... is in use` | Change `HTTP_PORT` in `.env` and run `make demo` again |
| `the Docker daemon is not reachable` | Start Docker, or add your user to the `docker` group |
| Odoo does not become healthy | `make logs` shows the server log |
| You want a fresh demo | `make clean`, then `make demo` |

## License

All rights reserved. The images are built from the official `odoo` and `postgres` images; Odoo, its
libraries and the test tools keep their own licenses and are not part of this repository.

