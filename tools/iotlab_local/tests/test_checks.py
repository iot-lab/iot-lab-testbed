"""Tests of the checks, every command faked: nothing runs on this machine."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Optional

from iotlab_local import checks
from iotlab_local.checks import Node
from iotlab_local.runner import Result

GATEWAY = Node("nrf52840dk-2", "b8:27:eb:00:00:01", "172.16.206.2")
OPEN_NODE = Node("jetson-nano-1", "48:b0:2d:00:00:07", "10.0.206.7")


class Fake:
    """Answers by the first matching part of the command, success otherwise"""

    def __init__(self, answers: Optional[dict[str, Result]] = None) -> None:
        self.answers = answers or {}
        self.commands: list[str] = []

    def __call__(self, argv: list[str], timeout: int = 0,
                 stdin: Optional[str] = None) -> Result:
        command = " ".join(argv)
        self.commands.append(command)
        for part, result in self.answers.items():
            if part in command:
                return result
        return Result(0)


def healthy(**extra: Result) -> dict[str, Result]:
    answers = {
        "curl": Result(0, "200"),
        "ls /dev/iotlab": Result(0, "ttyON_JLINK\nttyON_RPI3\n"),
        "psql": Result(0, "nrf52840dk-2.local.iotlab.internal Alive\n"),
    }
    answers.update(extra)
    return answers


def test_list_nodes() -> None:
    conf = ('host nrf52840dk-2 {hardware ethernet b8:27:eb:00:00:01; '
            'fixed-address 172.16.206.2; option host-name nrf52840dk-2;}\n')
    nodes = checks.list_nodes(Fake({"dhcpd.conf": Result(0, conf)}))
    assert nodes == [GATEWAY]
    assert nodes[0].is_gateway
    assert not OPEN_NODE.is_gateway


def test_list_nodes_of_a_gateway_with_several_open_nodes() -> None:
    """The open nodes without DHCP entry come from the comments of configure_dhcp"""
    conf = ('host dwm1001-20 {hardware ethernet b8:27:eb:00:00:20; '
            'fixed-address 172.16.206.20; option host-name dwm1001-20;}\n'
            '        # custom-21 (172.16.206.21): open node of the gateway with MAC '
            'B8:27:EB:00:00:20\n')
    nodes = checks.list_nodes(Fake({"dhcpd.conf": Result(0, conf)}))
    assert [(n.name, n.ip, n.gateway) for n in nodes] == [
        ("dwm1001-20", "172.16.206.20", ""), ("custom-21", "172.16.206.21", "dwm1001-20")]
    assert nodes[1].is_gateway


def test_open_node_not_served_by_its_gateway() -> None:
    open_node = Node("custom-21", "b8:27:eb:00:00:20", "172.16.206.21", gateway="dwm1001-20")
    fake = Fake({"ping": Result(1)})
    steps = checks.check_node(open_node, fake)
    assert steps[-1].detail == "its gateway dwm1001-20 doesn't serve its address"
    assert "check dwm1001-20" in steps[-1].fix
    assert not any("docker logs" in c for c in fake.commands)


def test_docker_permission() -> None:
    result = checks.check_docker(Fake({"docker ps": Result(1, "permission denied")}))
    assert not result.ok
    assert "usermod" in result.fix


def test_docker_missing() -> None:
    result = checks.check_docker(Fake({"docker ps": Result(127)}))
    assert "not installed" in result.detail


def test_services() -> None:
    running = "\n".join(checks.SERVICES)
    assert checks.check_services(Fake({"docker ps": Result(0, running)})).ok
    stopped = "\n".join(s for s in checks.SERVICES if s != "nfs")
    result = checks.check_services(Fake({"docker ps": Result(0, stopped)}))
    assert "nfs" in result.detail
    assert "not running" in checks.check_services(Fake({"docker ps": Result(0, "")})).detail


def test_nodes_network() -> None:
    up = Result(0, "br-iotlab-nodes UP 02:00:00:00:00:01")
    assert checks.check_nodes_network(Fake({"ip -br": up})).ok
    down = Result(0, "br-iotlab-nodes DOWN 02:00:00:00:00:01")
    assert "adapter" in checks.check_nodes_network(Fake({"ip -br": down})).fix
    assert "start" in checks.check_nodes_network(Fake({"ip -br": Result(1)})).fix


def test_login(tmp_path: Path) -> None:
    encoded = base64.b64encode(b"secret").decode()
    (tmp_path / "iotlabrc").write_text(f"jdoe:{encoded}\n")
    calls = []

    def status(url: str, login: str, password: str) -> int:
        calls.append((login, password))
        return 200

    assert checks.check_login(tmp_path, status).ok
    assert calls == [("jdoe", "secret")]
    assert "HTTP 401" in checks.check_login(tmp_path, lambda *_: 401).detail
    assert "doesn't answer" in checks.check_login(tmp_path, lambda *_: 0).detail


def test_login_no_credentials(tmp_path: Path) -> None:
    assert "setup" in checks.check_login(tmp_path).fix


def test_portal() -> None:
    urls: list[str] = []

    def status(url: str) -> int:
        urls.append(url)
        return 200

    assert checks.check_portal(status).ok
    assert urls == ["http://127.0.0.1:8080/api/user"]
    refused = checks.check_portal(lambda _: 401)
    assert not refused.ok
    assert "--tags www" in refused.fix
    assert "doesn't answer" in checks.check_portal(lambda _: 0).detail
    assert "HTTP 502" in checks.check_portal(lambda _: 502).detail


def test_gateway_healthy() -> None:
    steps = checks.check_node(GATEWAY, Fake(healthy()))
    assert [step.name for step in steps] == [
        "Network", "SSH", "Image", "Gateway", "Open node", "Experiments"]
    assert all(step.ok for step in steps)


def test_open_node_healthy() -> None:
    steps = checks.check_node(OPEN_NODE, Fake(healthy()))
    assert [step.name for step in steps] == ["Network", "SSH", "Image", "Experiments"]


def test_node_off() -> None:
    steps = checks.check_node(GATEWAY, Fake({"ping": Result(1), "docker logs": Result(0)}))
    assert steps[-1].detail == "no DHCP request from this node"
    assert "power nrf52840dk-2 cycle" in steps[-1].fix


def test_node_stops_in_boot() -> None:
    logs = "DHCPACK on 172.16.206.2 to b8:27:eb:00:00:01"
    steps = checks.check_node(GATEWAY, Fake({"ping": Result(1), "docker logs": Result(0, logs)}))
    assert "doesn't finish its boot" in steps[-1].detail


def test_no_boot_files() -> None:
    logs = "DHCPACK on 172.16.206.2"
    fake = Fake({"ping": Result(1), "docker logs": Result(0, logs), "boot.scr": Result(1),
                 "config.txt": Result(1)})
    assert "TFTP" in checks.check_node(GATEWAY, fake)[-1].detail


def test_rpi5_boot_files_per_mac() -> None:
    """EEPROM network boot: no <ip>/boot.scr, the files in the MAC directory"""
    rpi5 = Node("nrf54l15dk-1", "98:FE:54:B3:DB:D8", "172.16.206.3")
    logs = "DHCPACK on 172.16.206.3"
    fake = Fake({"ping": Result(1), "docker logs": Result(0, logs), "boot.scr": Result(1)})
    steps = checks.check_node(rpi5, fake)
    assert "doesn't finish its boot" in steps[-1].detail
    assert any("/var/tftpd/98-fe-54-b3-db-d8/config.txt" in c for c in fake.commands)


def test_no_root_filesystem() -> None:
    logs = "DHCPACK on 172.16.206.2"
    fake = Fake({"ping": Result(1), "docker logs": Result(0, logs), "sbin/init": Result(1)})
    assert "root filesystem" in checks.check_node(GATEWAY, fake)[-1].detail


def test_ssh_stuck() -> None:
    steps = checks.check_node(GATEWAY, Fake({"root@172.16.206.2 true": Result(255)}))
    assert steps[-1].name == "SSH"
    assert not steps[-1].ok


def test_gateway_server_down() -> None:
    steps = checks.check_node(GATEWAY, Fake(healthy(curl=Result(0, "000"))))
    assert steps[-1].name == "Gateway"


def test_jlink_not_recognized() -> None:
    answers = healthy()
    answers["ls /dev/iotlab"] = Result(0, "ttyON_RPI3\n")
    answers["lsusb"] = Result(0, "ID 1366:1025 SEGGER J-Link")
    steps = checks.check_node(GATEWAY, Fake(answers))
    assert steps[-1].name == "Open node"
    assert "1366:1025" in steps[-1].detail
    assert "gateway_rootfs_tags" in steps[-1].fix


def test_suspected() -> None:
    steps = checks.check_node(GATEWAY, Fake(healthy(
        psql=Result(0, "nrf52840dk-2.local.iotlab.internal Suspected\n"))))
    assert "Suspected" in steps[-1].detail
    assert "oarnodesetting -s Alive -h nrf52840dk-2.local.iotlab.internal" in steps[-1].fix


def test_unknown_in_oar() -> None:
    steps = checks.check_node(GATEWAY, Fake(healthy(psql=Result(0, ""))))
    assert "not known" in steps[-1].detail


def test_select_nodes() -> None:
    nodes = [GATEWAY, OPEN_NODE]
    assert checks.select_nodes(nodes, None) == nodes
    assert checks.select_nodes(nodes, "jetson-nano-1") == [OPEN_NODE]
    assert checks.select_nodes(nodes, "other") == []
