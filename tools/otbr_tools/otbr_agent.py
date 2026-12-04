#! /usr/bin/env python3

"""otbr-agent wrapper: a Thread border router on the SSH frontend, made of
the OpenThread RCP firmware of a node and of otbr-agent, for a regular user.

* Verify the given arguments (interface name, prefix, ports)
* Connect to the serial port of the node as the user (socat): the firewall
  of the frontend only lets the owner of a running experiment reach it
* Run otbr-agent with fixed arguments, give its CLI socket to the user
* Route the prefix to the Thread interface and publish it in the Thread
  network
* Remove everything on exit

Several instances run at the same time: one Thread interface, CLI socket,
data directory and prefix each.
"""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import pwd
import re
import select
import shutil
import signal
import subprocess
import sys
import time
import tty
from types import FrameType
from typing import Optional

import iotlabsudo.execuser
import iotlabsudo.ipv6

logging.basicConfig()
LOGGER = logging.getLogger()

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
BIN = os.path.join(SCRIPT_DIR, 'bin')
OTBR_AGENT = os.path.join(BIN, 'otbr-agent')
OT_CTL = os.path.join(BIN, 'ot-ctl')
SOCAT = '/usr/bin/socat'
SETPRIV = '/usr/bin/setpriv'

# serial port of the open node on its gateway
SERIAL_PORT = 20000
SERIAL_CONNECT_TIMEOUT = 5
# socat -d -d message once both ends are open
SOCAT_CONNECTED = 'starting data transfer loop'

RUN_DIR = '/run/otbr_agent'
CLI_SOCKET = '/run/openthread-{ifname}.sock'
CLI_LOCK = '/run/openthread-{ifname}.lock'
CLI_TIMEOUT = 10

IFNAME_RE = re.compile(r'wpan[0-9]{1,3}')
# node names: m3-100, m3-100.site1.example.org, nrf52840dk-3
HOST_RE = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*(\.[a-z0-9]+(-[a-z0-9]+)*)*')

# required by otbr-agent
VENDOR_NAME = 'IoT-LAB'
MODEL_NAME = 'otbr_agent'

# capabilities kept by otbr-agent: Thread interface, routes, raw sockets
OTBR_CAPS = '-all,+net_admin,+net_raw'

# on-mesh prefix flags: preferred, SLAAC, default route, on-mesh, stable
PREFIX_FLAGS = 'paros'

PORT_MIN = 5000
PORT_MAX = 10000

PARSER = argparse.ArgumentParser(
    description='Thread border router of the OpenThread RCP of a node')
PARSER.add_argument('host', help='node with the RCP firmware (eg. m3-100)')
PARSER.add_argument('ifname', help='Thread interface name (eg. wpan1)')
PARSER.add_argument('ipv6_prefix', help='example: 2001:db8:1:2::/64')
PARSER.add_argument('--udp-ports', default='',
                    help='comma separated list of UDP ports')
PARSER.add_argument('--tcp-ports', default='',
                    help='comma separated list of TCP ports')
PARSER.add_argument('--verbose', action='store_true',
                    help='Increase verbosity')


def check_call(args: list[str]) -> None:
    """Call subprocess.check_call with logging."""
    LOGGER.debug('Calling: %s', ' '.join(args))
    subprocess.check_call(args)


def call(args: list[str]) -> int:
    """Call subprocess.call with logging."""
    LOGGER.debug('Calling: %s', ' '.join(args))
    return subprocess.call(args)


def check_ifname(ifname: str) -> None:
    """Check the Thread interface name is valid and not in use.

    >>> check_ifname('eth0')
    Traceback (most recent call last):
    ValueError: invalid interface name 'eth0', expected wpan<N>
    >>> check_ifname('wpan1/../lo')
    Traceback (most recent call last):
    ValueError: invalid interface name 'wpan1/../lo', expected wpan<N>
    """
    if not IFNAME_RE.fullmatch(ifname):
        raise ValueError(
            'invalid interface name {!r}, expected wpan<N>'.format(ifname))
    if os.path.exists(os.path.join('/sys/class/net', ifname)):
        raise ValueError('interface {} already in use'.format(ifname))


