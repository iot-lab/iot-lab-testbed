"""Checks of a running local testbed. Each one tells what is wrong and how to
fix it: the user doesn't know the services behind the testbed."""

from __future__ import annotations

import base64
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .runner import Runner, run

STATE_DIR = Path.home() / ".local" / "share" / "iotlab-local"
API_URL = "http://127.0.0.1:8081/api"
# The API through the www container: Apache authenticates it as the user
PORTAL_API_URL = "http://127.0.0.1:8080/api"
NODES_BRIDGE = "br-iotlab-nodes"
SERVICES = (
    "dns", "ldap", "testbed-manager", "www", "oar-postgres", "oar-server", "oar-api",
    "oar-frontend", "site-manager", "site-command", "dhcp", "tftp",
    "tftp-open-linux", "nfs", "cron", "websocket",
)
HOST_RE = re.compile(
    r"host (?P<name>\S+) \{hardware ethernet (?P<mac>[0-9a-fA-F:]+); "
    r"fixed-address (?P<ip>[0-9.]+);")
# The other open nodes of a gateway with several open nodes: no DHCP entry,
# a comment line of configure_dhcp
OPEN_NODE_RE = re.compile(
    r"# (?P<name>\S+) \((?P<ip>[0-9.]+)\): open node of the gateway with MAC "
    r"(?P<mac>[0-9a-fA-F:]+)")
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
               "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
               "-o", "LogLevel=ERROR"]
# ttyON_RPI3 matches any USB serial port of a gateway, not an open node
SERIAL_RE = re.compile(r"ttyON_(?!RPI3)\w+")


@dataclass
class Check:
    """Result of a step"""

    name: str
    ok: bool
    detail: str = ""
    fix: str = ""


@dataclass
class Node:
    """A node of the DHCP configuration"""

    name: str
    mac: str
    ip: str
    # an open node of a gateway with several open nodes: the name of the
    # gateway, which serves its address (gateway-server-network)
    gateway: str = ""

    @property
    def is_gateway(self) -> bool:
        """The gateways are on 172.16, the open Linux nodes on 10.0"""
        return self.ip.startswith("172.16.")


def check_docker(runner: Runner = run) -> Check:
    """Docker usable by this user"""
    result = runner(["docker", "ps", "-q"])
    if result.ok:
        return Check("Docker", True)
    if "permission denied" in result.output.lower():
        return Check("Docker", False, "your account can't use Docker",
                     "sudo usermod -aG docker $USER, then log in again")
    if result.code == 127:
        return Check("Docker", False, "Docker is not installed",
                     "install Docker with the compose plugin")
    return Check("Docker", False, "the Docker service doesn't answer",
                 "sudo systemctl start docker")


def check_services(runner: Runner = run) -> Check:
    """Every service of the testbed running"""
    result = runner(["docker", "ps", "--format", "{{.Names}}"])
    running = set(result.output.split())
    missing = [service for service in SERVICES if service not in running]
    if not missing:
        return Check("Services", True)
    if len(missing) == len(SERVICES):
        return Check("Services", False, "the testbed is not running",
                     "./iotlab-local start (./iotlab-local setup the first time)")
    return Check("Services", False, f"not running: {', '.join(missing)}",
                 f"./iotlab-local logs {missing[0]}, then ./iotlab-local start")


def check_nodes_network(runner: Runner = run) -> Check:
    """Link of the bridge of the nodes: down, no node can answer"""
    result = runner(["ip", "-br", "link", "show", NODES_BRIDGE])
    if not result.ok:
        return Check("Nodes network", False, f"{NODES_BRIDGE} doesn't exist",
                     "./iotlab-local start")
    fields = result.output.split()
    if len(fields) > 1 and fields[1] == "DOWN":
        return Check("Nodes network", False, "no link on the interface of the nodes",
                     "check that the USB Ethernet adapter is plugged in, and its "
                     "cable to the switch")
    return Check("Nodes network", True)


