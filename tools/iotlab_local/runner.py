"""Commands of this machine, replaced by a fake in the tests."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Callable, Optional

COMMAND_TIMEOUT = 30


@dataclass
class Result:
    """Return code and output, stdout and stderr together"""

    code: int
    output: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0


Runner = Callable[..., Result]


def run(argv: list[str], timeout: int = COMMAND_TIMEOUT,
        stdin: Optional[str] = None) -> Result:
    """Run a command: 127 if it doesn't exist, 124 if it doesn't end"""
    try:
        proc = subprocess.run(
            argv, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            universal_newlines=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return Result(127, f"{argv[0]}: command not found")
    except subprocess.TimeoutExpired:
        return Result(124, f"{argv[0]}: no answer after {timeout} s")
    return Result(proc.returncode, proc.stdout)
