"""Fail when a public file holds a secret or a private path.

With ``--package`` the current directory is the finished package, so local settings and notes must not exist at all.
"""

import pathlib
import re
import sys

SKIPPED = {".git", ".artifacts", ".local", "dist", "private", "__pycache__"}
BINARY = {".png", ".pdf", ".webm", ".gif", ".zip"}
FORBIDDEN_NAMES = {".env", "odoo.conf", "PROGRESS.md", "demo_password"}
PATTERNS = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "access token": r"\b(ghp_|github_pat_|sk-|AKIA)[A-Za-z0-9_]{16,}",
    "home directory": r"/(home|Users)/[a-z][\w.-]+/",
    "e-mail address": r"[\w.+-]+@(?!.*\.example\b)[\w-]+\.(com|net|org|io)\b",
}
# Placeholders and the public address used by commit trailers.
ALLOWED = re.compile(r"git@github\.com|noreply@")

problems = []
is_package = "--package" in sys.argv
for path in sorted(pathlib.Path().rglob("*")):
    if SKIPPED & set(path.parts) or not path.is_file():
        continue
    if is_package and path.name in FORBIDDEN_NAMES:
        problems.append(f"{path}: must not be published")
    if path.suffix in BINARY or path.name in FORBIDDEN_NAMES or path.name == "check_public_files.py":
        continue
    for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
        for label, pattern in PATTERNS.items():
            if re.search(pattern, line) and not ALLOWED.search(line):
                problems.append(f"{path}:{number}: {label}")
sys.exit("\n".join(problems) or 0)