def check_host(host: str) -> None:
    """Check the node name, used in a socat address.

    >>> check_host('m3-100')
    >>> check_host('m3-100.site1.example.org')
    >>> check_host('m3-100:22')
    Traceback (most recent call last):
    ValueError: invalid node name 'm3-100:22'
    >>> check_host('m3-100,bind=1')
    Traceback (most recent call last):
    ValueError: invalid node name 'm3-100,bind=1'
    """
    if not HOST_RE.fullmatch(host):
        raise ValueError('invalid node name {!r}'.format(host))


def check_ports(ports_str: str) -> list[int]:
    """Ports of a comma separated string, between PORT_MIN and PORT_MAX.

    >>> check_ports('')
    []
    >>> check_ports('5683,7447')
    [5683, 7447]
    >>> check_ports('22')
    Traceback (most recent call last):
    ValueError: port 22 not in [5000, 10000]
    >>> check_ports('abc')
    Traceback (most recent call last):
    ValueError: invalid port 'abc'
    """
    ports = []
    for port_str in filter(None, ports_str.split(',')):
        if not port_str.isdigit():
            raise ValueError('invalid port {!r}'.format(port_str))
        port = int(port_str)
        if not PORT_MIN <= port <= PORT_MAX:
            raise ValueError('port {} not in [{}, {}]'.format(
                port, PORT_MIN, PORT_MAX))
        ports.append(port)
    return sorted(set(ports))


def run_dir_create(ifname: str) -> str:
    """Directory of the instance, owned by root: settings of otbr-agent.

    Its interface is free (checked): a directory left by a killed instance
    is removed.
    """
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    path = os.path.join(RUN_DIR, ifname)
    shutil.rmtree(path, ignore_errors=True)
    os.mkdir(path, mode=0o700)
    atexit.register(shutil.rmtree, path, True)
    return path


def socat_args(host: str, fd: int) -> list[str]:
    """socat between the pty of otbr-agent and the serial port of the node.

    >>> socat_args('m3-100', 5)[-2:]
    ['FD:5', 'TCP:m3-100:20000,connect-timeout=5']
    """
    return [SOCAT, '-d', '-d', 'FD:{}'.format(fd),
            'TCP:{}:{},connect-timeout={}'.format(
                host, SERIAL_PORT, SERIAL_CONNECT_TIMEOUT)]


def serial_connect(host: str) -> tuple[subprocess.Popen, str, int]:
    """Connect a new pty to the serial port of `host`, as the user.

    The pty is created by root: otbr-agent opens its slave by its path, a
    path the user can't change. socat runs as the user with the master: the
    firewall of the frontend refuses the connection if the node is not in a
    running experiment of the user.

    Returns socat, the path of the slave and its file descriptor, kept open
    by the wrapper: without it a read of the master fails until otbr-agent
    opens the slave.
    """
    master, slave = os.openpty()
    # raw before any byte of the node: no line discipline (^D is an end of
    # file, ^C a signal, CR translated)
    tty.setraw(slave)
    slave_path = os.ttyname(slave)
    args = iotlabsudo.execuser.execuserargs(socat_args(host, master))
    LOGGER.debug('Calling: %s', ' '.join(args))
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, pass_fds=(master,))
    os.close(master)
    atexit.register(proc_stop, proc)

    # os.read, not readline: the lines buffered by a file object are not
    # seen by select
    assert proc.stderr is not None
    stderr_fd = proc.stderr.fileno()
    output = ''
    deadline = time.monotonic() + SERIAL_CONNECT_TIMEOUT + 2
    while time.monotonic() < deadline:
        ready, _, _ = select.select([stderr_fd], [], [], 0.5)
        if not ready:
            continue
        chunk = os.read(stderr_fd, 4096).decode(errors='replace')
        if not chunk:
            break
        LOGGER.debug('socat: %s', chunk.rstrip())
        output += chunk
        if SOCAT_CONNECTED in output:
            return proc, slave_path, slave
    raise RuntimeError(
        'cannot connect to {}:{}: is the node in a running experiment of '
        'yours?'.format(host, SERIAL_PORT))


