"""Tests of otbr_agent.py, without root: the commands are recorded.

    python3 -m pytest --doctest-modules tools/otbr_tools
"""

from __future__ import annotations

import argparse
import os
import subprocess
from typing import Any

import pytest

import otbr_agent


class FakeProc:
    """Popen of socat: its stderr is a pipe the test writes to."""

    def __init__(self, lines: list[str], running: bool = False) -> None:
        read_fd, write_fd = os.pipe()
        # all the lines in one write, as socat does at its start
        os.write(write_fd, ''.join(lines).encode())
        # a running socat keeps its stderr open: no end of file
        self.writer: int | None = write_fd if running else None
        if not running:
            os.close(write_fd)
        self.stderr = os.fdopen(read_fd, 'rb')
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        return 0


@pytest.fixture(name='calls')
def fixture_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Commands of check_call and call, and no atexit registration."""
    commands: list[list[str]] = []

    def record(args: list[str]) -> int:
        commands.append(args)
        return 0

    monkeypatch.setattr(otbr_agent, 'check_call', record)
    monkeypatch.setattr(otbr_agent, 'call', record)
    monkeypatch.setattr(otbr_agent.atexit, 'register',
                        lambda *args, **kwargs: None)
    return commands


def test_parse_args() -> None:
    opts = otbr_agent.PARSER.parse_args(
        ['m3-100', 'wpan1', '2001:db8:0:1::/64', '--udp-ports', '5683'])
    assert opts.host == 'm3-100'
    assert opts.ifname == 'wpan1'
    assert otbr_agent.check_ports(opts.udp_ports) == [5683]


@pytest.mark.parametrize('argv', [
    ['m3-100', 'eth0', '2001:db8:0:1::/64'],
    ['m3-100:22', 'wpan1', '2001:db8:0:1::/64'],
    ['m3-100', 'wpan1', 'fe80::/64'],
    ['m3-100', 'wpan1', '2001:db8::/48'],
    ['m3-100', 'wpan1', '2001:db8:0:1::/64', '--tcp-ports', '22'],
])
def test_parse_args_invalid(monkeypatch: pytest.MonkeyPatch,
                            argv: list[str]) -> None:
    monkeypatch.setattr(otbr_agent.iotlabsudo.ipv6, '_used_routes',
                        lambda: [])
    with pytest.raises(SystemExit):
        otbr_agent.parse_args(argv)


def test_check_ifname_in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(otbr_agent.os.path, 'exists',
                        lambda path: path == '/sys/class/net/wpan1')
    with pytest.raises(ValueError, match='already in use'):
        otbr_agent.check_ifname('wpan1')
    otbr_agent.check_ifname('wpan2')


def _popen(proc: FakeProc, calls: list[Any]) -> Any:
    def popen(args: list[str], **kwargs: Any) -> FakeProc:
        calls.append((args, kwargs))
        return proc
    return popen


def test_serial_connect(monkeypatch: pytest.MonkeyPatch,
                        calls: list[list[str]]) -> None:
    proc = FakeProc(['N opening connection to AF=2 192.168.1.2:20000\n',
                     'N successfully connected to m3-100:20000\n',
                     'N starting data transfer loop with FDs [5,5] and [6,6]\n'],
                    running=True)
    popens: list[Any] = []
    monkeypatch.setattr(otbr_agent.subprocess, 'Popen', _popen(proc, popens))
    monkeypatch.setattr(otbr_agent.iotlabsudo.execuser, 'execuserargs',
                        lambda args: ['execuser', '--'] + args)

    socat, slave_path, slave = otbr_agent.serial_connect('m3-100')
    try:
        assert socat is proc
        assert slave_path.startswith('/dev/pts/')
        args, kwargs = popens[0]
        master = kwargs['pass_fds'][0]
        # socat as the user, on the master of the pty
        assert args[:3] == ['execuser', '--', otbr_agent.SOCAT]
        assert 'FD:{}'.format(master) in args
        assert args[-1] == 'TCP:m3-100:20000,connect-timeout=5'
        # the wrapper only keeps the slave
        with pytest.raises(OSError):
            os.fstat(master)
    finally:
        os.close(slave)
        assert proc.writer is not None
        os.close(proc.writer)


def test_serial_connect_refused(monkeypatch: pytest.MonkeyPatch,
                                calls: list[list[str]]) -> None:
    proc = FakeProc(['E connect(5, AF=2 192.168.1.2:20000, 16): '
                     'Connection timed out\n'])
    monkeypatch.setattr(otbr_agent.subprocess, 'Popen', _popen(proc, []))
    monkeypatch.setattr(otbr_agent.iotlabsudo.execuser, 'execuserargs',
                        lambda args: args)
    with pytest.raises(RuntimeError, match='running experiment'):
        otbr_agent.serial_connect('m3-100')


def test_run(monkeypatch: pytest.MonkeyPatch, calls: list[list[str]],
             tmp_path: Any) -> None:
    socat = FakeProc([])
    otbr = FakeProc([])
    slave = os.open(os.devnull, os.O_RDONLY)
    given: list[tuple[str, str]] = []

    monkeypatch.setattr(otbr_agent, 'RUN_DIR', str(tmp_path))
    monkeypatch.setattr(otbr_agent, 'serial_connect',
                        lambda host: (socat, '/dev/pts/7', slave))

    def otbr_start(ifname: str, data_path: str, radio: str,
                   verbose: bool) -> FakeProc:
        assert (ifname, radio) == ('wpan1', '/dev/pts/7')
        assert data_path == str(tmp_path / 'wpan1')
        assert os.path.isdir(data_path)
        return otbr
    monkeypatch.setattr(otbr_agent, 'otbr_agent_start', otbr_start)
    monkeypatch.setattr(otbr_agent, 'cli_wait',
                        lambda ifname, proc: '/run/openthread-wpan1.sock')
    monkeypatch.setattr(otbr_agent, 'cli_give',
                        lambda path, user: given.append((path, user)))
    # the node is reset: socat ends
    monkeypatch.setattr(otbr_agent, 'usage_print',
                        lambda ifname, prefix: setattr(socat, 'returncode', 0))

    opts = argparse.Namespace(host='m3-100', ifname='wpan1',
                              ipv6_prefix='2001:db8:0:1::/64', verbose=False,
                              udp_ports=[5683], tcp_ports=[7447])
    otbr_agent.run(opts, 'user1')

    assert given == [('/run/openthread-wpan1.sock', 'user1')]
    assert calls == [
        [otbr_agent.OT_CTL, '-I', 'wpan1', 'ifconfig', 'up'],
        ['ip', '-6', 'route', 'add', '2001:db8:0:1::/64', 'dev', 'wpan1'],
        ['sysctl', '-w', 'net.ipv6.conf.wpan1.forwarding=1'],
        ['sysctl', '-w', 'net.ipv6.conf.wpan1.accept_ra=0'],
        [otbr_agent.OT_CTL, '-I', 'wpan1', 'prefix', 'add',
         '2001:db8:0:1::/64', 'paros'],
        ['ip6tables', '-A', 'INPUT', '-i', 'wpan1', '-p', 'udp', '--dport',
         '5683', '-j', 'ACCEPT'],
        ['ip6tables', '-A', 'INPUT', '-i', 'wpan1', '-p', 'tcp', '--dport',
         '7447', '-j', 'ACCEPT'],
    ]
    # closed by run
    with pytest.raises(OSError):
        os.fstat(slave)


def test_cli_wait_exited() -> None:
    otbr = FakeProc([])
    otbr.returncode = 1
    with pytest.raises(RuntimeError, match='otbr-agent exited'):
        otbr_agent.cli_wait('wpan1', otbr)  # type: ignore[arg-type]


def test_proc_stop_kill() -> None:
    proc = subprocess.Popen(['sleep', '30'])
    otbr_agent.proc_stop(proc)
    assert proc.returncode is not None
