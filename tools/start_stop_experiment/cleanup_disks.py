#!/usr/bin/env python3
"""Remove the disks of the experiments left by the previous nfs container
(start_stop.py, Disk of an experiment)

Usage: cleanup_disks.py

Run once at the start of the nfs container (supervisor, not guaranteed
before sshd: the disk lock and the is_mounted check under it keep the disks
of the experiments started meanwhile): the mounts of the previous container
are gone, the files
<experiments rootfs>/<exp>.img not mounted and their mount points are
deleted. Returns 0 on success.
"""

from __future__ import annotations

import sys

import start_stop


def main(argv: list[str]) -> int:
    """Remove the disks not mounted"""
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 1
    start_stop.setup_logging()
    try:
        return start_stop.cleanup_disks()
    except Exception:  # pylint: disable=broad-except
        start_stop.LOGGER.exception("Cleanup of the disks: FAILED")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
