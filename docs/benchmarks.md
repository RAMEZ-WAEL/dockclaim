# Benchmarks

Three volumes of purchase order lines, one machine, synthetic data. `make bench` repeats everything in about 15 minutes and
writes the tables, the slowest statements and the query plans to `.artifacts/bench.txt`.

![Work on one claim: median times at 10,000, 100,000 and 500,000 order lines](img/bench-steps.svg)

![Screens that look at every order line](img/bench-lists.svg)

## Results

Median of 3 to 7 runs in milliseconds, and the number of SQL queries.

| Operation | 10,000 lines | 100,000 lines | 500,000 lines | Queries |
| --- | ---: | ---: | ---: | ---: |
| Quantity guard, claim with 10 lines | 30 | 30 | 23 | 11 |
| Create a claim with 10 lines | 35 | 34 | 39 | 24 |
| Submit it | 96 | 101 | 102 | 62 |
| Approve it: return and credit note | 558 | 663 | 842 | 306 |
| Claim notice, PDF | 2,257 | 3,000 | 2,230 | 49 |
| Claim settlement, PDF | 2,291 | 2,224 | 2,239 | 49 |
| Shortage list, first page | 35 | 140 | 749 | 2 |
| Shortage list, count | 32 | 158 | 1,005 | 1 |
| Overview, all figures | 99 | 428 | 2,273 | 25 |
| Supplier analysis, first page | 57 | 526 | 2,508 | 2 |
| Exposure statement, page content | 116 | 517 | 2,953 | 26 to 29 |
| Exposure statement, PDF | 2,512 | 4,407 | 14,373 | 41 to 44 |

| | 10,000 lines | 100,000 lines | 500,000 lines |
| --- | ---: | ---: | ---: |
| Short lines found | 59 | 527 | 2,615 |
| Claims | 145 | 1,393 | 6,961 |
| Database size | 95 MB | 417 MB | 1,820 MB |
| Peak memory of the Odoo process | 156 MB | 160 MB | 200 MB |

## What it means

- **The rules cost the same at every volume.** The guard reads the balances of the claimed lines through indexes. 306
  queries for an approval are mostly Odoo's own: confirming a transfer and creating a credit note.
- **Lists grow with the data.** The overview has to look at every order line that could be short, and at every bill of the
  last twelve months. With half a million lines that takes 2.3 seconds.
- **The exposure PDF grows with the open claims.** At 500,000 lines it lists thousands of them, and wkhtmltopdf needs most
  of the 14 seconds to lay out the pages.

## Two decisions, and what they are worth

| Shortage list, count | 10,000 lines | 100,000 lines | 500,000 lines |
| --- | ---: | ---: | ---: |
| Exact balance of every line | 364 | 3,031 | 12,615 |
| As shipped | **32** | **158** | **1,005** |
| As shipped, but with PostgreSQL's JIT on | 142 | 2,124 | 2,900 |

- **A cheap condition first.** `may_be_short` compares two stored columns and drops most lines before the exact balance is
  calculated. The benchmark stops if the fast and the complete list differ, and `test_prefilter_never_hides_a_shortage`
  compares them through every document state.
- **JIT off.** PostgreSQL compiles the query because it looks expensive, and compiling takes longer than running it. The
  Compose files set `jit=off`. **Your own server needs the same setting.**

The measurement also changed the code. The exposure statement first calculated the supplier rate as well and did not use
it, and the overview read the balances twice. Both are gone.

## Method and limits

| | |
| --- | --- |
| Machine | AMD Ryzen 7 2700X, 16 threads, 23 GB memory, shared with other work (load 8 at the start) |
| Limits | 4 processors each. 5 GB memory for PostgreSQL, 3 GB for Odoo |
| Versions | Odoo 19.0-20261215, PostgreSQL 16.15 with `shared_buffers` 128 MB, Python 3.12.3, wkhtmltopdf 0.12.6.1 |
| Data | The demo documents, copied in SQL. One round in 50 keeps its shortages and claims, in the others everything arrived |
| Business steps | Run on an order that went through the native buttons, as the clerk or the approver, and are rolled back |
| Cache | The ORM cache is emptied before every run. The database is in memory, so **reading from a disk was not measured** |

One user at a time, no web server and no network. These are figures to compare volumes and decisions, not a promise for
another machine.
