# DockClaim

[![CI](https://github.com/RAMEZ-WAEL/dockclaim/actions/workflows/ci.yml/badge.svg)](https://github.com/RAMEZ-WAEL/dockclaim/actions/workflows/ci.yml)

**An Odoo 19 addon that gets money back for goods a supplier billed but delivered short, damaged or wrong.**

![From the missing goods to the settled claim, as clerk, buyer and accountant](docs/img/main-flow.gif)

A supplier bills 100 units. The dock counts 90, and 5 of them are broken. Odoo has a receipt, a return and a vendor credit
note, but nothing connects them, so the bill is easily paid in full. With DockClaim the dock clerk raises a claim on the
receipt, a buyer approves it, and Odoo creates the return and the credit note together. 5 units go back, 15 are credited,
and until then the disputed part of the bill cannot be paid.

**Short on time?** [The film above in full size](docs/img/main-flow.mp4) · [the case study](docs/case-study.md) ·
[what the tests prove](docs/verification.md)

![Overview with the money at risk, open decisions and recovered value](docs/img/overview.png)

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

The [three-minute walkthrough](docs/demo-script.md) shows the main path, a refused payment and a refused approval.
Installing the addon in your own Odoo is described in [installation.md](docs/installation.md).

| The server refuses to approve goods that arrived later | The native credit note after approval |
| --- | --- |
| ![Blocked approval](docs/img/blocked-approval.png) | ![Vendor credit note](docs/img/vendor-credit-note.png) |
| **The disputed part of the bill cannot be paid** | **Settled, because both documents are done** |
| ![Payment hold](docs/img/payment-hold.png) | ![Settled claim](docs/img/settled-claim.png) |
| **Exactly the broken serial numbers go back** | **Which supplier is the problem?** |
| ![Serial numbers](docs/img/serial-numbers.png) | ![Supplier discrepancies](docs/img/supplier-discrepancies.png) |

## How it works

```mermaid
flowchart LR
    R[Receipt<br/>90 of 100] --> C[Claim<br/>10 missing, 5 damaged]
    B[Vendor bill<br/>100 units] --> C
    C -->|submit| H[Units reserved<br/>payment on hold]
    H -->|approve| T[Return transfer<br/>5 units]
    H -->|approve| N[Vendor credit note<br/>or replacement goods<br/>15 units]
    T --> S[Settled]
    N --> S
```

What makes it more than a status field:

- **No unit is credited twice.** The balance is verified under a row lock inside the transaction, also when two people
  click at the same moment or someone credits the bill by hand. [How](docs/adr/0001-verify-balances-after-reserving.md)
- **Settled means settled.** The status is calculated from the return and the credit note. If one is cancelled, the claim
  reopens and can repair itself. [Why](docs/adr/0002-derive-settlement-from-documents.md)
- **Late is not missing.** Goods on an open backorder cannot be claimed.
- **The undisputed part stays payable.** For one bill, several bills, instalments and payments that are matched later.
  [What is guaranteed, and what is not](docs/accounting-flow.md#what-the-payment-hold-guarantees)
- **Four eyes.** Nobody approves their own claim, and rules are enforced on the server, not by hiding buttons.
- **Real purchasing cases.** Serial numbers, replacement goods, surplus deliveries, several bills per order, units of
  measure, currencies, discounts, tax-included prices, partial acceptance, supplier deadlines.

Odoo Enterprise has 3-way matching, which warns before a bill is paid. DockClaim starts after the warning: it gets the
money back. The [case study](docs/case-study.md#what-standard-odoo-gives-and-what-it-does-not) compares them.

## Tests

```sh
make verify    # static checks, tests, and install / update / uninstall, in parallel
make mutants   # removes safeguards one by one and expects a test to fail
make a11y      # scans every screen as every role with axe-core, and uses the overview by keyboard
make upgrade   # installs an older release with data, updates it, compares every record (ZIP=<package>)
make bench     # times lists, approvals and reports with up to 500,000 order lines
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
| [Case study](docs/case-study.md) | The problem, the hard parts, bugs worth telling |
| [Product brief](docs/product-brief.md) | Actors, rules, states, permission matrix, requirement-to-test map |
| [Accounting flow](docs/accounting-flow.md) | The reference case with journal entries, guarantees of the payment hold |
| [Workflows](docs/workflows.md) | Diagrams of the process, races and failures |
| [Architecture](docs/architecture.md) | Database diagram, approval sequence, security layers, decision records |
| [Figures](docs/metrics.md) | Definition of every number on the overview |
| [Benchmarks](docs/benchmarks.md) | Speed, queries and memory at three data volumes |
| [Installation](docs/installation.md) | Demo, own Odoo, update, uninstall, troubleshooting |
| [Verification](docs/verification.md) | Results of the last complete run |
| [Selection](docs/selection.md) | Compared ideas and existing modules |
| Sample PDFs | [Claim notice](docs/sample-claim-notice.pdf), [settlement](docs/sample-claim-settlement.pdf), [exposure and aging](docs/sample-exposure.pdf) |
| [Changelog](CHANGELOG.md) | What changed between the releases |

## Limitations

- The payment hold covers what is recorded in Odoo. A payment that names no bill is reported, not refused, and a transfer
  made only at the bank is invisible.
- A claim needs a validated receipt and goods that were billed. Kits are refused with a message, because they are billed
  as one product and received as several.
- Payments without a journal entry exist only in Odoo Enterprise. The hold covers them, but it was tested in Community.
- With receipts in two or three steps, returns leave from where the goods are. A shortage found in a later step needs the
  receipt to be corrected first.
- Deadlines count in UTC days.
- The speed was measured on synthetic data on one machine, with the database in memory. PostgreSQL's JIT is off in the
  Compose files. With JIT on, the shortage list is several times slower.
- DockClaim's own screens were scanned for accessibility. Odoo's navigation, chatter and lists have findings of their own.
- The GitHub Actions workflow was checked with actionlint, and its commands were run locally. It has not run on GitHub.

## How this was built

used in production.

The design decisions, the measurements and the checks are written down in [docs](docs/), so you can judge the result
yourself.

## Copyright

Copyright (c) 2026 Ramez Wael. All rights reserved. The code is published for viewing as a portfolio project. The images
are built from the official `odoo` and `postgres` images; Odoo, its libraries and the test tools keep their own licenses
and are not part of this repository.
