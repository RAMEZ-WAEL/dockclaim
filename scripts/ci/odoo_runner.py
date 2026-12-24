"""Shared by the test and mutation runs: one installed template database, cloned for every parallel Odoo process."""

import itertools
import os
import pathlib
import re
import shutil
import subprocess

ADDONS = pathlib.Path("/mnt/extra-addons")
FILESTORE = pathlib.Path("/var/lib/odoo/filestore")
WORKERS = int(os.environ.get("WORKERS") or min(4, os.cpu_count() or 1))
SUMMARY = re.compile(r"(\d+) failed, (\d+) error\(s\) of (\d+) tests when loading")
_ports = itertools.count(8100)


def odoo(database, *arguments, addons=ADDONS):
    """Run Odoo on its own port and return ``(exit status, log)``."""
    command = [
        "odoo",
        f"--addons-path={addons}",
        f"--database={database}",
        f"--db_host={os.environ['PGHOST']}",
        f"--db_user={os.environ['PGUSER']}",
        f"--db_password={os.environ['PGPASSWORD']}",
        "--http-interface=0.0.0.0",
        f"--http-port={next(_ports)}",
        "--without-demo=True",
        "--stop-after-init",
        *arguments,
    ]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    return result.returncode, result.stdout


def recreate_database(name, template="template1"):
    subprocess.run(["dropdb", "--if-exists", name], check=True, stderr=subprocess.DEVNULL)
    subprocess.run(["createdb", "-T", template, name], check=True)
    shutil.rmtree(FILESTORE / name, ignore_errors=True)
    if (FILESTORE / template).exists():
        shutil.copytree(FILESTORE / template, FILESTORE / name)


def install_template(name):
    """Create a database with the addon installed. Returns ``(exit status, log)`` of the installation."""
    recreate_database(name)
    return odoo(name, "-i", "dock_claim")