def http_status(url: str, login: Optional[str] = None, password: Optional[str] = None) -> int:
    """HTTP status of a GET with these credentials (none without login), 0
    without answer"""
    request = urllib.request.Request(url)
    if login is not None:
        token = base64.b64encode(f"{login}:{password}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status)
    except urllib.error.HTTPError as err:
        return int(err.code)
    except OSError:
        return 0


def check_login(state_dir: Path = STATE_DIR,
                status: Callable[[str, str, str], int] = http_status) -> Check:
    """Account of the user accepted by the REST API"""
    try:
        login, encoded = (state_dir / "iotlabrc").read_text().strip().split(":", 1)
        password = base64.b64decode(encoded).decode()
    except (OSError, ValueError):
        return Check("Login", False, "no credentials of the local testbed",
                     "./iotlab-local setup")
    code = status(f"{API_URL}/user", login, password)
    if code == 200:
        return Check("Login", True, login)
    if code == 0:
        return Check("Login", False, "the REST API doesn't answer",
                     "./iotlab-local logs testbed-manager")
    return Check("Login", False, f"the REST API refuses {login} (HTTP {code})",
                 "./iotlab-local logs testbed-manager; "
                 "the LDAP account is reset by ./iotlab-local setup")


def check_portal(status: Callable[[str], int] = http_status) -> Check:
    """The API of the web portal, without credentials: Apache sends the ones
    of the user"""
    code = status(f"{PORTAL_API_URL}/user")
    if code == 200:
        return Check("Web portal", True, "http://localhost:8080/testbed/")
    if code == 0:
        return Check("Web portal", False, "www doesn't answer on 127.0.0.1:8080",
                     "./iotlab-local logs www")
    if code == 401:
        return Check("Web portal", False,
                     "Apache doesn't send the current password of the user",
                     "ansible-playbook -K playbooks/local/setup.yml --tags www")
    return Check("Web portal", False, f"the API answers HTTP {code} through www",
                 "./iotlab-local logs www; ./iotlab-local logs testbed-manager")


def list_nodes(runner: Runner = run) -> list[Node]:
    """Nodes of the testbed, from the configuration of the DHCP server"""
    result = runner(["docker", "exec", "dhcp", "cat", "/etc/dhcp/dhcpd.conf"])
    nodes = [Node(**match.groupdict()) for match in HOST_RE.finditer(result.output)]
    gateways = {node.mac.lower(): node.name for node in nodes}
    for match in OPEN_NODE_RE.finditer(result.output):
        open_node = Node(**match.groupdict())
        open_node.gateway = gateways.get(open_node.mac.lower(), "")
        nodes.append(open_node)
    return nodes


def ssh(node: Node, command: str, runner: Runner = run) -> Check:
    """Run a command on a node"""
    result = runner(["ssh", *SSH_OPTIONS, f"root@{node.ip}", command], timeout=15)
    return Check("SSH", result.ok, result.output.strip())


def has_boot_files(node: Node, runner: Runner) -> bool:
    """The boot files of a gateway on the TFTP server: <ip>/boot.scr for the
    U-Boot gateways (A8, Raspberry Pi 2/3/4), <MAC with dashes>/config.txt
    for the EEPROM network boot of the Raspberry Pi 5 (TFTP_PREFIX=2)"""
    uboot = runner(["docker", "exec", "tftp", "test", "-e", f"/var/tftpd/{node.ip}/boot.scr"])
    if uboot.ok:
        return True
    mac_dir = node.mac.lower().replace(":", "-")
    eeprom = runner(["docker", "exec", "tftp", "test", "-e", f"/var/tftpd/{mac_dir}/config.txt"])
    return eeprom.ok


def why_no_network(node: Node, runner: Runner) -> Check:
    """The node doesn't answer: how far did its boot go"""
    if node.gateway:
        return Check("Network", False,
                     f"its gateway {node.gateway} doesn't serve its address",
                     f"./iotlab-local check {node.gateway} first; its configuration "
                     f"needs conf/open_node<N>/ip {node.ip} (./iotlab-local setup)")
    logs = runner(["docker", "logs", "--since", "2h", "dhcp"]).output
    if f"DHCPACK on {node.ip}" not in logs:
        return Check("Network", False, "no DHCP request from this node",
                     f"check its power and its cable, and its MAC address {node.mac} "
                     f"in conf/local/local.yml; with a PoE switch: "
                     f"./iotlab-local power {node.name} cycle")
    if node.is_gateway and not has_boot_files(node, runner):
        return Check("Network", False, "its boot files are not on the TFTP server",
                     "./iotlab-local setup, then power cycle the node")
    root = runner(["docker", "exec", "nfs", "test", "-e",
                   f"/iotlab/images/{node.ip}/image/sbin/init"])
    if not root.ok:
        return Check("Network", False, "its root filesystem is not deployed",
                     "./iotlab-local setup, then power cycle the node")
    return Check("Network", False,
                 "it asked for an address, then stopped: it doesn't finish its boot",
                 "connect a serial console to see its boot, or power cycle it")


def check_oar(node: Node, runner: Runner) -> Check:
    """State of the node for the experiments"""
    # network_address and state, the OAR name of the node is its full name
    query = ("select network_address, state from resources where network_address like "
             f"'{node.name}.%' or network_address = '{node.name}'")
    result = runner(["docker", "exec", "oar-postgres", "psql", "-U", "oar", "-d", "oar",
                     "-At", "-F", " ", "-c", query])
    rows = [line.split() for line in result.output.splitlines() if len(line.split()) == 2]
    states = {state for _, state in rows}
    oar_name = rows[0][0] if rows else node.name
    if not result.ok or not states:
        return Check("Experiments", False, "this node is not known",
                     "./iotlab-local setup")
    if states == {"Alive"}:
        return Check("Experiments", True)
    return Check("Experiments", False,
                 f"state {', '.join(sorted(states))}: experiments are refused",
                 f"it comes back alone once it answers, or now: docker exec oar-server "
                 f"oarnodesetting -s Alive -h {oar_name}")


def check_deployed_image(node: Node, runner: Runner) -> Optional[Check]:
    """The node runs the image deployed for it: a node keeps the one it booted.
    None when it can't be told (no marker: Yocto image, image of a user)."""
    wanted = runner(["docker", "exec", "nfs", "stat", "-L", "-c", "%Y",
                     f"/iotlab/images/{node.ip}/image/.complete"])
    running = ssh(node, "stat -c %Y /.complete", runner)
    if not wanted.ok or not running.ok:
        return None
    if wanted.output.strip() == running.detail:
        return Check("Image", True)
    return Check("Image", False, "the node still runs its previous image",
                 f"reboot it: ./iotlab-local power {node.name} cycle")


def check_node(node: Node, runner: Runner = run) -> list[Check]:
    """Steps of a node, up to the first failure"""
    steps: list[Check] = []
    if not runner(["ping", "-c", "2", "-W", "2", node.ip]).ok:
        steps.append(why_no_network(node, runner))
        return steps
    steps.append(Check("Network", True))

    login = ssh(node, "true", runner)
    if not login.ok:
        steps.append(Check("SSH", False, "the node answers ping, not SSH",
                           f"wait for its boot; if it stays so, "
                           f"./iotlab-local power {node.name} cycle"))
        return steps
    steps.append(Check("SSH", True))

    deployed = check_deployed_image(node, runner)
    if deployed is not None:
        steps.append(deployed)
        if not deployed.ok:
            return steps

    if node.is_gateway:
        status = runner(["curl", "-s", "-o", "/dev/null", "-m", "5", "-w", "%{http_code}",
                         f"http://{node.ip}:8080/status"])
        if status.output.strip() != "200":
            steps.append(Check("Gateway", False, "the gateway server doesn't answer",
                               f"ssh root@{node.ip} tail "
                               "/var/log/gateway-server/gateway-server.log"))
            return steps
        steps.append(Check("Gateway", True))

        ports = ssh(node, "ls /dev/iotlab/ 2>/dev/null", runner).detail
        if not SERIAL_RE.search(ports):
            usb = ssh(node, "lsusb", runner).detail
            steps.append(Check(
                "Open node", False, f"no serial port of the open node. USB:\n{usb}",
                "check its USB cable; a board present in this list needs a newer "
                "image: gateway_rootfs_tags in conf/local/local.yml"))
            return steps
        steps.append(Check("Open node", True))

    steps.append(check_oar(node, runner))
    return steps


def select_nodes(nodes: list[Node], name: Optional[str]) -> list[Node]:
    """Every node, or the node of this name"""
    return [node for node in nodes if name is None or node.name == name]
