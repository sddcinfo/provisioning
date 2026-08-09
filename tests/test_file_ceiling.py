"""Enforce the house 1000-line ceiling in this repo's own test suite.

VENDORED FILE: do not edit by hand; regenerate from the upstream generator.
Fails if any hand-authored code file exceeds the ceiling, so CI blocks a
regression with no allowlist or grandfathering. See tools/check_file_ceiling.py.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _repo_root() -> Path:
    res = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(Path(__file__).resolve().parent),
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(res.stdout.strip())


def test_no_code_file_over_the_ceiling() -> None:
    root = _repo_root()
    checker = root / "tools" / "check_file_ceiling.py"
    assert checker.exists(), f"vendored ceiling checker missing: {checker}"
    proc = subprocess.run(
        [sys.executable, str(checker), str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
