"""Tests of the preflight checks and of the known failures."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iotlab_local import preflight
from iotlab_local.checks import Check, Node
from iotlab_local.failures import explain
from iotlab_local.runner import Result


def nodes() -> list[dict[str, Any]]:
    return [{"group": "custom", "node_id": 1, "alias": "nrf-1", "hwaddr": "dc:a6:32:00:00:01",
             "archi": "nrf52840dk:multi", "gw_type": "rpi4"}]


def config(tmp_path: Path, **extra: Any) -> list[Check]:
    (tmp_path / "eth1").mkdir(exist_ok=True)
    values = {"nodes_interface": "eth1", "power": {"mode": "manual"}, "nodes": nodes()}
    values.update(extra)
    return preflight.check_config(values, str(tmp_path))


def details(checks: list[Check]) -> str:
    return "\n".join(check.detail for check in checks)


def test_valid_config(tmp_path: Path) -> None:
    assert config(tmp_path) == []


def test_empty_config() -> None:
    assert "empty" in details(preflight.check_config(None))


def test_every_problem_listed(tmp_path: Path) -> None:
    bad = [{"group": "x", "hwaddr": "dc:a6", "archi": "nrf", "gw_type": "rpi9"}]
    result = details(config(tmp_path, nodes_interface="eth9", nodes=bad,
                            power={"mode": "auto"}))
    for text in ("eth9", "auto", "MAC", "group", "archi", "gw_type"):
        assert text in result


def test_no_node(tmp_path: Path) -> None:
    assert "no node" in details(config(tmp_path, nodes=[]))


def test_duplicate_mac(tmp_path: Path) -> None:
    assert "used twice" in details(config(tmp_path, nodes=nodes() + nodes()))


def test_open_nodes_of_one_gateway_share_its_mac(tmp_path: Path) -> None:
    gateway = dict(nodes()[0], usbserial="000760000020")
    other = dict(gateway, node_id=2, alias="nrf-2", usbserial="000760000021")
    assert config(tmp_path, nodes=[gateway, other]) == []
    without = {k: v for k, v in other.items() if k != "usbserial"}
    assert "used twice" in details(config(tmp_path, nodes=[gateway, without]))
    assert "used twice" in details(config(tmp_path, nodes=[nodes()[0], other]))


def test_open_node_needs_poe(tmp_path: Path) -> None:
    node = dict(nodes()[0], gw_type="none", group="node_custom", archi="jetson-nano:maxwell")
    assert "poe" in details(config(tmp_path, nodes=[node]))
    assert config(tmp_path, nodes=[node], power={"mode": "poe"}) == []


def test_unknown_board_tag(tmp_path: Path) -> None:
    assert "rpi9" in details(config(tmp_path, gateway_rootfs_tags={"rpi9": "1"}))


def test_machine(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(preflight.shutil, "which", lambda name, path=None: None)
    monkeypatch.setattr(preflight, "available_memory_mb", lambda: 100)
    result = preflight.check_machine(lambda *_, **__: Result(1), tmp_path)
    text = details(result)
    assert "docker is not installed" in text
    assert "no ssh key" in text
    assert "100 MB" in text


def test_configured_ssh_key(tmp_path: Path, monkeypatch: Any) -> None:
    """A key with another name than the defaults, set in the configuration"""
    monkeypatch.setattr(preflight, "available_memory_mb", lambda: 100000)
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "iotlab_key.pub").write_text("ssh-ed25519 AAAA test\n")
    ok = details(preflight.check_machine(lambda *_, **__: Result(0), tmp_path,
                                         ssh_public_key="~/.ssh/iotlab_key.pub"))
    assert "ssh" not in ok.lower()
    missing = details(preflight.check_machine(lambda *_, **__: Result(0), tmp_path,
                                              ssh_public_key="~/.ssh/other.pub"))
    assert "~/.ssh/other.pub not found" in missing
    assert "no ssh key" in details(preflight.check_machine(lambda *_, **__: Result(0), tmp_path))


def test_configured_ssh_key_of_the_config() -> None:
    assert preflight.configured_ssh_key({"local_user": {"ssh_public_key": "~/k.pub"}}) == "~/k.pub"
    assert preflight.configured_ssh_key({"local_user": {"login": "x"}}) is None
    assert preflight.configured_ssh_key({}) is None
    assert preflight.configured_ssh_key(None) is None


def test_command_in_sbin(tmp_path: Path, monkeypatch: Any) -> None:
    """iptables in /usr/sbin, not in the PATH of the user (Debian)"""
    def which(name: str, path: Any = None) -> Any:
        return f"/usr/sbin/{name}" if path and "/usr/sbin" in path else None
    monkeypatch.setattr(preflight.shutil, "which", which)
    monkeypatch.setattr(preflight, "available_memory_mb", lambda: 100000)
    assert "iptables is not installed" not in details(
        preflight.check_machine(lambda *_, **__: Result(0), tmp_path))
    assert preflight.installed("iptables")


def test_memory(tmp_path: Path) -> None:
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 1 kB\nMemAvailable:  2097152 kB\n")
    assert preflight.available_memory_mb(str(meminfo)) == 2048


def test_running_containers() -> None:
    def runner(argv: list[str], timeout: int = 0) -> Result:
        return Result(0, "oar-server\nldap\nbuildx_buildkit\n")
    assert "2 container(s)" in (preflight.running_warning(runner) or "")


def test_no_running_container() -> None:
    assert preflight.running_warning(lambda argv: Result(0, "buildx_buildkit\n")) is None
    assert preflight.running_warning(lambda argv: Result(1, "permission denied")) is None


def test_oar_wait_failure() -> None:
    known = explain("Wait for OAR server container to be ready\nnon-zero return code")
    assert known is not None and "iotlab-local stop" in known[1]


def test_known_failures() -> None:
    assert explain("Duplicate become password prompt")[0].startswith("sudo")
    assert "disk" in explain("write error: No space left on device")[0]
    assert "Docker Hub" in explain("manifest unknown")[0]
    assert explain("something else") is None


def test_deployed_image() -> None:
    from iotlab_local import checks  # pylint: disable=import-outside-toplevel

    node = Node("m3-1", "aa", "172.16.10.1")

    def runner(wanted: str, running: str, code: int = 0):  # type: ignore[no-untyped-def]
        def fake(argv: list[str], timeout: int = 0) -> Result:
            return Result(code, wanted if "docker" in argv else running)
        return fake

    assert checks.check_deployed_image(node, runner("1\n", "1\n")).ok
    assert "previous image" in checks.check_deployed_image(node, runner("1", "2")).detail
    assert checks.check_deployed_image(node, runner("", "", 1)) is None
