#! /usr/bin/env python3
# -*- coding:utf-8 -*-

"""ethos_uhcpd wrapper checks that allow running ethos and uhcpd as a
regular user.

* Verify given arguments
* Create tun and configure interfaces
* Start uhcpd and ethos
* Auto-remove interface on exit
"""

import os
import sys
import atexit
import signal
import logging
import argparse
import traceback
import contextlib
import subprocess
import shlex

import iotlabsudo.execuser
import iotlabsudo.ipv6

logging.basicConfig()
LOGGER = logging.getLogger()


PARSER = argparse.ArgumentParser()

PARSER.add_argument('host', help='node address')
PARSER.add_argument('tap', help='tap interface name (eg. tap0)')
PARSER.add_argument('ipv6_prefix', help='example: aaaa::/64')
PARSER.add_argument('--udp-ports', default="",
                    help='comma separated list of UDP ports')
PARSER.add_argument('--tcp-ports', default="",
                    help='comma separated list of TCP ports')
PARSER.add_argument('--verbose', action='store_true',
                    help='Increase verbosity')

TAP_LL_ADDR = 'fe80::1'
BR_LL_ADDR = 'fe80::2'
DEVNULL = open(os.devnull)

SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
BIN = os.path.join(SCRIPT_DIR, 'bin')
ETHOS = os.path.abspath(os.path.join(BIN, 'ethos'))
UHCPD = os.path.abspath(os.path.join(BIN, 'uhcpd'))


def check_call(args, *procargs, **prockwargs):
    """Call subprocess.check_call with logging."""
    LOGGER.debug('Calling: %s', ' '.join(args))
    return subprocess.check_call(args, *procargs, **prockwargs)


def call(args, *procargs, **prockwargs):
    """Call subprocess.call with logging."""
    LOGGER.debug('Calling: %s', ' '.join(args))
    return subprocess.call(args, *procargs, **prockwargs)


def Popen(args, *procargs, **prockwargs):  # pylint:disable=invalid-name
    """Call subprocess.Popen with logging."""
    LOGGER.debug('Calling: %s', ' '.join(args))
    return subprocess.Popen(args, *procargs, **prockwargs)


def tap_create(tap, prefix, user):
    """Create a tap interface with given `tap` name, ipv6 `prefix` as `user`.

    Configure packet forwarding and disable router advertisement.
    Add default route for the border router.
    """

    check_call(['ip', 'tuntap', 'add', tap, 'mode', 'tap', 'user', user])
    # Only add cleanup after creating the tap interface, either another user
    # tap could be removed
    atexit.register(tap_remove, tap)
    check_call(['sysctl', '-w', 'net.ipv6.conf.%s.forwarding=1' % tap])
    check_call(['sysctl', '-w', 'net.ipv6.conf.%s.accept_ra=0' % tap])

    check_call(['ip', 'link', 'set', tap, 'up'])
    check_call(['ip', 'addr', 'add', '%s/64' % TAP_LL_ADDR, 'dev', tap])
    check_call(['ip', 'route', 'add', prefix, 'via', BR_LL_ADDR, 'dev', tap])


def tap_remove(tap):
    """Remove given tap interface"""
    call(['ip', 'tuntap', 'del', tap, 'mode', 'tap'])


IP6TABLES_FORMAT = '-p {prot} --dport {port} -j ACCEPT'

UHCPD_DEST_PORT = '12345'
UHCPD_IP6TABLES = IP6TABLES_FORMAT.format(
    prot='udp', port=UHCPD_DEST_PORT).split()


def ip6tables_add(tap, ip6tables, output=False):
    """Allow input traffic on `tap` following the given iptables."""
    atexit.register(ip6tables_remove, tap, ip6tables, output)
    check_call(['ip6tables', '-A', 'INPUT', '-i', tap] + ip6tables)
    if output:
        check_call(['ip6tables', '-A', 'OUTPUT'] + ip6tables)


def ip6tables_remove(tap, ip6tables, output):
    """Disable input traffic on `tap` following the given iptables."""
    call(['ip6tables', '-D', 'INPUT', '-i', tap] + ip6tables)
    if output:
        call(['ip6tables', '-D', 'OUTPUT'] + ip6tables)


def ip6tables_add_ports(tap, protocol, ports):
    """Allow input traffic for list of TCP/UDP ports on `tap`.

    Register atexit cleanup.
    """
    for port in ports:
        port_ip6tables = IP6TABLES_FORMAT.format(
            prot=protocol, port=port).split()
        ip6tables_add(tap, port_ip6tables, output=True)


PORT_MIN = 5000
PORT_MAX = 10000

