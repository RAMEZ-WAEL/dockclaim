"""Repeat one browser test many times and record how long every stage of it takes, and where it stops when it fails.

``make flake`` runs this under several processor limits, to tell a slow machine from a defect. Usage inside the
container: ``prepare``, then ``run <label> <runs> <test tag>`` per limit, then ``report``.
"""

import itertools
import json
import pathlib
import re
import statistics
import sys
import time
from datetime import datetime

from odoo_runner import SUMMARY, install_template, odoo, recreate_database

TEMPLATE = "dockclaim_flake"
ARTIFACTS = pathlib.Path("/artifacts/flake")
# Stage and the log line that ends it, in the order of odoo/tests/common.py.
STAGES = [
    ("test starts", r": Starting \w+\.\w+ \.\.\."),
    ("browser process", r": Chrome pid: "),
    ("browser answers", r": Chrome headless enable page notifications"),
    ("first commands", r": Login successful for login:"),
    ("page request", r": Navigation result: "),
    ("page ready", r": Evaluate test code "),
    ("tour", r"\.browser: tour succeeded"),
]


def prepare():
    """Install the addon and build the web assets once. The runs start from copies of that database."""
    for old in ARTIFACTS.glob("*"):
        old.unlink()
    ARTIFACTS.mkdir(exist_ok=True)
    status, log = install_template(TEMPLATE)
    if status:
        sys.exit(log)
    # Any browser test class makes Odoo build and commit the assets before it starts.
    status, log = odoo(TEMPLATE, "--test-tags", "/dock_claim:TestReportAccess")
    if status:
        sys.exit(log)


def stage_seconds(log):
    """Seconds per stage that was reached, for the last browser test in the log."""
    reached = {}
    for line in log.splitlines():
        for stage, pattern in STAGES:
            if re.search(pattern, line) and re.match(r"\d{4}-\d\d-\d\d ", line):
                if stage == STAGES[0][0]:
                    reached = {}
                reached.setdefault(stage, datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f"))
    return {name: (reached[name] - reached[previous]).total_seconds() for previous, name in itertools.pairwise(reached)}


def host_stalls():
    """Seconds since boot in which some process of the machine waited for a processor, the disk or memory."""
    totals = {}
    for resource in ("cpu", "io", "memory"):
        pressure = pathlib.Path("/proc/pressure", resource)
        if pressure.exists():
            totals[resource] = int(pressure.read_text().split("total=")[1].split()[0]) / 1e6
    return totals


def run_once(label, number, tag):
    database = f"{TEMPLATE}_run"
    recreate_database(database, TEMPLATE)
    before, start = host_stalls(), time.monotonic()
    status, log = odoo(database, "--test-tags", tag, "--screenshots=/tmp/tours")
    duration = time.monotonic() - start
    waited = {name: round(total - before[name], 1) for name, total in host_stalls().items()}
    summary = SUMMARY.search(log)
    passed = status == 0 and summary and summary.groups()[:2] == ("0", "0") and int(summary[3]) > 0
    seconds = stage_seconds(log)
    result = {"limit": label, "passed": bool(passed), "duration": round(duration, 1), "stages": seconds, "host": waited}
    if not passed:
        missing = [stage for stage, _pattern in STAGES[1:] if stage not in seconds]
        errors = re.findall(r"^(?:\w+\.)*\w*(?:Error|Exception|SkipTest|Failure)\b.*", log, re.MULTILINE)
        result["stopped_at"] = missing[0] if missing else "after the tour"
        result["error"] = errors[-1][:200] if errors else "no error line, see the log"
        (ARTIFACTS / f"failed-{label}-{number}.log").write_text(log)
    return result


def run(label, runs, tag):
    for number in range(1, runs + 1):
        result = run_once(label, number, tag)
        with (ARTIFACTS / "runs.jsonl").open("a") as file:
            file.write(json.dumps(result) + "\n")
        outcome = "passed" if result["passed"] else f"FAILED at '{result['stopped_at']}': {result['error']}"
        print(f"{label} CPU, run {number}: {outcome} {result['duration']}s", flush=True)


def report():
    results = [json.loads(line) for line in (ARTIFACTS / "runs.jsonl").read_text().splitlines()]
    stages = [stage for stage, _pattern in STAGES[1:]]
    lines = [f"{'CPUs':<8}{'runs':>5}{'passed':>8}{'failed':>8}   median / max seconds per stage"]
    lines.append(" " * 32 + "".join(f"{stage:>18}" for stage in stages))
    for label in dict.fromkeys(result["limit"] for result in results):
        group = [result for result in results if result["limit"] == label]
        passed = sum(result["passed"] for result in group)
        cells = []
        for stage in stages:
            seconds = [result["stages"][stage] for result in group if stage in result["stages"]]
            cells.append(f"{statistics.median(seconds):.1f} / {max(seconds):.1f}" if seconds else "-")
        lines.append(
            f"{label:<8}{len(group):>5}{passed:>8}{len(group) - passed:>8}   "
            + "".join(f"{cell:>18}" for cell in cells)
        )
        waits = [result.get("host", {}) for result in group]
        host = [f"{name} {statistics.median(wait[name] for wait in waits):.0f}s" for name in waits[0]]
        lines.append(f"{'':<12}whole machine waiting, median per run: {', '.join(host)}")
        stops = [f"{result['stopped_at']}: {result['error']}" for result in group if not result["passed"]]
        lines += [f"{'':<12}{stops.count(stop)} x {stop}" for stop in dict.fromkeys(stops)]
    text = "\n".join(lines)
    (ARTIFACTS / "report.txt").write_text(text + "\n")
    print(text)


match sys.argv[1:]:
    case ["prepare"]:
        prepare()
    case ["run", label, runs, tag]:
        run(label, int(runs), tag)
    case ["report"]:
        report()
    case _:
        sys.exit(__doc__)
