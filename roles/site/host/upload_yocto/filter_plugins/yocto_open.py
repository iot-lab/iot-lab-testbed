"""Filters of the build directories of the Yocto open images
(site/host/upload_yocto, tasks/open.yml): <distro>/<target>.<build>/, one per
build, and <distro>/<target> a link to the current one. Tests:
tools/yocto_open/test_builds.py."""

from __future__ import annotations

import os
import re
from typing import Iterable

# <image>-<time>.rootfs.tar.gz (dunfell), <image>.rootfs-<time>.tar.gz
# (walnascar): both give <image>-<time>
ARCHIVE_SUFFIX = re.compile(r"\.rootfs(-[0-9]+)?\.tar\.gz$")

# Separators of the paths of a mount table line: fields, mount options,
# overlay layers
MOUNT_SEPARATORS = re.compile(r"[\s,=:]+")


def build_name(target: str, archive: str) -> str:
    """Name of the build directory of an archive: <target>.<image>-<time>

    >>> build_name("a8", "iotlab-image-open-a8-var-som-am35.rootfs-20261203101738.tar.gz")
    'a8.iotlab-image-open-a8-var-som-am35-20261203101738'
    """
    return target + "." + ARCHIVE_SUFFIX.sub(r"\1", os.path.basename(archive))


def used_builds(link_targets: Iterable[str], distro: str) -> set[str]:
    """Build directories of a distro the given link targets point into (the
    /iotlab/data/tftpd/<ip> links of the nodes, relative or absolute)

    >>> sorted(used_builds(["yocto/dunfell/a8.x", "yocto/walnascar/a8.y/uImage"], "walnascar"))
    ['a8.y']
    """
    used = set()
    for target in link_targets:
        parts = [part for part in target.split("/") if part not in ("", ".")]
        for index, part in enumerate(parts[:-1]):
            if part == distro:
                used.add(parts[index + 1])
    return used


def mounted_builds(mounts: Iterable[str], distro: str) -> set[str]:
    """Build directories of a distro seen in a mount table (lines of
    /proc/self/mountinfo of the nfs container): the root of a bind mount,
    the layers of an overlay (lowerdir=a:b,upperdir=...)

    >>> sorted(mounted_builds(["1 0 0:1 / /m rw - overlay overlay rw,lowerdir=/i/yocto/dunfell/a8.x/r:/o"], "dunfell"))
    ['a8.x']
    """
    return used_builds((token for line in mounts for token in MOUNT_SEPARATORS.split(line)), distro)


def removable_builds(builds: Iterable[str], current: str, link_targets: Iterable[str],
                     distro: str, mounts: Iterable[str] = ()) -> list[str]:
    """Build directories of a pair that can be removed: neither the current
    one (basename of the target of the <target> link), nor one a node link
    points into, nor one in the mount table of the nfs container (running
    experiment). No current build (no link in place): nothing is removed.

    >>> removable_builds(["a8.1", "a8.2", "a8.3"], "a8.3", ["yocto/walnascar/a8.1"], "walnascar")
    ['a8.2']
    """
    current_build = os.path.basename(current.rstrip("/"))
    if not current_build:
        return []
    used = used_builds(link_targets, distro) | mounted_builds(mounts, distro)
    return sorted(build for build in builds if build != current_build and build not in used)


class FilterModule:
    """Ansible filters"""

    def filters(self) -> dict:
        return {
            "yocto_open_build": build_name,
            "yocto_open_removable": removable_builds,
        }
