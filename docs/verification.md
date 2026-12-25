# Verification

Local runs on 2026-12-25 at revision `1de7698`. After that the addon and its tests did not change, only documentation,
`make demo`, one line of the CI workflow and where the test containers keep their files (see below). Every command creates its own disposable database. The logs stay in `.artifacts/`, which is not part of the repository.

**Environment:** Linux x86-64, 16 threads, 23 GB memory, shared with other work. Docker 29.10.1, Compose 5.8.1, Odoo
19.0-20261215 (image digest in [docker/Dockerfile](../docker/Dockerfile)), PostgreSQL 16.15, Python 3.12.3, Chromium
131.0.6778.33, wkhtmltopdf 0.12.6.1.

## Results

| Command | Result |
| --- | --- |
| `make verify` | Passed: the next three lines |
| `make lint` | 7 of 7 checks |
| `make test` | 190 tests: 190 passed, 0 failed, 0 errors, 0 skipped |
| `make lifecycle` | 4 of 4 checks: seeding twice, update, uninstall, translation template |
| `make mutants` | 42 of 42 removed safeguards were caught by a test |
| `make upgrade` | Passed: 19.0.1.0.0 with its demo data to 19.0.2.0.0, no warning, no existing value changed |
| `make a11y` | Passed: no serious or critical finding in DockClaim's own elements, every card works with the keyboard |
| `make bench` | Three volumes, see [benchmarks.md](benchmarks.md) |
| `make screenshots` | The complete demo script and all screens of this documentation, no browser error |
| `make package`, then the documented steps from the unpacked ZIP | The rehearsals found two problems, see below. The result for the final ZIP cannot be inside it and is kept next to it |
| GitHub Actions | **Not run on GitHub**, because nothing was published. See below |

`make test` fails on an error, a failed assertion, a skipped test, a warning of the addon, or when the number of executed
tests differs from the number of tests in the source.

## Acceptance checks

| Check | Evidence |
| --- | --- |
| Quantities and money | `TestReferenceCase` follows 100 billed, 90 received, 5 damaged through every document and the ledger. `test_scenarios.py` covers units of measure, currencies, discounts, taxes, surplus and several receipts and bills |
| Payments | `test_payments.py`: one bill, several, instalments, early payment discount, later matching, payments without a bill |
| Replacement goods | `test_replacement.py`, `test_receipt_steps.py` |
| Native documents | `test_settlement.py`: whatever happens later to a return or a credit note |
| Transactions | `test_concurrency.py`: 16 tests with committed transactions in competition, a killed connection, and failures after the return and after the credit note |
| Authorization | `test_access.py`, `test_multi_company.py`: every role, direct calls, forged values, mixed companies |
| Reports | `test_report.py`, `test_statements.py`: figures, access, long names, many pages. The samples were inspected by eye |
| Overview | `test_overview.py` compares every figure with the records it opens |
| User interface | `test_ui.py`: tours in Chromium, one at phone width |

## Accessibility

axe-core 4.14.1 scanned 8 screens as 3 roles at 2 sizes against WCAG 2.2 A and AA. It first found grey text with a contrast
of 4.3 instead of 4.5, which is fixed. What remains in DockClaim's screens is minor and comes from Odoo's cards and list
headers. Odoo's own navigation bar, chatter and lists have serious findings that an addon cannot fix. No screen reader was
used, and no person with a disability tested it.

## GitHub Actions

The workflow ran locally with [act](https://github.com/nektos/act), directly on this machine and not in GitHub's image. The
jobs `lint`, `test` and `lifecycle` completed their `make` steps. The job `mutants` was not run that way. Two things came out:

- The logs would never have been uploaded, because the action skips hidden folders. Fixed.
- After that the action found the files, but act's own storage could not receive them. **The upload is therefore not
  verified.**

## The phone tour that failed once

In a run of the last release, the phone tour stopped before it had begun: Chromium did not answer within the ten seconds
Odoo allows.

| Experiment | Result |
| --- | --- |
| 32 runs with 16, 2, 1 and half a processor | All passed, but the critical step sometimes took 6 to 8 instead of 0.6 seconds |
| 2 runs with 20 disk writes per second for the container | **Both failed with the same message at the same step** |
| 12 runs with 16 and 1 processors after the change | All passed |

So the tour itself is fine, and a slow disk is enough to cause the failure. The test containers now keep Chromium's profile
in memory, and no time limit was raised. The experiment with the slow disk was not repeated after the change, because the
limit slowed down the whole machine. That the change prevents the failure is therefore likely, but not proven.

## What the release rehearsal found

- **`make demo` over an existing demo ran the old code.** The database was updated and the command reported success, but
  the screens were those of 19.0.1.0.0. The Odoo image declares the addon folder as a volume, and Compose passes such a
  volume on to the next container. It is now removed first, and `make demo` fails when the running files differ from the
  folder.
- **The demo walk stopped in two of three rehearsals**, each time because a different page did not finish within 30
  seconds. Eight repetitions of the same code passed, and so did 160 loads of one of the two pages (at most 3.3 seconds),
  so the failure could not be reproduced at will. The likely cause is the disk: other projects on this machine share it,
  and Linux reported that at times programs waited for it 92 % of the time. Odoo's sessions and files and the recording of
  the film were still on that disk. They are now in memory, two walks passed since, and no time limit was raised. **This is
  likely, but not proven.** If it happens again, the walk now prints the requests the page was waiting for.

## Not covered

- Odoo Enterprise. Payments without a journal entry were tested by preparing a payment in that state.
- Real users, real suppliers, a production database, and more than two transactions at the same time.
- Databases on a cold disk.
