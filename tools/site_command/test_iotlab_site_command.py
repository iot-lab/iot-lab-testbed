"""Tests of iotlab_site_command.py, os.execve mocked.

    python3 -m pytest --doctest-modules tools/site_command
"""

from __future__ import annotations

import os

import pytest

import iotlab_site_command


@pytest.fixture(name="execs")
def fixture_execs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict]]:
    """Commands executed"""
    execs: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(os, "execve", lambda path, argv, env: execs.append((argv, env)))
    return execs


def test_power(monkeypatch: pytest.MonkeyPatch, execs: list) -> None:
    """Power command run with explicit arguments, without the ssh command"""
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "cycle jetson-nano-1")
    iotlab_site_command.main()
    argv, env = execs[0]
    assert argv == [iotlab_site_command.NODE_POWER, "cycle", "jetson-nano-1"]
    assert "SSH_ORIGINAL_COMMAND" not in env


def test_user_image(monkeypatch: pytest.MonkeyPatch, execs: list) -> None:
    """User image pull"""
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "user-image pull jdoe 4242 jetson-orin jdoe/image:1")
    iotlab_site_command.main()
    assert execs[0][0] == [iotlab_site_command.USER_IMAGE, "pull", "jdoe", "4242",
                           "jetson-orin", "jdoe/image:1"]


def test_user_image_max_size(monkeypatch: pytest.MonkeyPatch, execs: list) -> None:
    """User image pull with the max size of the site manager, checked by
    iotlab-user-image"""
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND",
                       "user-image pull jdoe 4242 jetson-orin jdoe/image:1 6000000000")
    iotlab_site_command.main()
    assert execs[0][0] == [iotlab_site_command.USER_IMAGE, "pull", "jdoe", "4242",
                           "jetson-orin", "jdoe/image:1", "6000000000"]


@pytest.mark.parametrize("command", ["check", "cycle", "cycle a b", "user-image pull jdoe jetson-orin jdoe/image:1",
                                     "sh -c id", "cycle 'unterminated"])
def test_refused(monkeypatch: pytest.MonkeyPatch, execs: list,
                 capsys: pytest.CaptureFixture[str], command: str) -> None:
    """Nothing run, usage on stderr, exit 2"""
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", command)
    assert iotlab_site_command.main() == 2
    assert execs == []
    assert "expected: <on|off|cycle> <node>" in capsys.readouterr().err
