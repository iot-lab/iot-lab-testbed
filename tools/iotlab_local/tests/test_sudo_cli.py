"""Tests of the sudo password and the commands, nothing run on this machine."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest

from iotlab_local import cli, sudo
from iotlab_local.runner import Result


def sudo_runner(password: str, passwordless: bool = False):  # type: ignore[no-untyped-def]
    def runner(argv: list[str], timeout: int = 0, stdin: Optional[str] = None) -> Result:
        if "-n" in argv:
            return Result(0 if passwordless else 1)
        if "-v" in argv:
            return Result(0 if stdin == f"{password}\n" else 1)
        return Result(0)
    return runner


@pytest.fixture(autouse=True)
def fixture_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sudo.shutil, "which", lambda name: f"/usr/bin/{name}")


def test_password_second_try() -> None:
    answers = iter(["wrong", "right"])
    assert sudo.ask_password(sudo_runner("right"), lambda _: next(answers)) == "right"


def test_password_refused() -> None:
    with pytest.raises(sudo.SudoError, match="3 times"):
        sudo.ask_password(sudo_runner("right"), lambda _: "wrong")


def test_no_password_needed() -> None:
    assert sudo.ask_password(sudo_runner("", passwordless=True), lambda _: "unused") is None


def test_cached_authentication_is_not_passwordless() -> None:
    def runner(argv: list[str], timeout: int = 0, stdin: Optional[str] = None) -> Result:
        if "-n" in argv:
            return Result(1 if argv[0] == "setsid" else 0)
        if "-v" in argv:
            return Result(0 if stdin == "right\n" else 1)
        return Result(0)

    assert sudo.ask_password(runner, lambda _: "right") == "right"


def test_no_sudo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sudo.shutil, "which", lambda name: None)
    with pytest.raises(sudo.SudoError, match="not installed"):
        sudo.ask_password(sudo_runner(""), lambda _: "")


def test_power_manual(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.power_command("cycle", "m3-1", lambda *_, **__: Result(1)) == 1
    assert "no PoE switch" in capsys.readouterr().err


def test_power() -> None:
    commands = []

    def runner(argv: list[str], timeout: int = 0) -> Result:
        commands.append(argv)
        return Result(0)

    assert cli.power_command("cycle", "m3-1", runner) == 0
    assert commands[-1][-3:] == ["--gateway", "cycle", "m3-1"]


def test_interrupted(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(service: str, follow: bool) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "logs_command", interrupted)
    assert cli.main(["logs", "dhcp", "--follow"]) == cli.INTERRUPTED


def test_logs_unknown(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.logs_command("unknown", False) == 1
    assert "one of" in capsys.readouterr().err


def test_checkout_warning() -> None:
    assert cli.checkout_warning(lambda *_, **__: Result(0, "abc one\ndef two\n")) == (
        "this checkout misses 2 commit(s) of the branch local-testbed")
    assert cli.checkout_warning(lambda *_, **__: Result(0, "")) is None


def test_setup_without_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(cli, "CONFIG", tmp_path / "local.yml")
    assert cli.main(["setup"]) == 1
    assert "cp " in capsys.readouterr().out


def test_sdcard_not_a_disk(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.sdcard_command("custom-1", str(tmp_path / "file")) == 1
    assert "lsblk" in capsys.readouterr().err


def test_device_mounts() -> None:
    output = "/dev/sdb \n/dev/sdb1 /run/media/boot\n/dev/sdb2 \n"
    assert cli.device_mounts("/dev/sdb", lambda *_, **__: Result(0, output)) == ["/dev/sdb1"]
