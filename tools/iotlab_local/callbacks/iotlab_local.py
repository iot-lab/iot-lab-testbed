"""Ansible callback of iotlab-local: after a failed run, three lines telling
what failed, why and what to do, under the usual output."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from ansible.plugins.callback import CallbackBase

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from iotlab_local.failures import explain  # noqa: E402

DOCUMENTATION = """
name: iotlab_local
type: notification
short_description: Readable failures of the local testbed
description:
  - Summary of a failed run, for the users of iotlab-local
"""

ERROR_KEYS = ("msg", "stderr", "module_stderr", "stdout", "module_stdout")


def error_text(result: dict[str, Any]) -> str:
    """Text of the error of a task result"""
    return "\n".join(str(result[key]) for key in ERROR_KEYS if result.get(key))


class CallbackModule(CallbackBase):
    """Remember the first failure, print it at the end of the run"""

    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "notification"
    CALLBACK_NAME = "iotlab_local"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self) -> None:
        super().__init__()
        self.failure: tuple[str, str] | None = None

    def _remember(self, task: str, result: dict[str, Any]) -> None:
        if self.failure is None:
            self.failure = (task, error_text(result))

    def v2_runner_on_failed(self, result: Any, ignore_errors: bool = False) -> None:
        if not ignore_errors:
            self._remember(result.task_name, result._result)

    def v2_runner_on_unreachable(self, result: Any) -> None:
        self._remember(result.task_name, result._result)

    def v2_playbook_on_stats(self, stats: Any) -> None:
        if self.failure is None:
            return
        task, error = self.failure
        known = explain(f"{task}\n{error}")
        self._display.display("")
        self._display.display(f"What failed: {task}")
        if known:
            self._display.display(f"Why: {known[0]}")
            self._display.display(f"Fix: {known[1]}")
        else:
            first_line = error.strip().split("\n")[0][:200]
            self._display.display(f"Why: {first_line or 'see the output above'}")
            self._display.display("Fix: see doc/LOCAL_TESTBED.md, Troubleshooting")
