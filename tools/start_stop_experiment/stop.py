#!/usr/bin/env python3
"""Stop an experiment: teardown the open Linux nodes (start_stop.py)

Usage: stop.py <image> <user> <exp_id> <ip_addr_1> [ip_addr_2] ...

Same arguments as start.py: an image of the user is removed, the other
values are not used. Returns 0 on success. The journal of the nodes that
booted a root filesystem image in the experiment is copied to the log
directory of the experiment of the user. The nodes with a boot
configuration boot their default again.
"""

from __future__ import annotations

import sys

import start_stop
from start import USAGE, parse_args


def main(argv: list[str]) -> int:
    """Stop an experiment"""
    try:
        image_path, user, exp_id, ip_addrs = parse_args(argv)
    except ValueError as err:
        print(err, file=sys.stderr)
        print(USAGE.format(argv[0]), file=sys.stderr)
        return 1
    start_stop.setup_logging()
    try:
        return start_stop.stop(exp_id, ip_addrs, user=user, image_path=image_path)
    except Exception:  # pylint: disable=broad-except
        start_stop.LOGGER.exception("Stop experiment: %s FAILED", exp_id)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
