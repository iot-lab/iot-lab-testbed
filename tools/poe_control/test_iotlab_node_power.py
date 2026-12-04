"""Tests of iotlab_node_power.py, poe_control.py mocked.

    python3 -m pytest --doctest-modules tools/poe_control
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import iotlab_node_power

TABLE = {
    "switch_type": "cisco",
    "switch_user": "root",
    "nodes": {"node-custom-7": {"switch": "192.168.14.2", "port": 27, "stack": 2,
                                "ip": "10.0.118.7"}},
    "aliases": {"jetson-nano-1": "node-custom-7"},
}


@pytest.fixture(name="calls")
def fixture_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], str]]:
    """Table and secret in tmp_path, poe_control.py calls recorded"""
    table = tmp_path / "node-power.json"
    table.write_text(json.dumps(TABLE))
    secret = tmp_path / "node-power.secret"
    secret.write_text("s3cret\n")
    monkeypatch.setattr(iotlab_node_power, "TABLE_PATH", str(table))
    monkeypatch.setattr(iotlab_node_power, "SECRET_PATH", str(secret))
    monkeypatch.setattr(iotlab_node_power, "STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(iotlab_node_power.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(iotlab_node_power, "setup_logging", lambda: None)
    calls: list[tuple[list[str], str]] = []

    def run(argv: list[str], env: dict = None, **kwargs) -> subprocess.CompletedProcess:
        calls.append((argv, (env or {}).get("POE_PASSWORD", "")))
        return subprocess.CompletedProcess(argv, 0, stdout="4242" if argv[0] == "docker" else "")

    monkeypatch.setattr(iotlab_node_power.subprocess, "run", run)
    return calls


def actions(calls: list[tuple[list[str], str]]) -> list[str]:
    """PoE actions of the calls, and the NFS connections resets"""
    return [argv[argv.index("--action") + 1] if "--action" in argv else "reset-nfs"
            for argv, _ in calls if argv[0] != "docker"]


def test_cycle_forced_command(calls: list, monkeypatch: pytest.MonkeyPatch) -> None:
    """The forced command wins over the arguments, stop then start"""
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "cycle jetson-nano-1.site1.example.org")
    assert iotlab_node_power.main(["iotlab-node-power", "off", "other"]) == 0
    assert actions(calls) == ["stop", "reset-nfs", "start"]
    assert all(password == "s3cret" for argv, password in calls if "--action" in argv)
    assert ["nsenter", "-t", "4242", "-n", "ss", "-K", "-t", "dst", "10.0.118.7"] in [
        argv for argv, _ in calls]
    assert "--ports" in calls[0][0] and calls[0][0][calls[0][0].index("--ports") + 1] == "27"


@pytest.mark.parametrize("action,expected", [("on", ["start"]), ("off", ["stop", "reset-nfs"])])
def test_on_off(calls: list, monkeypatch: pytest.MonkeyPatch, action: str,
                expected: list[str]) -> None:
    """One PoE action"""
    monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    assert iotlab_node_power.main(["iotlab-node-power", action, "node-custom-7"]) == 0
    assert actions(calls) == expected


@pytest.mark.parametrize("command", ["cycle custom-1", "reboot node-custom-7",
                                     "cycle node-custom-7; reboot", ""])
def test_refused(calls: list, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    """Nodes out of the table and other commands are refused"""
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", command)
    assert iotlab_node_power.main(["iotlab-node-power"]) == 2
    assert not calls


def test_cycle_stop_failure(calls: list, monkeypatch: pytest.MonkeyPatch) -> None:
    """No start when the stop failed"""
    def run(argv: list[str], env: dict = None, **kwargs) -> subprocess.CompletedProcess:
        calls.append((argv, (env or {}).get("POE_PASSWORD", "")))
        return subprocess.CompletedProcess(argv, 1, stdout="error")

    monkeypatch.setattr(iotlab_node_power.subprocess, "run", run)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "cycle node-custom-7")
    assert iotlab_node_power.main(["iotlab-node-power"]) == 1
    assert actions(calls) == ["stop"]


def test_reset_nfs_failure_goes_on(calls: list, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed reset of the NFS connections doesn't stop the cycle"""
    def run(argv: list[str], env: dict = None, **kwargs) -> subprocess.CompletedProcess:
        calls.append((argv, (env or {}).get("POE_PASSWORD", "")))
        if argv[0] == "docker":
            raise subprocess.CalledProcessError(1, argv, output="No such container")
        return subprocess.CompletedProcess(argv, 0, stdout="")

    monkeypatch.setattr(iotlab_node_power.subprocess, "run", run)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "cycle node-custom-7")
    assert iotlab_node_power.main(["iotlab-node-power"]) == 0
    assert actions(calls) == ["stop", "start"]