def otbr_agent_args(ifname: str, data_path: str, radio: str,
                    verbose: bool) -> list[str]:
    """otbr-agent with fixed arguments and only the network capabilities.

    No backbone interface: no border routing, no mDNS on the network of the
    frontend.

    >>> args = otbr_agent_args('wpan1', '/run/otbr_agent/wpan1', '/dev/pts/3',
    ...                        False)
    >>> args[:7]
    ['/usr/bin/setpriv', '--bounding-set', '-all,+net_admin,+net_raw', \
'--inh-caps', '-all', '--no-new-privs', '--']
    >>> args[8:13]
    ['-I', 'wpan1', '-s', '--data-path', '/run/otbr_agent/wpan1']
    >>> args[-1]
    'spinel+hdlc+uart:///dev/pts/3'
    """
    args = [SETPRIV, '--bounding-set', OTBR_CAPS, '--inh-caps', '-all',
            '--no-new-privs', '--', OTBR_AGENT]
    if verbose:
        args += ['-d', '7']
    args += ['-I', ifname, '-s', '--data-path', data_path,
             '--vendor-name', VENDOR_NAME, '--model-name', MODEL_NAME,
             'spinel+hdlc+uart://{}'.format(radio)]
    return args


def otbr_agent_start(ifname: str, data_path: str, radio: str,
                     verbose: bool) -> subprocess.Popen:
    """Start otbr-agent, its logs on the terminal of the user."""
    args = otbr_agent_args(ifname, data_path, radio, verbose)
    LOGGER.debug('Calling: %s', ' '.join(args))
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL)
    atexit.register(cli_files_remove, ifname)
    atexit.register(proc_stop, proc)
    return proc


def cli_wait(ifname: str, proc: subprocess.Popen) -> str:
    """Wait for the CLI socket and the Thread interface of otbr-agent."""
    socket_path = CLI_SOCKET.format(ifname=ifname)
    deadline = time.monotonic() + CLI_TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError('otbr-agent exited: {}'.format(proc.returncode))
        if (os.path.exists(socket_path)
                and os.path.exists(os.path.join('/sys/class/net', ifname))):
            return socket_path
        time.sleep(0.2)
    raise RuntimeError('otbr-agent not ready after {} s'.format(CLI_TIMEOUT))


def cli_give(socket_path: str, user: str) -> None:
    """Give the CLI socket of otbr-agent to the user only."""
    pw_entry = pwd.getpwnam(user)
    os.chown(socket_path, pw_entry.pw_uid, pw_entry.pw_gid)
    os.chmod(socket_path, 0o600)


def cli_files_remove(ifname: str) -> None:
    """Remove the CLI socket and lock left by a killed otbr-agent."""
    for path in (CLI_SOCKET, CLI_LOCK):
        try:
            os.remove(path.format(ifname=ifname))
        except FileNotFoundError:
            pass


def ot_ctl(ifname: str, *command: str) -> None:
    """Run an OpenThread CLI command on the instance."""
    check_call([OT_CTL, '-I', ifname] + list(command))


def prefix_setup(ifname: str, prefix: str) -> None:
    """Route the prefix to the Thread interface, publish it in the Thread
    network: the nodes get an address in it (SLAAC) and their default route
    to this border router.

    The route is added first: another instance can't take the prefix. It
    needs the interface up (OpenThread up, the Thread network not started).
    """
    ot_ctl(ifname, 'ifconfig', 'up')
    check_call(['ip', '-6', 'route', 'add', prefix, 'dev', ifname])
    atexit.register(route_del, prefix, ifname)
    check_call(['sysctl', '-w', 'net.ipv6.conf.{}.forwarding=1'.format(ifname)])
    check_call(['sysctl', '-w', 'net.ipv6.conf.{}.accept_ra=0'.format(ifname)])
    ot_ctl(ifname, 'prefix', 'add', prefix, PREFIX_FLAGS)


def route_del(prefix: str, ifname: str) -> None:
    """Remove the route of the prefix, already gone with the interface
    when otbr-agent exited."""
    subprocess.call(['ip', '-6', 'route', 'del', prefix, 'dev', ifname],
                    stderr=subprocess.DEVNULL)


