"""Checks before a setup: every problem at once, each with its fix. The
playbooks check again, in the local/preflight role."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional

from .checks import Check
from .runner import Runner, run

COMMANDS = {
    "docker": "install Docker with the compose plugin",
    "ansible-playbook": "install Ansible: see doc/LOCAL_TESTBED.md, Requirements",
    "rsync": "sudo apt install rsync",
    "iptables": "sudo apt install iptables",
    "nmcli": "sudo apt install network-manager",
    "ssh-keygen": "sudo apt install openssh-client",
}
# The commands run as root by the playbooks (iptables) are in the sbin
# directories, not in the PATH of a user on Debian
SBIN_DIRS = ("/usr/local/sbin", "/usr/sbin", "/sbin")
MIN_MEMORY_MB = 2048
MIN_DISK_GB = 10
SSH_KEYS = ("id_ed25519.pub", "id_ecdsa.pub", "id_rsa.pub")
MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")
ARCHI_RE = re.compile(r"^[a-z0-9_-]+:[a-z0-9_-]+$")
GW_TYPES = ("none", "iotlab", "rpi2", "rpi3", "rpi4", "rpi5")
GROUPS = ("m3", "a8", "custom", "node_custom")
IMAGE_BOARDS = ("a8", "rpi2", "rpi3", "rpi4", "rpi5")
TESTBED_CONTAINERS = frozenset({
    "dns", "ldap", "testbed-manager", "oar-postgres", "oar-frontend", "oar-server",
    "oar-api", "site-manager", "dhcp", "tftp", "tftp-open-linux", "nfs",
    "site-command", "cron"})


def available_memory_mb(meminfo: str = "/proc/meminfo") -> int:
    """Memory available on this machine"""
    match = re.search(r"MemAvailable:\s+(\d+) kB", Path(meminfo).read_text())
    return int(match.group(1)) // 1024 if match else 0


def installed(name: str) -> bool:
    """The command is in the PATH or in a sbin directory"""
    return bool(shutil.which(name) or shutil.which(name, path=os.pathsep.join(SBIN_DIRS)))


def configured_ssh_key(config: Any) -> Optional[str]:
    """local_user.ssh_public_key of conf/local/local.yml, None when not set"""
    if not isinstance(config, dict):
        return None
    key = (config.get("local_user") or {}).get("ssh_public_key")
    return str(key) if key else None


def check_machine(runner: Runner = run, home: Optional[Path] = None,
                  ssh_public_key: Optional[str] = None) -> list[Check]:
    """Problems of this machine. ssh_public_key: the public key file set in
    the configuration (local_user.ssh_public_key), any file name; without
    it, one of SSH_KEYS in ~/.ssh, as the role local/preflight"""
    problems = [Check(name, False, f"{name} is not installed", fix)
                for name, fix in COMMANDS.items() if not installed(name)]
    if shutil.which("docker") and not runner(["docker", "compose", "version"]).ok:
        problems.append(Check("Docker", False, "the compose plugin is missing",
                              "install the docker-compose-plugin package"))
    if ssh_public_key:
        key_file = Path(ssh_public_key).expanduser()
        if home is not None and ssh_public_key.startswith("~/"):
            key_file = home / ssh_public_key[2:]
        if not key_file.is_file():
            problems.append(Check("SSH key", False,
                                  f"local_user.ssh_public_key: {ssh_public_key} not found",
                                  "fix the path in conf/local/local.yml"))
    else:
        ssh_dir = (home or Path.home()) / ".ssh"
        if not any((ssh_dir / key).is_file() for key in SSH_KEYS):
            problems.append(Check("SSH key", False, "no ssh key in ~/.ssh",
                                  "ssh-keygen -t ed25519, or set local_user.ssh_public_key "
                                  "in conf/local/local.yml"))
    memory = available_memory_mb()
    if memory < MIN_MEMORY_MB:
        problems.append(Check("Memory", False, f"only {memory} MB available",
                              f"free at least {MIN_MEMORY_MB} MB: close some programs"))
    if not (Path("/sys/module/nfsd").exists() or runner(["modinfo", "nfsd"]).ok):
        problems.append(Check("NFS", False, "no nfsd module in this kernel",
                              "install the nfs-kernel-server package"))
    return problems


def running_warning(runner: Runner = run) -> Optional[str]:
    """Containers of the testbed already running: a new setup is allowed, the
    testbed starts at boot and the setup is idempotent, but containers of an
    earlier session can keep OAR from answering"""
    result = runner(["docker", "ps", "--format", "{{.Names}}"])
    if not result.ok:
        return None
    running = TESTBED_CONTAINERS.intersection(result.output.split())
    if not running:
        return None
    return (f"{len(running)} container(s) of the testbed already running. If the "
            "setup stops on OAR: ./iotlab-local stop, then ./iotlab-local setup")


def check_config(config: Any, sys_net: str = "/sys/class/net",
                 disk_path: str = "/") -> list[Check]:
    """Problems of conf/local/local.yml, every one of them"""
    if not isinstance(config, dict):
        return [Check("Configuration", False, "conf/local/local.yml is empty",
                      "copy local.yml.example and edit it")]
    problems = []
    interface = config.get("nodes_interface")
    if not interface:
        problems.append(Check("Configuration", False, "nodes_interface is missing",
                              "set it, list your interfaces with: ip -br link"))
    elif not os.path.exists(f"{sys_net}/{interface}"):
        problems.append(Check("Configuration", False,
                              f"the interface {interface} doesn't exist",
                              "plug the adapter in, or fix nodes_interface: ip -br link"))
    mode = (config.get("power") or {}).get("mode", "manual")
    if mode not in ("manual", "poe"):
        problems.append(Check("Configuration", False, f"power.mode {mode!r}",
                              "use manual or poe"))
    for board in config.get("gateway_rootfs_tags") or {}:
        if board not in IMAGE_BOARDS:
            problems.append(Check("Configuration", False,
                                  f"gateway_rootfs_tags: unknown board {board}",
                                  f"one of {', '.join(IMAGE_BOARDS)}"))
    problems.extend(check_nodes(config.get("nodes"), mode))
    free_gb = shutil.disk_usage(disk_path).free // 2**30
    if free_gb < MIN_DISK_GB:
        problems.append(Check("Disk", False, f"only {free_gb} GB free",
                              f"free at least {MIN_DISK_GB} GB, or set iotlab_dir"))
    return problems


def check_nodes(nodes: Any, mode: str) -> list[Check]:
    """Problems of the list of nodes"""
    if not nodes:
        return [Check("Configuration", False, "no node configured",
                      "add your nodes, see conf/local/local.yml.example")]
    problems = []
    # MAC address -> whether the nodes seen with it all have a usbserial
    seen: dict[str, bool] = {}
    for index, node in enumerate(nodes, start=1):
        name = node.get("alias") or f"node {index}"

        def problem(detail: str, fix: str, name: str = name) -> None:
            problems.append(Check("Configuration", False, f"{name}: {detail}", fix))

        mac = str(node.get("hwaddr", ""))
        # The open nodes of a gateway with several open nodes share its MAC
        # address, each with the usbserial of its probe; the role
        # local/preflight checks the rest (group, serials, one gateway)
        usbserial = bool(node.get("usbserial"))
        if not MAC_RE.match(mac):
            problem(f"invalid MAC address {mac!r}", "the format is dc:a6:32:00:00:01")
        elif mac.lower() in seen and not (seen[mac.lower()] and usbserial):
            problem(f"MAC address {mac} used twice",
                    "each node has its own, except the open nodes of one gateway, "
                    "each with its usbserial (doc/LOCAL_TESTBED.md)")
        seen[mac.lower()] = seen.get(mac.lower(), True) and usbserial
        if node.get("group") not in GROUPS:
            problem(f"group {node.get('group')!r}", f"one of {', '.join(GROUPS)}")
        if not ARCHI_RE.match(str(node.get("archi", ""))):
            problem(f"archi {node.get('archi')!r}", "the format is <board>:<radio>")
        gw_type = node.get("gw_type")
        if gw_type not in GW_TYPES:
            problem(f"gw_type {gw_type!r}", f"one of {', '.join(GW_TYPES)}")
        elif gw_type == "none" and mode != "poe":
            problem("an open Linux node without gateway needs power.mode poe",
                    "set power.mode: poe, with the switch and the port of the node")
    return problems


def load_config(path: Path) -> Any:
    """conf/local/local.yml. PyYAML comes with Ansible: None without it, the
    role local/preflight checks the configuration then."""
    try:
        import yaml  # pylint: disable=import-outside-toplevel
    except ImportError:
        return None
    return yaml.safe_load(path.read_text())
