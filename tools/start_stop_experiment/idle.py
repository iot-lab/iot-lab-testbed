#!/usr/bin/env python3
"""Setup the idle root filesystem of the idle nodes (start_stop.py), the
nodes that boot their image outside the experiments (Jetson)

Usage: idle.py <ip_addr_1> [ip_addr_2] ...
       idle.py --all

Run by iot-lab-testbed after a deployment, and at the start of the nfs
container (--all: every node with the idle marker). Nodes already set up
(in an experiment, or idle) are left unchanged. An idle root filesystem
left by the previous nfs container is mounted and exported again as it was
(same layers, same NFS filesystem id): the running node keeps using it.
Returns 0 on success.
"""

from __future__ import annotations

import ipaddress
import sys

import start_stop

USAGE = "Usage: {} <ip_addr_1> [ip_addr_2] ... | --all"


def parse_args(argv: list[str]) -> list[str]:
    """
    >>> parse_args(['idle.py', '10.0.12.1', '10.0.12.2'])
    ['10.0.12.1', '10.0.12.2']
    >>> parse_args(['idle.py'])
    Traceback (most recent call last):
    ValueError: missing arguments
    >>> parse_args(['idle.py', '../etc'])
    Traceback (most recent call last):
    ValueError: invalid IPv4 address: '../etc'
    """
    args = argv[1:]
    if not args:
        raise ValueError("missing arguments")
    if args == ["--all"]:
        return start_stop.idle_nodes()
    for ip_addr in args:
        try:
            ipaddress.IPv4Address(ip_addr)
        except ValueError:
            raise ValueError(f"invalid IPv4 address: {ip_addr!r}") from None
    return args


def main(argv: list[str]) -> int:
    """Setup the idle nodes"""
    try:
        ip_addrs = parse_args(argv)
    except ValueError as err:
        print(err, file=sys.stderr)
        print(USAGE.format(argv[0]), file=sys.stderr)
        return 1
    start_stop.setup_logging()
    if not ip_addrs:
        return 0
    try:
        return start_stop.idle(ip_addrs)
    except Exception:  # pylint: disable=broad-except
        start_stop.LOGGER.exception("Idle nodes: FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
