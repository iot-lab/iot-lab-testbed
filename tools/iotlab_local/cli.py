"""Commands of iotlab-local."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from . import checks, preflight
from .checks import Check
from .runner import Runner, run
from .sudo import SudoError, ask_password, sudo_command

REPOSITORY = Path(__file__).resolve().parents[2]
CONFIG = REPOSITORY / "conf" / "local" / "local.yml"
ANSIBLE_CONFIG = REPOSITORY / "conf" / "local" / "ansible.cfg"
CALLBACKS = Path(__file__).resolve().parent / "callbacks"
# Syslog tag of the services whose name differs
LOG_TAGS = {"dhcp": "dhcpd", "tftp": "tftpd", "nfs": "nfsd", "dns": "bind", "www": "apache2"}
# Exit code of a command ended with Ctrl-C (128 + SIGINT)
INTERRUPTED = 130


def error(message: str, fix: str = "") -> int:
    """Print a failure and what to do, return the exit code"""
    print(f"Failed: {message}", file=sys.stderr)
    if fix:
        print(f"Fix: {fix}", file=sys.stderr)
    return 1


def check_installation() -> Optional[str]:
    """What is missing to run the playbooks"""
    if not (REPOSITORY / "playbooks" / "local" / "setup.yml").is_file():
        return "this checkout has no local testbed: git checkout local-testbed"
    if not shutil.which("ansible-playbook"):
        return "Ansible is not installed: see doc/LOCAL_TESTBED.md, Requirements"
    return None


def checkout_warning(runner: Runner = run) -> Optional[str]:
    """Commits of the local-testbed branch missing from this checkout"""
    result = runner(["git", "-C", str(REPOSITORY), "log", "--oneline", "HEAD..local-testbed"])
    if not result.ok or not result.output.strip():
        return None
    count = len(result.output.strip().splitlines())
    return f"this checkout misses {count} commit(s) of the branch local-testbed"


def run_playbook(name: str, extra: Optional[list[str]] = None, become: bool = True) -> int:
    """Run a playbook of the local testbed, its output also in a log file"""
    missing = check_installation()
    if missing:
        return error(missing)
    warning = checkout_warning()
    if warning:
        print(f"Warning: {warning}", file=sys.stderr)
    argv = ["ansible-playbook", f"playbooks/local/{name}.yml"] + (extra or [])
    password = None
    if become:
        try:
            password = ask_password()
        except SudoError as err:
            return error(str(err))
        if password is not None:
            # on stdin: never in a file or on a command line
            argv += ["--become-password-file", "-"]
    checks.STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_path = checks.STATE_DIR / f"{name}.log"
    env = dict(os.environ, ANSIBLE_CONFIG=str(ANSIBLE_CONFIG),
               ANSIBLE_CALLBACK_PLUGINS=str(CALLBACKS),
               ANSIBLE_CALLBACKS_ENABLED="iotlab_local")
    with open(log_path, "w", encoding="utf-8") as log:
        with subprocess.Popen(argv, cwd=REPOSITORY, env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True) as proc:
            assert proc.stdin is not None and proc.stdout is not None
            if password is not None:
                proc.stdin.write(password)
            proc.stdin.close()
            for line in proc.stdout:
                sys.stdout.write(line)
                log.write(line)
    if proc.returncode != 0:
        return error(f"{name} stopped on an error", f"read the error above, all the "
                     f"output is in {log_path}, then run ./iotlab-local check")
    return 0


def print_check(check: Check) -> None:
    """One step of a check"""
    state = "OK" if check.ok else "FAILED"
    detail = f"  ({check.detail})" if check.detail and check.ok else ""
    print(f"  {check.name:<12} {state}{detail}")
    if not check.ok:
        print(f"               {check.detail}")
        if check.fix:
            print(f"               Fix: {check.fix}")


def check_command(name: Optional[str], runner: Runner = run) -> int:
    """Check the testbed, or one of its nodes"""
    print("Testbed")
    for step in (checks.check_docker, checks.check_services, checks.check_nodes_network):
        result = step(runner)
        print_check(result)
        if not result.ok:
            return 1
    login = checks.check_login()
    print_check(login)
    portal = checks.check_portal()
    print_check(portal)

    nodes = checks.list_nodes(runner)
    selected = checks.select_nodes(nodes, name)
    if name and not selected:
        known = ", ".join(node.name for node in nodes)
        return error(f"unknown node {name}", f"the nodes are: {known}")
    if not selected:
        return error("no node configured", "add your nodes to conf/local/local.yml, "
                     "then ./iotlab-local setup")
    failed = not (login.ok and portal.ok)
    for node in selected:
        print(f"{node.name} ({node.ip})")
        steps = checks.check_node(node, runner)
        for result in steps:
            print_check(result)
        failed = failed or not steps[-1].ok
    print("Some checks failed." if failed else "Ready.")
    return 1 if failed else 0


def preflight_command(runner: Runner = run) -> int:
    """Every problem of this machine and of its configuration"""
    config = preflight.load_config(CONFIG) if CONFIG.is_file() else None
    problems = preflight.check_machine(runner,
                                       ssh_public_key=preflight.configured_ssh_key(config))
    if not CONFIG.is_file():
        problems.append(Check("Configuration", False, "no conf/local/local.yml",
                              f"cp {CONFIG}.example {CONFIG}, then edit it"))
    elif config is not None:
        problems.extend(preflight.check_config(config))
    warning = preflight.running_warning(runner)
    if warning:
        print(f"Warning: {warning}", file=sys.stderr)
    if not problems:
        print("Ready for the setup.")
        return 0
    print(f"{len(problems)} problem(s) to fix first:")
    for problem in problems:
        print_check(problem)
    return 1


def power_command(action: str, node: str, runner: Runner = run) -> int:
    """Power a node with the PoE switch"""
    table = runner(["docker", "exec", "site-command", "test", "-f",
                    "/etc/iotlab/node-power.json"])
    if not table.ok:
        return error("no PoE switch in this testbed (power mode manual, or not running)",
                     "switch the node by hand, or set power.mode: poe in "
                     "conf/local/local.yml")
    result = runner(["docker", "exec", "site-command", "iotlab-node-power", "--gateway",
                     action, node], timeout=180)
    if not result.ok:
        return error(f"{action} of {node}: {result.output.strip()}",
                     "./iotlab-local logs site-command")
    print(f"{node}: {action} done")
    return 0


def logs_command(service: str, follow: bool) -> int:
    """Logs of a service"""
    if service not in checks.SERVICES:
        return error(f"unknown service {service}", f"one of {', '.join(checks.SERVICES)}")
    argv = ["journalctl", "-t", LOG_TAGS.get(service, service), "-n", "100", "--no-pager"]
    if follow:
        argv.append("-f")
    return subprocess.call(argv)


def device_mounts(device: str, runner: Runner = run) -> list[str]:
    """Mounted partitions of a device"""
    result = runner(["lsblk", "-nrpo", "NAME,MOUNTPOINT", device])
    return [fields[0] for fields in map(str.split, result.output.splitlines())
            if len(fields) == 2]


def sdcard_command(node: str, device: str, runner: Runner = run) -> int:
    """Write the SD card of a Raspberry Pi node"""
    if not Path(device).is_block_device():
        return error(f"{device} is not a disk", "find your card with: lsblk")
    code = run_playbook("sdcard", ["-e", f"node={node}"], become=False)
    if code:
        return code
    image = checks.STATE_DIR / "sdcard" / f"{node}.img"
    if not image.is_file():
        return error(f"no image {image}", "use the name of a Raspberry Pi node")
    print(runner(["lsblk", "-o", "NAME,SIZE,MODEL,MOUNTPOINT", device]).output)
    if input(f"Erase {device} and write {image.name}? Type yes: ") != "yes":
        return error("cancelled")
    for partition in device_mounts(device, runner):
        if not runner(["udisksctl", "unmount", "-b", partition]).ok:
            return error(f"{partition} is in use", "close what uses the card")
    sudo = sudo_command()
    write = subprocess.call([sudo, "dd", f"if={image}", f"of={device}", "bs=4M",
                             "conv=fsync", "status=progress"])
    if write != 0:
        return error("writing the card failed",
                     "an I/O error means a bad card or reader: try another one")
    check = subprocess.call([sudo, "cmp", "-n", str(image.stat().st_size),
                             str(image), device])
    if check != 0:
        return error("the card doesn't hold what was written", "try another card")
    print(f"{device} is ready: put it in {node}.")
    return 0


def parser() -> argparse.ArgumentParser:
    """Command line"""
    main_parser = argparse.ArgumentParser(
        prog="iotlab-local", description="Local IoT-LAB testbed (doc/LOCAL_TESTBED.md)")
    commands = main_parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preflight", help="check this machine and its configuration")
    commands.add_parser("setup", help="install or update the testbed on this machine")
    commands.add_parser("start", help="start the testbed")
    stop = commands.add_parser("stop", help="stop the testbed")
    stop.add_argument("--force", action="store_true", help="even with experiments")
    check = commands.add_parser("check", help="find what doesn't work, and how to fix it")
    check.add_argument("node", nargs="?", help="one node, every node by default")
    logs = commands.add_parser("logs", help="logs of a service")
    logs.add_argument("service")
    logs.add_argument("-f", "--follow", action="store_true")
    power = commands.add_parser(
        "power", help="power a node (PoE switch): interrupts its experiment, "
        "and the open node of a gateway")
    power.add_argument("node")
    power.add_argument("action", choices=("on", "off", "cycle"))
    sdcard = commands.add_parser("sdcard", help="write the SD card of a Raspberry Pi node")
    sdcard.add_argument("node")
    sdcard.add_argument("device", help="the card, for example /dev/sdb")
    return main_parser


def main(argv: list[str]) -> int:
    """Run a command, Ctrl-C ends it without a traceback"""
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]
    args = parser().parse_args(argv)
    try:
        return run_command(args)
    except KeyboardInterrupt:
        print()
        return INTERRUPTED


def run_command(args: argparse.Namespace) -> int:
    """The command of the arguments"""
    if args.command == "preflight":
        return preflight_command()
    if args.command == "setup":
        code = preflight_command() or run_playbook("setup")
        return code or check_command(None)
    if args.command == "start":
        code = run_playbook("start")
        return code or check_command(None)
    if args.command == "stop":
        return run_playbook("stop", ["-e", "local_stop_force=true"] if args.force else [])
    if args.command == "check":
        return check_command(args.node)
    if args.command == "logs":
        return logs_command(args.service, args.follow)
    if args.command == "power":
        return power_command(args.action, args.node)
    return sdcard_command(args.node, args.device)
