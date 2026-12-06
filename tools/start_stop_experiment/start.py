#!/usr/bin/env python3
"""Start an experiment: setup the open Linux nodes (start_stop.py)

Usage: start.py <image> <user> <exp_id> <ip_addr_1> [ip_addr_2] ...

image: the image chosen for the experiment: default, yocto:<distro>, oci or
an image of the user (/iotlab/user-images/...). The nodes with a boot
configuration (boot.json) boot it, or their default when they can't (the
reason in the user image log). Any other absolute path (the Yocto archive
of the site manager before the image choice) is the default for them, and
the Yocto archive of the nodes without boot configuration and without a
deployed root filesystem version; any other value (an OCI reference) is
invalid: the default, with a line in the user image log. Returns 0 on
success.
"""

from __future__ import annotations

import ipaddress
import sys

import start_stop

USAGE = "Usage: {} <image> <user> <exp_id> <ip_addr_1> [ip_addr_2] ..."


def parse_args(argv: list[str]) -> tuple[str, str, str, list[str]]:
    """
    >>> parse_args(['start.py', 'path', 'user', '42', '192.168.1.2', '172.16.8.69'])
    ('path', 'user', '42', ['192.168.1.2', '172.16.8.69'])
    >>> parse_args(['start.py', 'path', 'user', '42'])
    Traceback (most recent call last):
    ValueError: missing arguments
    >>> parse_args(['start.py', 'path', 'user', '42', 'not_an_ip'])
    Traceback (most recent call last):
    ValueError: invalid IPv4 address: 'not_an_ip'
    """
    args = argv[1:]
    if len(args) < 4:
        raise ValueError("missing arguments")
    path, user, exp_id = args[:3]
    ip_addrs = args[3:]
    for ip_addr in ip_addrs:
        try:
            ipaddress.IPv4Address(ip_addr)
        except ValueError:
            raise ValueError(f"invalid IPv4 address: {ip_addr!r}") from None
    start_stop.check_user(user)
    start_stop.check_exp_id(exp_id)
    return path, user, exp_id, ip_addrs


def main(argv: list[str]) -> int:
    """Start an experiment"""
    try:
        image_path, user, exp_id, ip_addrs = parse_args(argv)
    except ValueError as err:
        print(err, file=sys.stderr)
        print(USAGE.format(argv[0]), file=sys.stderr)
        return 1
    start_stop.setup_logging()
    try:
        return start_stop.start(image_path, user, exp_id, ip_addrs)
    except Exception:  # pylint: disable=broad-except
        start_stop.LOGGER.exception("Start experiment: %s-%s FAILED", user, exp_id)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
