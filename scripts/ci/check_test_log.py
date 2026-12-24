"""Decide whether an Odoo test run is good, from its log and exit status."""

import re
import sys
from pathlib import Path

log = Path(sys.argv[1]).read_text(errors="replace")
exit_status = int(sys.argv[2])

summary = re.search(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests when loading", log)
skipped = re.findall(r"skipped .*|SkipTest.*", log)
bad_lines = [line for line in log.splitlines() if re.search(r" (ERROR|CRITICAL) ", line)]
custom_warnings = [line for line in log.splitlines() if " WARNING " in line and "dock_claim" in line]

if not summary:
    sys.exit("FAIL: no test summary found. The run stopped early or no test was discovered.")
failed, errors, total = map(int, summary.groups())
print(f"tests={total} failed={failed} errors={errors} skipped={len(skipped)} exit_status={exit_status}")

problems = []
if exit_status:
    problems.append(f"Odoo exited with status {exit_status}")
if failed or errors:
    problems.append("there are failing tests")
if not total:
    problems.append("no test was discovered")
if skipped:
    problems.append("tests were skipped: " + "; ".join(skipped[:5]))
if bad_lines:
    problems.append("errors in the log: " + "\n".join(bad_lines[:5]))
if custom_warnings:
    problems.append("warnings from the addon: " + "\n".join(custom_warnings[:5]))
if problems:
    sys.exit("FAIL: " + "\n".join(problems))
print("PASS")