def test_on_waits_min_off(calls: list, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An on 5s after an off waits the rest of the minimum off time, an on
    long after doesn't wait"""
    sleeps: list[float] = []
    now = [1000.0]
    monkeypatch.setattr(iotlab_node_power.time, "time", lambda: now[0])
    monkeypatch.setattr(iotlab_node_power.time, "sleep", sleeps.append)
    monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    assert iotlab_node_power.main(["iotlab-node-power", "off", "jetson-nano-1"]) == 0
    assert (tmp_path / "state" / "node-custom-7").exists()
    now[0] += 5
    assert iotlab_node_power.main(["iotlab-node-power", "on", "jetson-nano-1"]) == 0
    assert sleeps == [iotlab_node_power.MIN_OFF_SECONDS - 5]
    assert not (tmp_path / "state" / "node-custom-7").exists()
    sleeps.clear()
    assert iotlab_node_power.main(["iotlab-node-power", "on", "node-custom-7"]) == 0
    assert sleeps == []


def test_cycle_stays_off_min_off(calls: list, monkeypatch: pytest.MonkeyPatch) -> None:
    """A cycle stays off the minimum off time"""
    sleeps: list[float] = []
    monkeypatch.setattr(iotlab_node_power.time, "time", lambda: 1000.0)
    monkeypatch.setattr(iotlab_node_power.time, "sleep", sleeps.append)
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "cycle node-custom-7")
    assert iotlab_node_power.main(["iotlab-node-power"]) == 0
    assert sleeps == [iotlab_node_power.MIN_OFF_SECONDS]
    assert actions(calls) == ["stop", "reset-nfs", "start"]


GATEWAY_TABLE = {**TABLE, "nodes": {**TABLE["nodes"], "m3-1": {
    "switch": "192.168.14.2", "port": 3, "stack": 1, "gateway": True}}}


@pytest.mark.parametrize("ssh_command", ["cycle m3-1", "--gateway cycle m3-1"])
def test_forced_command_refuses_gateways(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                         ssh_command: str) -> None:
    table = tmp_path / "table.json"
    table.write_text(json.dumps(GATEWAY_TABLE))
    monkeypatch.setattr(iotlab_node_power, "TABLE_PATH", str(table))
    monkeypatch.setattr(iotlab_node_power, "power", lambda *_: pytest.fail("powered"))
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", ssh_command)
    assert iotlab_node_power.main(["iotlab_node_power.py"]) == 2


def test_gateway_needs_the_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    table = tmp_path / "table.json"
    table.write_text(json.dumps(GATEWAY_TABLE))
    monkeypatch.setattr(iotlab_node_power, "TABLE_PATH", str(table))
    monkeypatch.delenv("SSH_ORIGINAL_COMMAND", raising=False)
    powered = []
    monkeypatch.setattr(iotlab_node_power, "power", lambda *args: powered.append(args) or 0)
    assert iotlab_node_power.main(["x", "cycle", "m3-1"]) == 2
    assert iotlab_node_power.main(["x", "--gateway", "cycle", "m3-1"]) == 0
    assert len(powered) == 1