NETCAT_CMD = '/bin/nc -{protocol}vz localhost {port}'


def _check_ports(ports_str, protocol):
    """Check the comma separated ports string contains value within range.

    Already opened ports are excluded.
    Ports must be greater than 5000 and lower than 10000."""
    ports = set(ports_str.split(','))
    ports_opened = []
    if protocol == 'tcp':
        p = 't'
    else:  # default to udp
        p = 'u'
    for port in ports:
        if not port:
            continue
        try:
            ret = subprocess.check_call(
                shlex.split(NETCAT_CMD.format(protocol=p, port=port)),
                stdout=open('/dev/null', 'w'),
                stderr=open('/dev/null', 'w'))
        except subprocess.CalledProcessError:
            # Port is not opened, netcat command return value is 1
            ret = 1

        if ret == 0:
            print("Warning: port {}:{} already in use, cannot open.".format(
                protocol, port))
            ports_opened.append(port)

    valid_ports = [p for p in ports if (p != '' and
                                        int(p) >= PORT_MIN and
                                        int(p) <= PORT_MAX and
                                        p not in ports_opened)]

    return valid_ports


def uhcpd_start(tap, prefix):
    """Start uhcpd as regular user.

    Register atexit cleanup.
    """
    cmd = [UHCPD, tap, prefix, '--bind-to-device']
    args = iotlabsudo.execuser.execuserargs(cmd, cap_net_raw=True)

    uhcpd_proc = Popen(args, stdin=DEVNULL)
    atexit.register(_proc_stop, uhcpd_proc)
    return uhcpd_proc


def ethos_run(tap, host):
    """Blocking run ethos as regular user.

    Register atexit cleanup.
    """
    cmd = [ETHOS, tap, 'tcp:{}'.format(host)]
    args = iotlabsudo.execuser.execuserargs(cmd, path='/sbin')

    ethos_proc = Popen(args, stdin=sys.stdin)
    atexit.register(_proc_stop, ethos_proc)
    ethos_proc.wait()


def _proc_stop(proc):
    """Stop given subprocess `proc`."""
    try:
        proc.terminate()
        proc.kill()
    except (AttributeError, OSError) as err:
        print(err, file=sys.stderr)


def set_signals_cleanup_handler():
    """Set signal handler to call atexit functions after signal.

    Same ways as `tunslip6.c` handles this.
    """
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _sigcleanup_handler)


@contextlib.contextmanager
def catch_sigchild():
    """Set signal handler for SIGCHLD."""
    signal.signal(signal.SIGCHLD, _sigcleanup_handler)
    yield
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)


def _sigcleanup_handler(signum, _frame):
    """Signal cleanup handler.

    Removes SIGCHLD handler and trigger 'atexit' cleanups.
    """
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    print('Got signal {}'.format(signum), file=sys.stderr)
    sys.exit(0)  # Will call atexit


def main():
    """Initialize tap interface, and run uhcpd and ethos as regular user."""
    opts = PARSER.parse_args()
    iotlabsudo.execuser.check_root()
    os.chdir(SCRIPT_DIR)
    if opts.verbose:
        LOGGER.setLevel('DEBUG')

    try:
        iotlabsudo.ipv6.check_network_is_free(opts.ipv6_prefix)
    except ValueError as err:
        print('Invalid prefix {}\n{}'.format(opts.ipv6_prefix, err),
              file=sys.stderr)
        sys.exit(1)

    user = iotlabsudo.execuser.original_user()

    set_signals_cleanup_handler()

    try:
        tap_create(opts.tap, opts.ipv6_prefix, user)
        ip6tables_add(opts.tap, UHCPD_IP6TABLES)
        ip6tables_add_ports(opts.tap, 'udp',
                            _check_ports(opts.udp_ports, 'udp'))
        ip6tables_add_ports(opts.tap, 'tcp',
                            _check_ports(opts.tcp_ports, 'tcp'))

        # Only set SIGCHLD now as it would have been called many times already
        with catch_sigchild():
            uhcpd_start(opts.tap, opts.ipv6_prefix)
            ethos_run(opts.tap, opts.host)
    except KeyboardInterrupt:
        pass
    except Exception as err:  # pylint:disable=broad-except
        print('', file=sys.stderr)
        print('Got unexpected exception:\n', file=sys.stderr)
        traceback.print_exc()
        print('', file=sys.stderr)
        print(err, file=sys.stderr)
        print('', file=sys.stderr)
    finally:
        print('Cleanup')
        # Cleanup with atexit
        sys.exit(0)


if __name__ == '__main__':
    main()
