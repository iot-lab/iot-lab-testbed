#!/usr/bin/env python3
"""
Check that a Yocto kernel and an open root archive come from the same build,
before site/host/upload_yocto (open.yml) puts them in one distro directory.

    check_kernel.py <root archive> <kernel link name>

<kernel link name> is the target of the kernel link of the download
directory (readlink of uImage or zImage), e.g.
uImage--5.4.114+gitAUTOINC+de968c0c35-r0-var-som-am35-20221007140106.bin.
The image and kernel "latest" links are resolved separately by
download_yocto: a new image next to an old kernel boots without the modules
of its kernel. Exit status 0 when the release of the kernel is the modules
directory of the archive (lib/modules/<release>, a local version such as
-v7 allowed), 1 otherwise with the two values on stderr, 2 on a usage
error.

An archive without modules directory (the A8 images: kernel without
modules) can't mismatch its kernel: accepted, with a warning on stderr
when the build times of the kernel and the archive names differ (a kernel
reused from the sstate cache by a later image build keeps its own time).
"""

from __future__ import annotations

import os
import re
import sys
import tarfile
from typing import Iterable

# Release of the kernel in the name of its image: the first x.y or x.y.z
# after a dash, followed by "+" (git version), "-" or the end, so that the
# package revision of walnascar (zImage-1-6.6.63+git0...) is skipped
KERNEL_RELEASE = re.compile(r"-(\d+\.\d+(?:\.\d+)?)(?=[+-]|$)")

# Modules directory of a root archive, with or without the leading "./",
# in /lib or /usr/lib
MODULES_DIR = re.compile(r"^(?:\./)?(?:usr/)?lib/modules/([^/]+)/?")

# Build time of a Yocto file name (DATETIME): <image>-<time>.rootfs.tar.gz
# (dunfell), <image>.rootfs-<time>.tar.gz (walnascar), <kernel>-<time>.bin
BUILD_TIME = re.compile(r"(?<!\d)(\d{14})(?!\d)")


def kernel_release(name: str) -> str:
    """Release of a kernel from the name of its image file.

    >>> kernel_release("uImage--5.4.114+gitAUTOINC+de968c0c35-r0-var-som-am35-1.bin")
    '5.4.114'
    >>> kernel_release("/x/zImage-1-6.6.63+git0+52ff0d7571-r0-raspberrypi3-1.bin")
    '6.6.63'
    """
    match = KERNEL_RELEASE.search(os.path.basename(name))
    if match is None:
        raise ValueError(f"no kernel release in {name!r}")
    return match.group(1)


def modules_release(names: Iterable[str]) -> str | None:
    """Name of the modules directory among the members of an archive.

    >>> modules_release(["./etc/", "./lib/modules/5.4.72/kernel/"])
    '5.4.72'
    >>> modules_release(["./etc/"]) is None
    True
    """
    releases = sorted({m.group(1) for m in map(MODULES_DIR.match, names) if m is not None})
    return releases[0] if releases else None


def build_time(name: str) -> str | None:
    """Last build time in a file name.

    >>> build_time("iotlab-image-open-a8-var-som-am35-20221007140106.rootfs.tar.gz")
    '20221007140106'
    >>> build_time("iotlab-image-open-rpi3-raspberrypi3.rootfs-20261203101738.tar.gz")
    '20261203101738'
    >>> build_time("rootfs.tar.gz") is None
    True
    """
    times = BUILD_TIME.findall(os.path.basename(name))
    return times[-1] if times else None


def release_matches(kernel: str, modules: str) -> bool:
    """The modules directory is the kernel release, with a local version.

    >>> release_matches("6.6.63", "6.6.63-v7")
    True
    >>> release_matches("5.4.1", "5.4.114")
    False
    """
    return modules == kernel or (modules.startswith(kernel)
                                 and modules[len(kernel)] not in "0123456789.")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_kernel.py <root archive> <kernel link name>", file=sys.stderr)
        return 2
    archive, kernel_name = argv
    try:
        kernel = kernel_release(kernel_name)
    except ValueError as error:
        print(f"kernel: {error}", file=sys.stderr)
        return 1
    with tarfile.open(archive, "r:*") as tar:
        modules = modules_release(tar.getnames())
    if modules is None:
        kernel_time = build_time(kernel_name)
        if kernel_time is None or kernel_time != build_time(archive):
            print(f"warning: no modules directory in {archive}, kernel {kernel}"
                  f" ({kernel_name}) of another build time than the archive"
                  f" ({build_time(archive)}): accepted, no modules to mismatch",
                  file=sys.stderr)
        return 0
    if not release_matches(kernel, modules):
        print(f"kernel {kernel} ({kernel_name}) does not match the modules {modules}"
              f" of {archive}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
