"""Install the addon in a fresh database and run its tests, split over parallel databases.

Fails on errors, failed assertions, skipped tests, warnings from the addon, and when the number of executed tests
differs from the number of tests in the source, so splitting can never hide a test.
"""

import ast
import concurrent.futures
import pathlib
import re
import shutil
import sys
import time

from odoo_runner import ADDONS, SUMMARY, WORKERS, install_template, odoo, recreate_database

TEMPLATE = "dockclaim_test"
ARTIFACTS = pathlib.Path("/artifacts")
# Balanced by duration. Browser and PDF tests stay together: the first of them builds the web assets.
GROUPS = [
    ["TestUi", "TestUiPhone", "TestClaimNotice", "TestReportAccess", "TestStatementLayout"],
    ["TestWorkflow", "TestOverview", "TestStatements"],
    ["TestSettlement", "TestPerformance", "TestPayments", "TestReplacement"],
    ["TestScenarios", "TestReferenceCase", "TestTrackedGoods", "TestDaysToSettle", "TestConcurrency"],
]


def discover():
    """Number of test methods per class, read from the source."""
    return {
        node.name: sum(isinstance(item, ast.FunctionDef) and item.name.startswith("test_") for item in node.body)
        for path in (ADDONS / "dock_claim/tests").glob("test_*.py")
        for node in ast.parse(path.read_text()).body
        if isinstance(node, ast.ClassDef)
    }


def problems_in(log, status):
    found = [f"Odoo exited with status {status}"] if status else []
    for line in log.splitlines():
        if re.search(r" (ERROR|CRITICAL) ", line) or (" WARNING " in line and "dock_claim" in line):
            found.append(line[:400])
        elif re.search(r": skipped|SkipTest", line):
            found.append(f"skipped: {line[:400]}")
    return found


def run_group(number, tags):
    database = f"{TEMPLATE}_{number}"
    recreate_database(database, TEMPLATE)
    start = time.monotonic()
    status, log = odoo(database, "--test-tags", tags, "--screenshots=/artifacts/tours")
    (ARTIFACTS / f"test-{number}.log").write_text(log)
    summary = SUMMARY.search(log)
    failed, errors, total = map(int, summary.groups()) if summary else (0, 0, 0)
    problems = problems_in(log, status)
    if not total:
        problems.append("no test ran")
    if problems:
        details = re.findall(r"(?:ERROR|FAIL): Test.*?(?=\n\d{4}-\d\d-\d\d )", log, re.DOTALL)
        problems += [detail[-2500:] for detail in details]
    print(f"group {number}: tests={total} failed={failed} errors={errors} {time.monotonic() - start:.0f}s  {tags}")
    return total, failed, errors, problems


def main():
    for old in ARTIFACTS.glob("test*.log"):
        old.unlink()
    shutil.rmtree(ARTIFACTS / "tours", ignore_errors=True)
    if len(sys.argv) > 1:
        expected, tag_groups = None, sys.argv[1:]
    else:
        tests = discover()
        assigned = {name for group in GROUPS for name in group}
        groups = [*GROUPS, sorted(tests.keys() - assigned)]
        expected = sum(tests.values())
        tag_groups = [",".join(f"/dock_claim:{name}" for name in group) for group in groups]

    start = time.monotonic()
    status, log = install_template(TEMPLATE)
    (ARTIFACTS / "test-install.log").write_text(log)
    problems = problems_in(log, status)
    if problems:
        sys.exit("FAIL: installation\n" + "\n".join(problems))
    print(f"installed in {time.monotonic() - start:.0f}s, running {len(tag_groups)} groups, {WORKERS} at a time")

    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(run_group, range(1, len(tag_groups) + 1), tag_groups))
    total, failed, errors = (sum(result[index] for result in results) for index in range(3))
    problems = [problem for result in results for problem in result[3]]
    if expected is not None and total != expected:
        problems.append(f"the source has {expected} tests, but {total} ran")
    print(f"tests={total} failed={failed} errors={errors} duration={time.monotonic() - start:.0f}s")
    if problems:
        sys.exit("FAIL\n" + "\n".join(problems))
    print("PASS")


main()
