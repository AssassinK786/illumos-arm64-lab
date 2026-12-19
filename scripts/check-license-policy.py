# SPDX-License-Identifier: Apache-2.0
#!/usr/bin/env python3
"""Reject changed source files with missing SPDX IDs or GPL-family licenses.

This is a lightweight CI guard, not a full license/provenance scanner.
It intentionally fails closed for changed source files.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

SOURCE_SUFFIXES = {
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh",
    ".s", ".S", ".asm", ".rs", ".go", ".java", ".kt",
    ".py", ".sh", ".bash", ".zsh", ".rb", ".pl", ".php",
    ".js", ".jsx", ".ts", ".tsx", ".m", ".mm", ".swift",
    ".zig", ".v", ".sv", ".vh", ".svh", ".dts", ".dtsi",
    ".yaml", ".yml", ".mk", ".ld",
}
SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([^\s*]+)", re.IGNORECASE)
BLOCKED_RE = re.compile(r"\b(?:AGPL|LGPL|GPL)-\d+(?:\.\d+)?(?:-(?:only|or-later))?\b", re.IGNORECASE)


def changed_paths() -> list[str]:
    event = __import__("os").environ.get("GITHUB_EVENT_NAME", "")
    if event == "pull_request":
        base = __import__("os").environ.get("BASE_SHA", "")
        head = __import__("os").environ.get("HEAD_SHA", "HEAD")
        if not base:
            raise RuntimeError("BASE_SHA is required for pull_request events")
        command = ["git", "diff", "--name-only", "--diff-filter=ACMRT", f"{base}...{head}"]
    else:
        before = __import__("os").environ.get("BEFORE_SHA", "")
        head = __import__("os").environ.get("HEAD_SHA", "HEAD")
        if before and not re.fullmatch(r"0+", before):
            command = ["git", "diff", "--name-only", "--diff-filter=ACMRT", f"{before}..{head}"]
        else:
            command = ["git", "ls-files"]
    return subprocess.check_output(command, text=True).splitlines()


def main() -> int:
    failures: list[str] = []
    for name in changed_paths():
        path = Path(name)
        if path.suffix not in SOURCE_SUFFIXES or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        header = "\n".join(text.splitlines()[:40])
        match = SPDX_RE.search(header)
        if not match:
            failures.append(f"{name}: missing SPDX-License-Identifier in first 40 lines")
            continue
        identifier = match.group(1)
        blocked = BLOCKED_RE.findall(identifier)
        if blocked:
            failures.append(f"{name}: blocked GPL-family identifier {identifier}")
    if failures:
        print("License policy check failed:")
        for failure in failures:
            print(f"  - {failure}")
        print("See CONTRIBUTING.md and THIRD_PARTY_LICENSES.md. Do not remove or alter upstream license notices.")
        return 1
    print("License policy check passed for changed source files.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        print(f"License policy check could not complete: {exc}", file=sys.stderr)
        raise SystemExit(2)
