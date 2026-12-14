"""Tests of the snmp switch of poe_control.py, net-snmp tools mocked.

    python3 -m pytest --doctest-modules tools/poe_control
"""

from __future__ import annotations

import os
import subprocess

import pytest

import poe_control

OID_7 = "1.3.6.1.2.1.105.1.1.1.3.1.7"


@pytest.fixture(name="snmp")
def fixture_snmp(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Fake switch: snmpset stores the value, snmpget reads it back"""
    state: dict = {"values": {}, "calls": [], "confs": [], "readback": None}

    def run(argv: list[str], env: dict = None, **kwargs) -> subprocess.CompletedProcess:
        env = env or {}
        state["calls"].append(argv)
        with open(os.path.join(env["SNMPCONFPATH"], "snmp.conf"), encoding="utf-8") as conf:
            state["confs"].append(conf.read())
        oid = argv[-1] if argv[0] == "snmpget" else argv[-3]
        if argv[0] == "snmpset":
            state["values"][oid] = argv[-1]
        value = state["readback"] or state["values"].get(oid, "1")
        return subprocess.CompletedProcess(argv, 0, stdout=value + "\n")

    monkeypatch.setattr(poe_control.subprocess, "run", run)
    return state


@pytest.mark.parametrize("action, value", [("start", "1"), ("stop", "2")])
def test_poe_action(snmp: dict, action: str, value: str) -> None:
    switch = poe_control.SnmpSwitch("172.16.207.250", password="s3cret")
    confdir = switch.confdir
    try:
        switch.poe_action(action, [7], stack=1)
    finally:
        switch.close()
    assert [call[0] for call in snmp["calls"]] == ["snmpset", "snmpget"]
    assert snmp["calls"][0][-4:] == ["172.16.207.250", OID_7, "i", value]
    assert snmp["calls"][1][-2:] == ["172.16.207.250", OID_7]
    assert all("s3cret" not in " ".join(call) for call in snmp["calls"])
    assert snmp["confs"][0] == "defVersion 2c\ndefCommunity s3cret\n"
    assert not os.path.exists(confdir)


def test_ports_and_group(snmp: dict) -> None:
    switch = poe_control.SnmpSwitch("172.16.207.250", password="s3cret")
    try:
        switch.poe_action("stop", [3, 1, 3], stack=2)
    finally:
        switch.close()
    sets = [call[-3] for call in snmp["calls"] if call[0] == "snmpset"]
    assert sets == ["1.3.6.1.2.1.105.1.1.1.3.2.1", "1.3.6.1.2.1.105.1.1.1.3.2.3"]


def test_readback_differs(snmp: dict) -> None:
    snmp["readback"] = "1"
    switch = poe_control.SnmpSwitch("172.16.207.250", password="s3cret")
    try:
        with pytest.raises(poe_control.SnmpError, match="not 2"):
            switch.poe_action("stop", [7])
    finally:
        switch.close()


def test_snmp_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(poe_control.subprocess, "run", lambda argv, **kwargs:
                        subprocess.CompletedProcess(argv, 1, stdout="Timeout: No Response\n"))
    switch = poe_control.SnmpSwitch("172.16.207.250", password="s3cret")
    try:
        with pytest.raises(poe_control.SnmpError, match="Timeout"):
            switch.poe_action("start", [7])
    finally:
        switch.close()


@pytest.mark.parametrize("community", [None, "", "a\nb"])
def test_bad_community(community: str) -> None:
    with pytest.raises(poe_control.SnmpError):
        poe_control.SnmpSwitch("172.16.207.250", password=community)