def ip6tables_rule(protocol: str, port: int) -> list[str]:
    """
    >>> ip6tables_rule('udp', 5683)
    ['-p', 'udp', '--dport', '5683', '-j', 'ACCEPT']
    """
    return ['-p', protocol, '--dport', str(port), '-j', 'ACCEPT']


def ip6tables_add_ports(ifname: str, protocol: str, ports: list[int]) -> None:
    """Allow input traffic for the ports on the Thread interface."""
    for port in ports:
        rule = ip6tables_rule(protocol, port)
        atexit.register(call, ['ip6tables', '-D', 'INPUT', '-i', ifname] + rule)
        check_call(['ip6tables', '-A', 'INPUT', '-i', ifname] + rule)


def proc_stop(proc: subprocess.Popen) -> None:
    """Stop the given subprocess."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def usage_print(ifname: str, prefix: str) -> None:
    """How to use the instance."""
    print('otbr-agent on {}, prefix {} published.'.format(ifname, prefix))
    print('OpenThread CLI: ot-ctl -I {}, e.g. to form a network:'.format(
        ifname))
    for command in ('dataset init new', 'dataset channel 17',
                    'dataset panid 0x2b1f', 'dataset commit active',
                    'thread start'):
        print('    ot-ctl -I {} {}'.format(ifname, command))
    print('Ctrl-C to stop.', flush=True)


def _sigcleanup_handler(signum: int, _frame: Optional[FrameType]) -> None:
    """Exit on signal: the atexit functions clean up."""
    print('Got signal {}'.format(signum), file=sys.stderr)
    sys.exit(0)


def set_signals_cleanup_handler() -> None:
    """Clean up on the signals of a terminal or of a kill."""
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _sigcleanup_handler)


def run(opts: argparse.Namespace, user: str) -> None:
    """Start the border router and wait for the end of socat or otbr-agent
    (end of the experiment, reset of the node, Ctrl-C)."""
    data_path = run_dir_create(opts.ifname)
    socat, slave_path, slave = serial_connect(opts.host)
    otbr = otbr_agent_start(opts.ifname, data_path, slave_path, opts.verbose)
    cli_give(cli_wait(opts.ifname, otbr), user)
    prefix_setup(opts.ifname, opts.ipv6_prefix)
    ip6tables_add_ports(opts.ifname, 'udp', opts.udp_ports)
    ip6tables_add_ports(opts.ifname, 'tcp', opts.tcp_ports)
    usage_print(opts.ifname, opts.ipv6_prefix)

    while socat.poll() is None and otbr.poll() is None:
        time.sleep(0.5)
    os.close(slave)
    if socat.returncode is not None:
        print('Connection to {} closed'.format(opts.host), file=sys.stderr)
    else:
        print('otbr-agent exited: {}'.format(otbr.returncode), file=sys.stderr)


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse and check the arguments, exit on error."""
    opts = PARSER.parse_args(argv)
    try:
        check_host(opts.host)
        check_ifname(opts.ifname)
        iotlabsudo.ipv6.check_network_is_free(opts.ipv6_prefix)
        opts.udp_ports = check_ports(opts.udp_ports)
        opts.tcp_ports = check_ports(opts.tcp_ports)
    except ValueError as err:
        PARSER.error(str(err))
    return opts


def main(argv: list[str]) -> int:
    """Border router of the RCP of a node, otbr-agent run as root."""
    iotlabsudo.execuser.check_root()
    opts = parse_args(argv)
    os.chdir(SCRIPT_DIR)
    if opts.verbose:
        LOGGER.setLevel('DEBUG')
    user = iotlabsudo.execuser.original_user()
    if not user:
        print('Run the program with sudo', file=sys.stderr)
        return 1

    set_signals_cleanup_handler()
    try:
        run(opts, user)
    except KeyboardInterrupt:
        pass
    except (RuntimeError, subprocess.CalledProcessError, OSError) as err:
        print('Error: {}'.format(err), file=sys.stderr)
        return 1
    finally:
        print('Cleanup')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
