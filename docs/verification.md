# Verification

Local runs on 2026-12-24 at revision `574d889`. Later commits change documentation only. Each command creates its own
disposable database, and logs stay in `.artifacts/`, which is not part of the repository.

**Environment:** Linux x86-64, 16 threads, 23 GB memory, shared with other work. Docker 29.10.1, Compose 5.8.1, Odoo
19.0-20261215 (image digest in [docker/Dockerfile](../docker/Dockerfile)), PostgreSQL 16.15, Python 3.12.3, Chromium
131.0.6778.33, wkhtmltopdf 0.12.6.1.

## Results

| Command | Result | Log |
| --- | --- | --- |
| `make verify` | passed: lint, tests and lifecycle below | `verify-*.log` |
| `make lint` | 7 of 7 checks passed | `verify-lint.log` |
| `make test` | 115 tests: 115 passed, 0 failed, 0 errors, 0 skipped, 0 not executed | `verify-test.log` |
| `make lifecycle` | 4 of 4 checks passed | `verify-lifecycle.log` |
| `make mutants` | 22 of 22 removed safeguards were caught by a test | |
| `make bench` | see below | `bench.txt` |
| `make screenshots` | complete demo script clicked through, no browser error | `media/` |
| `make package`, then `doctor`, `demo`, `verify`, `stop` from the unpacked ZIP | passed, with its own project name, port and volumes | |
| GitHub Actions workflow | **not run on GitHub.** Checked with actionlint, and its commands were run locally | |

The test command fails on an error, a failed assertion, or when the number of executed tests differs from the number of
tests in the source.

## Acceptance checks

| Check | Result | Evidence |
| --- | --- | --- |
| Installation | PASS | `make lifecycle`: install without demo data, separate seed, second seed changes nothing, module update keeps the data, uninstall keeps native documents. Restart: claims, orders, bills and transfers were identical before and after `make stop` and `make demo` |
| Business logic | PASS | `test_workflow.py`, `test_loss.py`: success, rejection, correction, limits, invalid transitions, cancellation |
| Native integration | PASS | `test_settlement.py`, `test_receipt_steps.py`: links, quantities, states and amounts of returns and credit notes |
| Authorization | PASS | `test_access.py`, `test_multi_company.py`: every role, direct calls and writes, ordinary employee, mixed companies |
| Reliability | PASS | `test_concurrency.py`: committed transactions in competition. `test_workflow.py`: injected failure leaves nothing behind |
| User interface | PASS | `test_ui.py`: success, blocked approval and denied access in Chromium, one tour at phone width |
| Reporting | PASS | `test_overview.py` reconciles every card with its records. `test_report.py` renders the PDF and checks access. The sample was inspected by eye |
| Quality | PASS | `make lint`, a query-count test in `test_performance.py`, no warning or error in the demo server log after a restart |
| Hosted CI | NOT RUN | Nothing was published |

## Speed

100,020 purchase order lines, 135,051 bill lines and 120,024 stock moves, created by copying the demo data. 1,007 of the
lines are short. Median of five runs, on the machine above.

| Operation | Time |
| --- | --- |
| All shortages, balances calculated for every line | 3,013 ms |
| All shortages, as shipped | **141 ms** |
| All shortages, as shipped but with PostgreSQL's JIT on | 1,951 ms |
| Complete overview | 146 ms |
| Complete quantity check of one claim | 12 ms |

The result needs both the prefilter and `jit=off`, which is set in the Compose files. Another database server needs the
same setting.

## Seen once

In one earlier run on a heavily loaded machine, the phone tour stopped because Chromium did not answer within ten seconds,
before the tour had begun. It did not happen again in later runs. The cause was not proven.
