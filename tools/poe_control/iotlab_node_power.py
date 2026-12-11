#!/usr/bin/env python3
"""Power on, off or cycle an open Linux node powered directly by a PoE port
of the switch, not behind a gateway (gw_type none: Jetson, Raspberry Pi).

Installed on the site host as /usr/local/bin/iotlab-node-power, forced
command of the site manager ssh key in the authorized_keys of root: the
site manager can only power the nodes of the table, never reconfigure the
switch, and has no switch credentials.

    ssh -p 2222 root@<site host> cycle jetson-nano-1

Usage: iotlab_node_power.py [--gateway] <on|off|cycle> <node>
       (SSH_ORIGINAL_COMMAND when run as a forced command)

--gateway allows the gateways of the table, for the commands run on this
host. The forced command has no option: the site manager only powers the
open Linux nodes.

Files (iot-lab-testbed, install_poe_control):
  /etc/iotlab/node-power.json    switch type and user, port of each node
                                 and node aliases
  /etc/iotlab/node-power.secret  switch password (root only)

Returns 0 on success, 1 on a switch failure, 2 on a usage error.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import re
import shlex
import subprocess
import sys
import time
from typing import Optional

TABLE_PATH = "/etc/iotlab/node-power.json"
SECRET_PATH = "/etc/iotlab/node-power.secret"
POE_CONTROL = "/usr/local/bin/poe_control.py"
# Container of the NFS server of the nodes (NFS root)
NFS_CONTAINER = "nfs"
COMMAND_TIMEOUT = 30
ACTIONS = ("on", "off", "cycle")
# Seconds without power in a cycle: the node has to really power off
# Seconds without power before powering a node on again: after a shorter
# cut, a Jetson may stay powered but not start (no link, no DHCP), 6 to 8s
# are not always enough
MIN_OFF_SECONDS = 15
# Time of the last power off of each node, for an on soon after an off (stop
# then start of a node by its user)
STATE_DIR = "/run/iotlab-node-power"
POE_CONTROL_TIMEOUT = 120

NODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)*$")

LOGGER = logging.getLogger("iotlab-node-power")


class UsageError(ValueError):
    """Invalid command"""


def parse_command(argv: list[str], ssh_command: Optional[str]) -> tuple[str, str]:
    """Action and short node name, from the forced command or the arguments

    >>> parse_command([], 'cycle jetson-nano-1.site1.example.org')
    ('cycle', 'jetson-nano-1')
    >>> parse_command(['on', 'node-custom-7'], None)
    ('on', 'node-custom-7')
    >>> parse_command([], 'cycle a; reboot')
    Traceback (most recent call last):
    iotlab_node_power.UsageError: expected: <on|off|cycle> <node>
    >>> parse_command([], 'reboot node-custom-7')
    Traceback (most recent call last):
    iotlab_node_power.UsageError: invalid action: 'reboot'
    >>> parse_command([], 'on ../etc')
    Traceback (most recent call last):
    iotlab_node_power.UsageError: invalid node: '../etc'
    """
    args = shlex.split(ssh_command) if ssh_command is not None else argv
    if len(args) != 2:
        raise UsageError("expected: <on|off|cycle> <node>")
    action, node = args
    if action not in ACTIONS:
        raise UsageError(f"invalid action: {action!r}")
    if not NODE_RE.match(node):
        raise UsageError(f"invalid node: {node!r}")
    return action, node.split(".")[0]


def load_table(path: Optional[str] = None) -> dict:
    """Node power table of the site"""
    with open(path or TABLE_PATH, encoding="utf-8") as table:
        return json.load(table)


def node_port(table: dict, node: str) -> dict:
    """Switch port of a node or of its alias

    >>> table = {'nodes': {'node-custom-7': {'switch': '192.168.14.2', 'port': 27,
    ...                                      'stack': 2}},
    ...          'aliases': {'jetson-nano-1': 'node-custom-7'}}
    >>> node_port(table, 'jetson-nano-1')['port']
    27
    >>> node_port(table, 'custom-1')
    Traceback (most recent call last):
    iotlab_node_power.UsageError: not a PoE powered node: 'custom-1'
    """
    name = table.get("aliases", {}).get(node, node)
    try:
        return table["nodes"][name]
    except KeyError:
        raise UsageError(f"not a PoE powered node: {node!r}") from None


def poe_control_argv(table: dict, port: dict, action: str) -> list[str]:
    """poe_control.py command of a PoE action, with the same options as the
    switch playbooks (roles/nodes/switch) for each switch type

    >>> port = {'switch': '192.168.14.2', 'port': 27, 'stack': 2}
    >>> poe_control_argv({'switch_type': 'cisco', 'switch_user': 'root'}, port, 'stop')[2:]
    ['--type', 'cisco', '--switch', '192.168.14.2', '--action', 'stop', '--ports', '27', \
'--stack', '2', '--user', 'root']
    >>> poe_control_argv({'switch_type': 'juniper'}, port, 'start')[2:]
    ['--type', 'juniper', '--switch', '192.168.14.2', '--action', 'start', '--ports', '27']
    >>> poe_control_argv({'switch_type': 'snmp'}, port, 'start')[2:]
    ['--type', 'snmp', '--switch', '192.168.14.2', '--action', 'start', '--ports', '27', \
'--stack', '2']
    """
    switch_type = table["switch_type"]
    argv = [sys.executable, POE_CONTROL, "--type", switch_type,
            "--switch", port["switch"], "--action", action,
            "--ports", str(port["port"])]
    if switch_type in ("cisco", "sg350", "tplink", "snmp"):
        argv += ["--stack", str(port.get("stack", 1))]
    if switch_type in ("cisco", "sg350"):
        argv += ["--user", table.get("switch_user", "root")]
    return argv


def read_secret(path: Optional[str] = None) -> str:
    """Switch password, empty if none"""
    try:
        with open(path or SECRET_PATH, encoding="utf-8") as secret:
            return secret.read().strip()
    except FileNotFoundError:
        return ""


def poe(table: dict, port: dict, action: str) -> int:
    """Run one PoE action on the switch"""
    env = dict(os.environ, POE_PASSWORD=read_secret())
    try:
        proc = subprocess.run(poe_control_argv(table, port, action), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True, timeout=POE_CONTROL_TIMEOUT,
                              check=False)
    except subprocess.TimeoutExpired:
        LOGGER.error("%s %s:%s: timeout", action, port["switch"], port["port"])
        return 1
    level = logging.INFO if proc.returncode == 0 else logging.ERROR
    LOGGER.log(level, "%s %s:%s: %d %s", action, port["switch"], port["port"],
               proc.returncode, proc.stdout.strip())
    return 0 if proc.returncode == 0 else 1


def reset_nfs_connections(ip_addr: str) -> int:
    """Destroy the NFS connections of a powered off node in the nfs
    container (one reset, to a node without power). Left alone, nfsd closes
    them later with a FIN it retransmits for a minute to the rebooting node:
    packets the U-Boot of a Jetson may hang on. ss -K needs a kernel with
    CONFIG_INET_DIAG_DESTROY. A failure is logged, the power command goes on.
    """
    try:
        pid = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Pid}}", NFS_CONTAINER],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
            timeout=COMMAND_TIMEOUT, check=True).stdout.strip()
        if not pid.isdigit() or pid == "0":
            raise ValueError(f"{NFS_CONTAINER} not running: {pid!r}")
        proc = subprocess.run(
            ["nsenter", "-t", pid, "-n", "ss", "-K", "-t", "dst", ip_addr],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True,
            timeout=COMMAND_TIMEOUT, check=False)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        LOGGER.error("reset of the NFS connections of %s: %s", ip_addr, err)
        return 1
    level = logging.INFO if proc.returncode == 0 else logging.ERROR
    LOGGER.log(level, "reset of the NFS connections of %s: %d %s", ip_addr,
               proc.returncode, proc.stdout.strip())
    return 0 if proc.returncode == 0 else 1


def state_path(table: dict, node: str) -> str:
    """Power off time file of a node, by its name in the table (not the
    alias)"""
    return os.path.join(STATE_DIR, table.get("aliases", {}).get(node, node))


def record_off(table: dict, node: str) -> None:
    """Remember when the node was powered off"""
    try:
        os.makedirs(STATE_DIR, mode=0o755, exist_ok=True)
        with open(state_path(table, node), "w", encoding="utf-8") as state:
            state.write(f"{time.time()}\n")
    except OSError as err:
        LOGGER.error("%s: power off time not recorded: %s", node, err)


def wait_min_off(table: dict, node: str) -> None:
    """Wait until the node has been off for MIN_OFF_SECONDS, if it was
    powered off recently"""
    try:
        with open(state_path(table, node), encoding="utf-8") as state:
            off_time = float(state.read().strip())
    except (OSError, ValueError):
        return
    remaining = off_time + MIN_OFF_SECONDS - time.time()
    if remaining > 0:
        LOGGER.info("%s: powered off %.0fs ago, on in %.0fs", node,
                    MIN_OFF_SECONDS - remaining, remaining)
        time.sleep(remaining)


def power_on(table: dict, port: dict, node: str) -> int:
    """Power a node on, at least MIN_OFF_SECONDS after its power off"""
    wait_min_off(table, node)
    result = poe(table, port, "start")
    if result == 0:
        try:
            os.remove(state_path(table, node))
        except OSError:
            pass
    return result


def power(table: dict, action: str, node: str) -> int:
    """Power on, off or cycle a node. Once off, its NFS connections are
    reset (reset_nfs_connections). A node is never powered on again less
    than MIN_OFF_SECONDS after its power off."""
    port = node_port(table, node)
    LOGGER.info("%s %s", action, node)
    if action == "on":
        return power_on(table, port, node)
    if poe(table, port, "stop"):
        return 1
    record_off(table, node)
    if port.get("ip"):
        reset_nfs_connections(port["ip"])
    if action == "off":
        return 0
    return power_on(table, port, node)


def setup_logging() -> None:
    """Log to syslog"""
    try:
        handler: logging.Handler = logging.handlers.SysLogHandler(address="/dev/log")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("iotlab-node-power: %(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def check_gateway(table: dict, node: str, allowed: bool) -> None:
    """Refuse a gateway without --gateway"""
    if node_port(table, node).get("gateway") and not allowed:
        raise UsageError(f"{node} is a gateway: --gateway needed")


def main(argv: list[str]) -> int:
    """Power on, off or cycle a node"""
    setup_logging()
    try:
        ssh_command = os.environ.get("SSH_ORIGINAL_COMMAND")
        args = argv[1:]
        # the option of the local command line only, never of a forced command
        gateway = ssh_command is None and args[:1] == ["--gateway"]
        action, node = parse_command(args[1:] if gateway else args, ssh_command)
        table = load_table()
        check_gateway(table, node, gateway)
        return power(table, action, node)
    except UsageError as err:
        print(err, file=sys.stderr)
        LOGGER.warning("refused: %s", err)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
