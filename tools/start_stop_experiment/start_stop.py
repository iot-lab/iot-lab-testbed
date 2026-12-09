"""
Setup and teardown of the open Linux nodes of an experiment, run in the
nfs container of the site host (doc/OPEN_LINUX_ROOTFS.md).

Each node gets a writable root filesystem, exported over NFS to the node
only, with the ssh keys of the user and of the administrators:

- nodes booting a root filesystem image (<images>/<ip>/rootfs links to the
  deployed version, written by iot-lab-testbed) or a Yocto build (nodes
  with a boot configuration): one root filesystem per node, an overlay on
  top of the deployed version or of the unpacked root of the build,
  <yocto>/<distro>/<target>.<build>/rootfs/ (or a full copy of it,
  rootfs_mode of start_stop.ini), in
  <experiments rootfs>/<exp>/<exp_id>/<ip>/ (<exp> the OAR id, exp_id
  <exp>_<n> the start group). <experiments rootfs>/<exp>/ is the disk of the
  experiment, shared by its start groups: an ext4 filesystem in the sparse
  file <experiments rootfs>/<exp>.img, loop mounted, of
  rootfs_experiment_size (start_stop.ini): the writes of all the nodes of
  the experiment are capped by it ("No space left on device" on the nodes
  once full). No disk, no node set up: never an unbounded directory.
- the nodes without boot configuration booting a Yocto image: extracted
  once per experiment from the archive argument of start.py, shared by
  these nodes, in <experiments>/<exp_id>/

Nodes with a boot configuration (<images>/<ip>/boot.json, A8 and RPi 3 open
nodes): the image chosen for the experiment (default, yocto:<distro>, oci
or a user image) sets both the kernel, <tftpd>/<ip> a link to the kernel
directory of the build or version, and the root filesystem, from the same
build or version; at the stop the link goes back to the default of the
node ("Boot of the nodes").

The user shared directory is mounted on /root/shared of every node.

Markers written by iot-lab-testbed in <images>/<ip>/ (setup_nodes):

- idle: the node boots its image outside the experiments too (Jetson, not
  behind a gateway that powers it off): at the end of an experiment, its
  root filesystem is replaced by an idle one, an overlay on the deployed
  version with the administrators keys only (idle.py sets it up after a
  deployment). A restart of the nfs container loses the mounts and
  exports: idle.py mounts and exports the idle root filesystem of each
  node again, the same layers with the same NFS filesystem id, so that the
  file handles of the running node stay valid.
- idle nodes also get <tftpd-state>/<ip>.cfg while idle: the boot of the
  UEFI nodes (Jetson Orin) restricts the experiments (no firmware runtime
  services, no kexec: the boot order can't be changed by the users), not
  the idle root filesystem (the administrators)
- docker-disk: the node gets an empty Docker disk per experiment, the
  sparse file <nbd>/<ip>.img served by the nbd-server of the nfs container

At the end of an experiment, the journal of the nodes that booted a root
filesystem image (/var/log/journal, persistent on the open Linux images) is
copied to the log directory of the experiment of the user,
<users>/<user>/.iot-lab/<exp>/journal/<node>/ (journalctl -D), <node> the
name of the node in the experiment (conf/name: a8-12 for node-a8-12).

The nodes booting a root filesystem image keep the same ssh host keys in
all their root filesystems (idle and experiments): generated once per node
in <images>/<ip>/ssh-host-keys/ (not exported), copied in each of them.

The root filesystems come from images that may be built by users, and the
ssh directory of a user is writable by the user: the keys are read and
written without following symbolic links, so that they can't make this
script (root on the site host) read or write a file out of these trees.
"""

from __future__ import annotations

import configparser
import contextlib
import errno
import fcntl
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import time
import uuid
from typing import Callable, Iterator, NamedTuple, Optional

USERS_DIR = "/iotlab/users"
# Experiment data directory of the users: ~/.iot-lab, the name of the docs,
# a link to the real directory ~/.senslab (home_users_sync of configure_cron)
USER_DATA_DIR = ".iot-lab"
USER_DATA_REAL_DIR = ".senslab"
IMAGES_DIR = "/iotlab/images"
# Yocto images extracted per experiment, shared by the nodes without boot
# configuration
EXP_DIR = os.path.join(IMAGES_DIR, "experiments")
# Root filesystems of the nodes booting a root filesystem image
EXP_ROOTFS_DIR = os.path.join(IMAGES_DIR, "experiments-rootfs")
# Disk of an experiment (OAR id, shared by its start groups):
# <EXP_ROOTFS_DIR>/<exp><EXP_DISK_SUFFIX>, loop mounted on <EXP_ROOTFS_DIR>/<exp>/
EXP_DISK_SUFFIX = ".img"
# Lock of the creation and removal of the disks, in EXP_ROOTFS_DIR
EXP_DISK_LOCK = ".disks.lock"
# Smallest disk of an experiment, in bytes
EXP_DISK_MIN_SIZE = 1024 ** 3
# Loop device nodes: the /dev of a privileged container is a copy of the one
# of the host at its creation, without the loop devices the kernel creates
# later; /dev/loop0 to /dev/loop<N-1> are created when missing
DEV_DIR = "/dev"
LOOP_MAJOR = 7
EXP_DISK_MKFS = ["mkfs.ext4", "-q", "-F", "-E", "lazy_itable_init=1,lazy_journal_init=1",
                 "-m", "0"]
# Deployed root filesystem images, as seen in the nfs container
ROOTFS_DIR = "/iotlab/oci/open"
# Open Linux images of the users, <user>/<exp>/<flavour>/<version>, unpacked
# by iotlab-user-image on the site host for an experiment (not exported),
# removed at its end
USER_IMAGES_DIR = "/iotlab/user-images"
BASE_VERSION_FILE = ".base-version"
# Docker disks of the nodes, export "docker" of nbd-server
NBD_DIR = "/iotlab/nbd"
# Root filesystems of the idle nodes, in <EXP_ROOTFS_DIR>/<IDLE_ID>/<ip>
IDLE_ID = "idle"
IDLE_MARKER = "idle"
# NFS filesystem id and lower layer (deployed version) of an idle root
# filesystem, in <EXP_ROOTFS_DIR>/<IDLE_ID>/<ip>: to set it up again
# unchanged after a restart of the nfs container
# Boot state of the nodes on the TFTP server (iotlab-state/ of the TFTP
# root): <ip>.cfg lifts the restrictions of the experiments in the boot of
# the UEFI nodes (grub.cfg of the Jetson Orin image), written for the idle
# root filesystems, removed at the start of an experiment
TFTP_STATE_DIR = "/iotlab/tftpd-state"
UNRESTRICTED_BOOT = 'set iotlab_restrict=""\n'
IDLE_FSID_FILE = "fsid"
IDLE_LOWER_FILE = "lower"
DOCKER_DISK_MARKER = "docker-disk"

# Yocto open images of the site, <distro>/<target>.<image>-<time>/ (one
# directory per build: the boot files, the unpacked root filesystem rootfs/,
# .complete written last), <distro>/<target> a link to the current build
# (site/host/upload_yocto)
YOCTO_DIR = os.path.join(IMAGES_DIR, "yocto")
YOCTO_ROOTFS = "rootfs"
# Marker of a root filesystem of an experiment on a Yocto build, in
# <experiments rootfs>/<exp_id>/<ip>/: no journal copied at the stop (the
# Yocto images keep it in memory)
YOCTO_ROOT_MARKER = "yocto"
# TFTP root: <ip> links to the kernel directory of the node, relative to it
# (yocto/<distro>/<build>, oci/open/<flavour>/<version>/<target>)
TFTP_DIR = "/iotlab/tftpd"
TFTP_OCI_DIR = "oci/open"
# Boot configuration of a node in <images>/<ip>/ (iot-lab-testbed
# setup_nodes): the nodes with one switch their boot per experiment
BOOT_FILE = "boot.json"
DISTRO_RE = re.compile(r"^[a-z][a-z0-9]*$")
BOOT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
# Site configuration (iot-lab-testbed release_experiment)
CONFIG_PATH = os.path.join(SCRIPT_DIR, "start_stop.ini")
# Admin and servers ssh keys (iot-lab-testbed release_experiment)
SITE_AUTHORIZED_KEYS = os.path.join(SCRIPT_DIR, "authorized_keys")
# Web shell (iot-lab-websocket): authorized_keys line of the service, absent
# on a site without the shell, and known_hosts of the experiment nodes,
# mounted read only in the websocket container
SHELL_AUTHORIZED_KEY = os.path.join(SCRIPT_DIR, "shell_authorized_key")
SHELL_DIR = os.path.join(IMAGES_DIR, "shell")
SHELL_KNOWN_HOSTS = "known_hosts"
SHELL_KNOWN_HOSTS_LOCK = ".known_hosts.lock"

ROOTFS_MODES = ("overlay", "copy")
# root ssh directory, relative to the root filesystem
ROOTFS_SSH_DIR = "root/.ssh"
# ssh host keys of a node, in its node directory, and in a root filesystem
NODE_HOST_KEYS_DIR = "ssh-host-keys"
ROOTFS_HOST_KEYS_DIR = "etc/ssh"
HOST_KEY_TYPES = ("rsa", "ecdsa", "ed25519")
YOCTO_SSH_DIR = "home/root/.ssh"
USER_KEY_TYPES = ("rsa", "dsa", "ecdsa", "ed25519")
SIZE_RE = re.compile(r"^[0-9]+[KMGT]?$")

# Journal of a node, relative to its root filesystem, and the most copied
# to the log directory of the experiment of the user
ROOTFS_JOURNAL_DIR = "var/log/journal"
# Directory of the journals in the directory of the experiment of the user
JOURNAL_DIR = "journal"
# Log of the user images in the log directory of the experiment (also
# written by the site manager)
USER_IMAGE_LOG = "user-image.log"
JOURNAL_MAX_BYTES = 128 * 1024 * 1024
HOSTNAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

EXPORT_OPTIONS = "sync,no_subtree_check"
LOG_PATH = "/var/log/start-stop-experiment.log"

USER_RE = re.compile(r"^[a-z_][a-z0-9_.-]*$")
EXP_ID_RE = re.compile(r"^[0-9A-Za-z_-]+$")
VERSION_RE = re.compile(r"^[0-9a-f]{12}$")

LOGGER = logging.getLogger("start_stop")


class Config:
    """Site configuration of the scripts (start_stop.ini)"""

    def __init__(self, ldap_url: str, rootfs_mode: str,
                 docker_disk_size: str = "16G",
                 experiment_size: str = "10G", loop_devices: int = 128,
                 free_margin: str = "20G") -> None:
        if rootfs_mode not in ROOTFS_MODES:
            raise ValueError(f"invalid rootfs mode: {rootfs_mode!r}")
        if not SIZE_RE.match(docker_disk_size):
            raise ValueError(f"invalid docker disk size: {docker_disk_size!r}")
        if (not SIZE_RE.match(experiment_size)
                or size_bytes(experiment_size) < EXP_DISK_MIN_SIZE):
            raise ValueError(f"invalid experiment disk size: {experiment_size!r}, "
                             "1G at least")
        if not 0 < loop_devices <= 1024:
            raise ValueError(f"invalid loop device count: {loop_devices!r}")
        if not SIZE_RE.match(free_margin):
            raise ValueError(f"invalid free space margin: {free_margin!r}")
        self.ldap_url = ldap_url
        self.rootfs_mode = rootfs_mode
        self.docker_disk_size = docker_disk_size
        # disk of the root filesystems of an experiment (truncate size)
        self.experiment_size = experiment_size
        # loop device nodes /dev/loop0 to /dev/loop<loop_devices - 1>
        self.loop_devices = loop_devices
        # free space left on the site host beyond a new disk (size syntax)
        self.free_margin = free_margin

    @classmethod
    def load(cls, path: str = CONFIG_PATH) -> "Config":
        """Read the configuration file"""
        parser = configparser.ConfigParser()
        if not parser.read(path):
            raise FileNotFoundError(path)
        section = parser["start_stop"]
        return cls(
            ldap_url=section["ldap_url"],
            rootfs_mode=section.get("rootfs_mode", "overlay"),
            docker_disk_size=section.get("docker_disk_size", "16G"),
            experiment_size=section.get("rootfs_experiment_size", "10G"),
            loop_devices=section.getint("loop_devices", 128),
            free_margin=section.get("rootfs_experiment_free_margin", "20G"),
        )


def size_bytes(size: str) -> int:
    """Bytes of a truncate size (SIZE_RE)

    >>> size_bytes('10G')
    10737418240
    >>> size_bytes('512M') < EXP_DISK_MIN_SIZE
    True
    """
    units = {"K": 1, "M": 2, "G": 3, "T": 4}
    if size[-1] in units:
        return int(size[:-1]) * 1024 ** units[size[-1]]
    return int(size)


def setup_logging() -> None:
    """Log to the log file of the nfs container"""
    handler = logging.FileHandler(LOG_PATH)
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def run(argv: list[str]) -> int:
    """Run a command, log it with its return code"""
    proc = subprocess.run(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
        check=False,
    )
    level = logging.DEBUG if proc.returncode == 0 else logging.WARNING
    LOGGER.log(level, "%d: %s %s", proc.returncode, " ".join(argv), proc.stdout.strip())
    return proc.returncode


#
# Arguments validation
#


def check_user(user: str) -> str:
    """
    >>> check_user('alice')
    'alice'
    >>> check_user('../etc')
    Traceback (most recent call last):
    ValueError: invalid user name: '../etc'
    """
    if not USER_RE.match(user):
        raise ValueError(f"invalid user name: {user!r}")
    return user


def check_exp_id(exp_id: str) -> str:
    """
    >>> check_exp_id('42_1')
    '42_1'
    >>> check_exp_id('42/..')
    Traceback (most recent call last):
    ValueError: invalid experiment id: '42/..'
    """
    if not EXP_ID_RE.match(exp_id):
        raise ValueError(f"invalid experiment id: {exp_id!r}")
    return exp_id


#
# Paths
#


def node_dir(ip_addr: str) -> str:
    """
    >>> node_dir('10.0.12.3')
    '/iotlab/images/10.0.12.3'
    """
    return os.path.join(IMAGES_DIR, ip_addr)


def node_rootfs_version(ip_addr: str) -> Optional[str]:
    """Deployed root filesystem version of a node booting a root filesystem
    image, None for the nodes booting the Yocto image of the experiment.

    <images>/<ip>/rootfs links to <ROOTFS_DIR>/<flavour>/<tag>, the tag to
    the version directory: resolved now, a new deployment of the tag
    doesn't change the root filesystem of a running experiment.
    """
    link = os.path.join(node_dir(ip_addr), "rootfs")
    if not os.path.islink(link):
        return None
    version_dir = os.path.realpath(link)
    flavour_dir, version = os.path.split(version_dir)
    if os.path.dirname(flavour_dir) != ROOTFS_DIR or not VERSION_RE.match(version):
        raise ValueError(f"{link}: not a deployed root filesystem version: {version_dir}")
    if not os.path.isfile(os.path.join(version_dir, ".complete")):
        raise ValueError(f"{link}: incomplete root filesystem version: {version_dir}")
    return version_dir


def user_image_dir(image_path: str, user: str, exp_id: str,
                   complete: bool = True) -> Optional[str]:
    """Version directory of a user image, None if image_path is not one.

    The image must be one of the user for this experiment (exp_id
    <exp>_<n>): <USER_IMAGES_DIR>/<user>/<exp>/<flavour>/<version>,
    unpacked completely.

    >>> user_image_dir('/iotlab/images/open_a8_images/image.tar.gz', 'jdoe', '42_0') is None
    True
    >>> user_image_dir('/iotlab/user-images/other/42/jetson-orin/0123456789ab', 'jdoe', '42_0')
    Traceback (most recent call last):
    ValueError: not an image of jdoe for 42: /iotlab/user-images/other/42/jetson-orin/0123456789ab
    >>> user_image_dir('/iotlab/user-images/jdoe/41/jetson-orin/0123456789ab', 'jdoe', '42_0')
    Traceback (most recent call last):
    ValueError: not an image of jdoe for 42: /iotlab/user-images/jdoe/41/jetson-orin/0123456789ab
    """
    if not image_path.startswith(USER_IMAGES_DIR + "/"):
        return None
    version_dir = os.path.realpath(image_path)
    parts = os.path.relpath(version_dir, USER_IMAGES_DIR).split(os.sep)
    exp = exp_id.split("_")[0]
    if len(parts) != 4 or parts[0] != user or parts[1] != exp:
        raise ValueError(f"not an image of {user} for {exp}: {image_path}")
    if not VERSION_RE.match(parts[3]):
        raise ValueError(f"not a user image version: {image_path}")
    if complete and not os.path.isfile(os.path.join(version_dir, ".complete")):
        raise ValueError(f"incomplete user image: {image_path}")
    return version_dir


def remove_user_image(image_path: str, user: str, exp_id: str) -> int:
    """Remove the user image of the experiment once its nodes are cleaned
    up, and the directories of the experiment left empty"""
    try:
        version_dir = user_image_dir(image_path, user, exp_id, complete=False)
    except ValueError as err:
        LOGGER.error("user image not removed: %s", err)
        return 1
    if version_dir is None:
        return 0
    if user_image_used(version_dir):
        # another start group of the experiment boots it: removed by the
        # stop of the last one
        LOGGER.info("user image kept, still a lower layer: %s", version_dir)
        return 0
    result = remove_tree(version_dir)
    exp_dir = os.path.dirname(os.path.dirname(version_dir))
    for path in (os.path.dirname(version_dir), exp_dir):
        lock = os.path.join(path, ".lock")
        if os.path.lexists(lock):
            os.unlink(lock)
        try:
            os.rmdir(path)
        except OSError:
            break
    LOGGER.info("user image removed: %s", version_dir)
    return result


def user_image_used(version_dir: str) -> bool:
    """An overlay of a node still has the user image as lower layer"""
    lower = f"lowerdir={version_dir}"
    return any(entry.fstype == "overlay" and lower in entry.options.split(",")
               for entry in mount_entries())


def read_base_version(version_dir: str) -> Optional[str]:
    """Version of iot-lab-open-linux an image is built on, None if unknown"""
    try:
        with open(os.path.join(version_dir, BASE_VERSION_FILE), encoding="utf-8") as file:
            return file.read().strip() or None
    except FileNotFoundError:
        return None


def check_user_image(user_dir: str, version_dir: str) -> None:
    """The user image can replace the deployed version of a node: same
    flavour (platform and boot chain), same base version (the node boots
    the kernel of the deployed version, the modules are in the image)"""
    user_flavour = os.path.basename(os.path.dirname(user_dir))
    node_flavour = os.path.basename(os.path.dirname(version_dir))
    if user_flavour != node_flavour:
        raise ValueError(f"image for {user_flavour}, the node boots {node_flavour}")
    user_base = read_base_version(user_dir)
    node_base = read_base_version(version_dir)
    if node_base is None or user_base != node_base:
        raise ValueError(f"image built on base version {user_base}, "
                         f"the node boots the kernel of base version {node_base}")


def node_has_rootfs(exp_id: str, ip_addr: str) -> bool:
    """The node booted a root filesystem image (not a Yocto image) in this
    experiment: its root filesystem directory of the experiment exists
    (or the one of before the disks), without the marker of a Yocto build"""
    for exp_node_dir in (node_exp_dir(exp_id, ip_addr),
                         os.path.join(EXP_ROOTFS_DIR, exp_id, ip_addr)):
        if os.path.isdir(exp_node_dir):
            return not os.path.lexists(os.path.join(exp_node_dir, YOCTO_ROOT_MARKER))
    return False


def node_has(ip_addr: str, marker: str) -> bool:
    """A marker of iot-lab-testbed is set for the node"""
    return os.path.isfile(os.path.join(node_dir(ip_addr), marker))


def docker_disk_path(ip_addr: str) -> str:
    """
    >>> docker_disk_path('10.0.12.3')
    '/iotlab/nbd/10.0.12.3.img'
    """
    return os.path.join(NBD_DIR, f"{ip_addr}.img")


def disk_id(exp_id: str) -> str:
    """Disk of the experiment of a start group: the OAR id

    >>> disk_id('42_1')
    '42'
    >>> disk_id('42')
    '42'
    """
    return exp_id.split("_")[0]


def node_exp_dir(exp_id: str, ip_addr: str) -> str:
    """Root filesystem directory of a node: on the disk of its experiment,
    in the directory of its start group; idle ones out of any disk

    >>> node_exp_dir('42_1', '10.0.12.3')
    '/iotlab/images/experiments-rootfs/42/42_1/10.0.12.3'
    >>> node_exp_dir('idle', '10.0.12.3')
    '/iotlab/images/experiments-rootfs/idle/10.0.12.3'
    """
    if exp_id == IDLE_ID:
        return os.path.join(EXP_ROOTFS_DIR, IDLE_ID, ip_addr)
    return os.path.join(EXP_ROOTFS_DIR, disk_id(exp_id), exp_id, ip_addr)


def overlay_options(lower: str, upper: str, work: str) -> str:
    """Overlay exportable over NFS: nfs_export needs the inodes index and
    no metadata only copy up.

    >>> overlay_options('/l', '/u', '/w')
    'lowerdir=/l,upperdir=/u,workdir=/w,index=on,nfs_export=on,metacopy=off'
    """
    for path in (lower, upper, work):
        if re.search(r"[,:\\]", path):
            raise ValueError(f"invalid overlay path: {path!r}")
    return f"lowerdir={lower},upperdir={upper},workdir={work},index=on,nfs_export=on,metacopy=off"


def export_fsid(exp_id: str, ip_addr: str) -> str:
    """NFS filesystem id of an overlay export: an overlay has no device
    uuid, nfsd needs one. Unique per experiment and node.

    >>> export_fsid('42_1', '10.0.12.3') == export_fsid('42_1', '10.0.12.3')
    True
    >>> export_fsid('42_1', '10.0.12.3') != export_fsid('43', '10.0.12.3')
    True
    """
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"iotlab-open-linux/{exp_id}/{ip_addr}"))


#
# Files access without following symbolic links
#


def open_dir_nofollow(base: str, rel_path: str, create: bool = False,
                      mode: int = 0o755) -> int:
    """Open <base>/<rel_path> (a directory), without following symbolic
    links in rel_path. base itself is trusted. Missing directories are
    created owned by root with create.

    Returns a file descriptor, closed by the caller.
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in rel_path.split("/"):
            if name in ("", ".", ".."):
                raise ValueError(f"invalid path component in {rel_path!r}")
            try:
                next_fd = os.open(name, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(name, mode, dir_fd=fd)
                next_fd = os.open(name, flags, dir_fd=fd)
                os.fchown(next_fd, 0, 0)
                os.fchmod(next_fd, mode)
            os.close(fd)
            fd = next_fd
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_file_nofollow(dir_fd: int, name: str) -> bytes:
    """Read a regular file of a directory, not a symbolic link"""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                 dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as fileobj:
        if not stat.S_ISREG(os.fstat(fileobj.fileno()).st_mode):
            raise ValueError(f"{name}: not a regular file")
        return fileobj.read()


def write_file_nofollow(dir_fd: int, name: str, content: bytes, mode: int,
                        append: bool = False) -> None:
    """Write a regular file of a directory owned by root, not through a
    symbolic link"""
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    flags |= os.O_APPEND if append else os.O_TRUNC
    fd = os.open(name, flags, mode, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as fileobj:
        if not stat.S_ISREG(os.fstat(fileobj.fileno()).st_mode):
            raise ValueError(f"{name}: not a regular file")
        os.fchown(fileobj.fileno(), 0, 0)
        os.fchmod(fileobj.fileno(), mode)
        fileobj.write(content)


#
# ssh keys
#


def ldap_user_public_keys(ldap_url: str, user: str) -> list[str]:
    """Public keys of the user registered on the web portal (LDAP)"""
    import ldap  # python3-ldap, only in the nfs container

    con = ldap.initialize(ldap_url)
    con.simple_bind_s("", "")
    entries = con.search_s("ou=People,dc=senslab,dc=info", ldap.SCOPE_SUBTREE,
                           f"uid={user}", ["sshPublicKey"])
    if len(entries) != 1:
        raise LookupError(f"expected one LDAP entry for {user!r}: "
                          f"{[entry[0] for entry in entries]}")
    keys = entries[0][1].get("sshPublicKey", [])
    return [key.decode().strip() for key in keys]


def authorized_keys(site_keys: str, frontend_key: str, portal_keys: list[str],
                    shell_key: str = "") -> bytes:
    """authorized_keys of root on the nodes of the experiment

    >>> print(authorized_keys('admin', 'front', ['k1', 'k2']).decode(), end='')
    <BLANKLINE>
    # Admin and servers ssh keys:
    admin
    <BLANKLINE>
    # User ssh keys:
    # SSH Frontend key:
    front
    # Web portal registered keys:
    k1
    k2
    >>> print(authorized_keys('admin', 'front', [], 'shell').decode(), end='')
    <BLANKLINE>
    # Admin and servers ssh keys:
    admin
    <BLANKLINE>
    # User ssh keys:
    # SSH Frontend key:
    front
    # Web portal registered keys:
    # Web shell key:
    shell
    """
    lines = ["", "# Admin and servers ssh keys:", site_keys.strip(), "",
             "# User ssh keys:", "# SSH Frontend key:", frontend_key.strip(),
             "# Web portal registered keys:"]
    lines.extend(portal_keys)
    if shell_key.strip():
        lines.extend(["# Web shell key:", shell_key.strip()])
    return ("\n".join(lines) + "\n").encode()


def read_user_keys(user: str) -> dict[str, bytes]:
    """Key pairs of the user (generated by the ssh frontend), by file name"""
    keys = {}
    fd = open_dir_nofollow(USERS_DIR, f"{user}/.ssh")
    try:
        for key_type in USER_KEY_TYPES:
            for name in (f"id_{key_type}", f"id_{key_type}.pub"):
                try:
                    keys[name] = read_file_nofollow(fd, name)
                except FileNotFoundError:
                    LOGGER.warning("%s: no %s key", user, name)
    finally:
        os.close(fd)
    return keys


def install_ssh_keys(root: str, ssh_dir: str, user_keys: dict[str, bytes],
                     keys: bytes) -> None:
    """Write the user key pairs and append the authorized keys in the root
    ssh directory of a root filesystem"""
    fd = open_dir_nofollow(root, ssh_dir, create=True, mode=0o700)
    try:
        for name, content in user_keys.items():
            mode = 0o644 if name.endswith(".pub") else 0o600
            write_file_nofollow(fd, name, content, mode)
        write_file_nofollow(fd, "authorized_keys", keys, 0o644, append=True)
    finally:
        os.close(fd)


def node_host_keys(ip_addr: str) -> dict[str, bytes]:
    """ssh host keys of a node, by file name, generated the first time"""
    keys_dir = os.path.join(node_dir(ip_addr), NODE_HOST_KEYS_DIR)
    names = [f"ssh_host_{key_type}_key{suffix}"
             for key_type in HOST_KEY_TYPES for suffix in ("", ".pub")]
    if not all(os.path.isfile(os.path.join(keys_dir, name)) for name in names):
        # ssh-keygen -A -f <prefix> writes the missing keys in <prefix>/etc/ssh
        prefix = os.path.join(keys_dir, "new")
        os.makedirs(os.path.join(prefix, "etc", "ssh"), mode=0o700, exist_ok=True)
        os.chmod(keys_dir, 0o700)
        if run(["ssh-keygen", "-A", "-f", prefix]) != 0:
            raise RuntimeError(f"generating the ssh host keys of {ip_addr} failed")
        for name in names:
            os.replace(os.path.join(prefix, "etc", "ssh", name), os.path.join(keys_dir, name))
        shutil.rmtree(prefix)
    keys = {}
    fd = os.open(keys_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in names:
            keys[name] = read_file_nofollow(fd, name)
    finally:
        os.close(fd)
    return keys


def install_host_keys(root: str, host_keys: dict[str, bytes]) -> None:
    """Write the ssh host keys of the node in a root filesystem, without
    following its symbolic links"""
    fd = open_dir_nofollow(root, ROOTFS_HOST_KEYS_DIR, create=True)
    try:
        for name, content in host_keys.items():
            write_file_nofollow(fd, name, content, 0o644 if name.endswith(".pub") else 0o600)
    finally:
        os.close(fd)


def shell_enabled() -> bool:
    """True on a site with the web shell"""
    return os.path.isfile(SHELL_AUTHORIZED_KEY)


def read_shell_key() -> str:
    """authorized_keys line of the web shell, empty on a site without it"""
    if not shell_enabled():
        return ""
    with open(SHELL_AUTHORIZED_KEY, encoding="utf-8") as shell_key:
        return shell_key.read()


def known_host_names(ip_addr: str) -> list[str]:
    """Names of a node in the known_hosts of the web shell: its host name,
    and its name in the experiments when it is an alias of the host. The
    open Linux of the gateway a8-12 is node-a8-12: a8-12 is not this host."""
    hostname = node_hostname(ip_addr)
    name = node_name(ip_addr)
    if name in (hostname, hostname.removeprefix("node-")):
        return [hostname]
    return [hostname, name]


def update_known_hosts(names: list[str], entries: list[str]) -> None:
    """Replace the lines of these host names in the known_hosts of the web
    shell by `entries`. The file is replaced atomically, the service reads
    it at any time."""
    os.makedirs(SHELL_DIR, mode=0o755, exist_ok=True)
    path = os.path.join(SHELL_DIR, SHELL_KNOWN_HOSTS)
    lock_fd = os.open(os.path.join(SHELL_DIR, SHELL_KNOWN_HOSTS_LOCK),
                      os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as known_hosts:
                lines = known_hosts.read().splitlines()
        except FileNotFoundError:
            lines = []
        kept = [line for line in lines
                if not set(line.split(" ")[0].split(",")) & set(names)]
        kept.extend(entries)
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as known_hosts:
            known_hosts.write("".join(f"{line}\n" for line in kept))
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    finally:
        os.close(lock_fd)


def add_known_host(ip_addr: str, public_keys: list[bytes]) -> None:
    """Host keys of an experiment node in the known_hosts of the web shell"""
    names = known_host_names(ip_addr)
    fields = [key.decode().split() for key in public_keys]
    if not fields:
        raise ValueError(f"{ip_addr}: no host key")
    update_known_hosts(names, [f"{','.join(names)} {' '.join(key[:2])}" for key in fields])


def yocto_host_keys(user_keys: dict[str, bytes]) -> list[bytes]:
    """Public host keys of a node booting the Yocto image: the links of
    /var/run/ssh (iot-lab-yocto, sshd-keys-linux-node) make the key pairs of
    the user its host keys"""
    return [key for name, key in sorted(user_keys.items()) if name.endswith(".pub")]


def remove_known_host(ip_addr: str) -> None:
    """Remove a node from the known_hosts of the web shell"""
    update_known_hosts(known_host_names(ip_addr), [])


def experiment_keys(config: Config, user: str) -> tuple[dict[str, bytes], bytes, int]:
    """Key pairs and authorized keys of the experiment. A missing web portal
    key list is an error, the experiment still starts with the other keys."""
    result = 0
    user_keys = read_user_keys(user)
    try:
        portal_keys = ldap_user_public_keys(config.ldap_url, user)
    except Exception as err:  # pylint: disable=broad-except
        LOGGER.error("LDAP keys of %s: %r", user, err)
        portal_keys = []
        result = 1
    with open(SITE_AUTHORIZED_KEYS, encoding="utf-8") as site_keys:
        keys = authorized_keys(site_keys.read(),
                               user_keys.get("id_rsa.pub", b"").decode(),
                               portal_keys, read_shell_key())
    return user_keys, keys, result


#
# Root filesystems
#


def yocto_tree_dir(exp_id: str) -> str:
    """Yocto root filesystem of an experiment, shared by its nodes without
    boot configuration (archive argument of start.py)

    >>> yocto_tree_dir('42_0')
    '/iotlab/images/experiments/42_0'
    """
    return os.path.join(EXP_DIR, exp_id)


def setup_yocto_image(image_path: str, image_dir: str) -> str:
    """Extract the Yocto image of the experiment in image_dir
    (yocto_tree_dir), shared by its nodes without boot configuration"""
    os.makedirs(image_dir, mode=0o755, exist_ok=True)
    if run(["tar", "xf", image_path, "-C", image_dir]) != 0:
        raise RuntimeError(f"extracting {image_path} failed")
    return image_dir


def setup_node_rootfs(config: Config, version_dir: str, exp_id: str,
                      ip_addr: str, yocto: bool = False) -> None:
    """Root filesystem of a node booting a root filesystem image or the
    unpacked root of a Yocto build (yocto), mounted on <images>/<ip>/image"""
    exp_node_dir = node_exp_dir(exp_id, ip_addr)
    target = os.path.join(node_dir(ip_addr), "image")
    if exp_id != IDLE_ID and not disk_mounted(exp_id):
        # never a root filesystem on the disk of the site host
        raise RuntimeError(f"disk of the experiment {disk_id(exp_id)} not mounted")
    if os.path.lexists(exp_node_dir):
        LOGGER.warning("%s: removing the root filesystem of a previous start", ip_addr)
        shutil.rmtree(exp_node_dir)
    os.makedirs(exp_node_dir, mode=0o700)
    if yocto:
        with open(os.path.join(exp_node_dir, YOCTO_ROOT_MARKER), "w", encoding="utf-8"):
            pass
    if config.rootfs_mode == "overlay":
        upper = os.path.join(exp_node_dir, "upper")
        work = os.path.join(exp_node_dir, "work")
        os.mkdir(upper, 0o755)
        os.mkdir(work, 0o700)
        argv = ["mount", "-t", "overlay", "overlay",
                "-o", overlay_options(version_dir, upper, work), target]
    else:
        copy = os.path.join(exp_node_dir, "root")
        if run(["cp", "-a", "--reflink=auto", version_dir, copy]) != 0:
            raise RuntimeError(f"copying {version_dir} failed")
        argv = ["mount", "--bind", copy, target]
    if run(argv) != 0:
        raise RuntimeError(f"mounting the root filesystem of {ip_addr} failed")


def create_docker_disk(config: Config, ip_addr: str) -> int:
    """Empty Docker disk of the node, formatted by the node"""
    remove_docker_disk(ip_addr)
    return run(["truncate", "-s", config.docker_disk_size, docker_disk_path(ip_addr)])


def remove_docker_disk(ip_addr: str) -> None:
    """Docker disk of the node, if any"""
    try:
        os.remove(docker_disk_path(ip_addr))
    except FileNotFoundError:
        pass


#
# Disk of an experiment
#


def experiment_disk_paths(disk: str) -> tuple[str, str]:
    """File and mount point of the disk of an experiment (disk_id)

    >>> experiment_disk_paths('42')
    ('/iotlab/images/experiments-rootfs/42.img', '/iotlab/images/experiments-rootfs/42')
    """
    mount_point = os.path.join(EXP_ROOTFS_DIR, disk)
    return f"{mount_point}{EXP_DISK_SUFFIX}", mount_point


def remove_file(path: str) -> int:
    """rm -f, 0 on success"""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as err:
        LOGGER.error("rm -f %s: %r", path, err)
        return 1
    return 0


@contextlib.contextmanager
def disk_lock() -> Iterator[None]:
    """Creation, use check and removal of the disks, one script at a time:
    the start groups of an experiment share its disk"""
    os.makedirs(EXP_ROOTFS_DIR, mode=0o755, exist_ok=True)
    lock_fd = os.open(os.path.join(EXP_ROOTFS_DIR, EXP_DISK_LOCK),
                      os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(lock_fd)


def create_loop_nodes(count: int) -> None:
    """/dev/loop0 to /dev/loop<count - 1> when missing: the kernel creates
    the loop devices on demand (/dev/loop-control), the /dev of the
    container is not updated. The kernel still chooses the free device."""
    for index in range(count):
        path = os.path.join(DEV_DIR, f"loop{index}")
        if os.path.lexists(path):
            continue
        try:
            os.mknod(path, stat.S_IFBLK | 0o660, os.makedev(LOOP_MAJOR, index))
        except FileExistsError:
            continue
        except OSError as err:
            LOGGER.warning("loop device nodes from %s not created: %r", path, err)
            return


def set_direct_io(disk: str) -> None:
    """Direct I/O of the loop device of a disk: the writes of the overlays
    are not cached twice (the ext4 of the disk and its file). Cached I/O
    when the kernel refuses it."""
    for device in loop_devices(disk):
        if run(["losetup", "--direct-io=on", device]) != 0:
            LOGGER.info("%s: no direct I/O, cached I/O", device)


class DiskSpaceError(Exception):
    """Not enough free space on the site host for a new disk"""


def free_space(path: str) -> int:
    """Bytes available to unprivileged users (f_bavail, as df)"""
    info = os.statvfs(path)
    return info.f_bavail * info.f_frsize


def check_free_space(config: Config) -> None:
    """A new disk needs its size plus the margin free on the filesystem
    of EXP_ROOTFS_DIR: the disks are sparse, the existing ones may still
    grow to their size; the margin is a safety net, not a reservation"""
    free = free_space(EXP_ROOTFS_DIR)
    needed = size_bytes(config.experiment_size) + size_bytes(config.free_margin)
    if free < needed:
        raise DiskSpaceError(f"{free} bytes free, {needed} needed (disk "
                             f"{config.experiment_size} + margin {config.free_margin})")


def setup_experiment_disk(config: Config, exp_id: str) -> Optional[str]:
    """Create the disk of the experiment of a start group and mount it,
    before the root filesystems of its nodes: a sparse file of
    config.experiment_size, ext4, loop mounted (mount -o loop: the loop
    device is detached by the unmount), direct I/O. Kept when already
    mounted (another start group, or a start run again): only a new disk
    needs free space on the site host (check_free_space, DiskSpaceError).
    Returns None, or why it can't be set up, nothing left behind."""
    disk_name = disk_id(exp_id)
    disk, mount_point = experiment_disk_paths(disk_name)
    with disk_lock():
        if is_mounted(mount_point):
            LOGGER.info("%s: disk of the experiment already mounted", exp_id)
            return None
        # not mounted: leftovers of a previous start
        if remove_tree(mount_point) or remove_file(disk):
            return f"leftovers of a previous start in {mount_point} not removed"
        check_free_space(config)
        os.mkdir(mount_point, 0o700)
        steps = (
            (["truncate", "-s", config.experiment_size, disk], "creating"),
            ([*EXP_DISK_MKFS, disk], "formatting"),
            (["mount", "-o", "loop", disk, mount_point], "loop mounting (no free loop device?)"),
        )
        for argv, step in steps:
            if argv[0] == "mount":
                create_loop_nodes(config.loop_devices)
            if run(argv) != 0:
                remove_file(disk)
                remove_tree(mount_point)
                return f"{step} {disk} failed"
        set_direct_io(disk)
    LOGGER.info("%s: disk of the experiment mounted (%s)", exp_id, config.experiment_size)
    return None


def loop_devices(disk: str) -> list[str]:
    """Loop devices attached to a file (losetup), [] if unknown"""
    try:
        proc = subprocess.run(["losetup", "--list", "--noheadings", "--output", "NAME",
                               "--associated", disk], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, universal_newlines=True, check=False)
    except OSError:
        return []
    return proc.stdout.split()


def disk_mounted(exp_id: str) -> bool:
    """The disk of the experiment of a start group is mounted"""
    return is_mounted(experiment_disk_paths(disk_id(exp_id))[1])


def remove_experiment_disk(disk_name: str) -> int:
    """Once no root filesystem of a node is mounted from it (disk_lock
    held): unmount the disk of an experiment (the loop device is detached
    with it), delete its file, remove the mount point. A directory of the
    same name without disk is removed the same way. A disk that can't be
    unmounted is kept (error)."""
    disk, mount_point = experiment_disk_paths(disk_name)
    if is_mounted(mount_point) and run(["umount", mount_point]) != 0:
        # still referenced (an overlay lazily unmounted, nfsd): detached
        # once released
        LOGGER.warning("%s: disk busy, unmounted lazily", disk_name)
        if run(["umount", "-l", mount_point]) != 0:
            LOGGER.error("%s: disk not unmounted, %s kept", disk_name, disk)
            return 1
    for device in loop_devices(disk):
        LOGGER.warning("%s: %s still attached to %s (busy), detached once released",
                       disk_name, device, disk)
    return remove_file(disk) | remove_tree(mount_point)


def release_experiment_disk(exp_id: str) -> int:
    """End of a start group, its nodes cleaned up: its directory on the disk
    removed (and the one of before the disks); the disk unmounted and
    deleted once no other start group has a node on it"""
    disk_name = disk_id(exp_id)
    _, mount_point = experiment_disk_paths(disk_name)
    result = 0
    if exp_id != disk_name:
        result |= remove_tree(os.path.join(EXP_ROOTFS_DIR, exp_id))
    with disk_lock():
        if exp_id != disk_name:
            result |= remove_tree(os.path.join(mount_point, exp_id))
        if disk_used(disk_name):
            LOGGER.info("%s: disk of the experiment kept, used by other start groups", exp_id)
            return result
        return result | remove_experiment_disk(disk_name)


def cleanup_disks() -> int:
    """Start of the nfs container: the disks not mounted (their mounts went
    with the previous container) deleted, with their mount point"""
    result = 0
    try:
        names = sorted(os.listdir(EXP_ROOTFS_DIR))
    except FileNotFoundError:
        return 0
    with disk_lock():
        for name in names:
            disk_name = name[:-len(EXP_DISK_SUFFIX)]
            if (not name.endswith(EXP_DISK_SUFFIX) or disk_name == IDLE_ID
                    or not EXP_ID_RE.match(disk_name)):
                continue
            disk, mount_point = experiment_disk_paths(disk_name)
            if is_mounted(mount_point):
                continue
            LOGGER.warning("%s: disk left by the previous nfs container removed", disk_name)
            result |= remove_file(disk) | remove_tree(mount_point)
    return result


#
# Mounts and exports
#


def node_exports(ip_addr: str) -> Iterator[str]:
    """Exported directories of a node"""
    for name in ("image", "conf", "shared"):
        yield os.path.join(node_dir(ip_addr), name)


MOUNTINFO_PATH = "/proc/self/mountinfo"
# Stacked mounts left by previous runs are unmounted, up to this count
MAX_STACKED_MOUNTS = 32


class MountEntry(NamedTuple):
    """A line of the mountinfo of the nfs container"""
    device: str  # major:minor
    point: str
    fstype: str
    options: str  # superblock options


def mount_entries() -> list[MountEntry]:
    """Mounts of the nfs container, in mount order"""
    try:
        with open(MOUNTINFO_PATH, encoding="utf-8") as mountinfo:
            return parse_mountinfo(mountinfo.read())
    except FileNotFoundError:
        return []


def parse_mountinfo(content: str) -> list[MountEntry]:
    """Lines of a mountinfo file: the mount point (5th field) and the
    superblock options octal escaped

    >>> parse_mountinfo('36 25 0:32 / /a\\\\040b rw shared:1 - overlay overlay rw,upperdir=/u\\n')
    [MountEntry(device='0:32', point='/a b', fstype='overlay', options='rw,upperdir=/u')]
    """
    entries = []
    for line in content.splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        fstype = options = ""
        if "-" in fields[6:]:
            sep = fields.index("-", 6)
            fstype = fields[sep + 1] if len(fields) > sep + 1 else ""
            options = fields[sep + 3] if len(fields) > sep + 3 else ""
        entries.append(MountEntry(fields[2], fields[4].encode().decode("unicode_escape"),
                                  fstype, options.encode().decode("unicode_escape")))
    return entries


def mount_count(path: str) -> int:
    """Number of mounts on a path, stacked ones included. os.path.ismount
    misses the bind mounts within one filesystem (the user shared
    directory, users and images on the same filesystem).

    >>> mount_count('/nonexistent/mount/point')
    0
    """
    path = os.path.normpath(path)
    return sum(1 for entry in mount_entries() if entry.point == path)


def entry_disk(entry: MountEntry, entries: list[MountEntry]) -> Optional[str]:
    """Disk (disk_id) holding a mount: an overlay with its upper layer in
    <EXP_ROOTFS_DIR>/<disk>/, a bind mount (copy mode) of the device of the
    disk mounted on <EXP_ROOTFS_DIR>/<disk>. None otherwise (idle root
    filesystems included). A root of before the disks gives its <exp_id>
    directory (removed the same way)."""
    exp_id = None
    if entry.fstype == "overlay":
        for option in entry.options.split(","):
            if option.startswith("upperdir="):
                rel = os.path.relpath(option[len("upperdir="):], EXP_ROOTFS_DIR)
                if not rel.startswith(".."):
                    exp_id = rel.split(os.sep)[0]
    else:
        for disk in entries:
            if disk.device == entry.device and os.path.dirname(disk.point) == EXP_ROOTFS_DIR:
                exp_id = os.path.basename(disk.point)
                break
    if exp_id is None or exp_id == IDLE_ID or not EXP_ID_RE.match(exp_id):
        return None
    return exp_id


def node_disk(ip_addr: str) -> Optional[str]:
    """Disk holding the root filesystem mounted for a node (the top mount of
    <images>/<ip>/image), None if none"""
    target = os.path.join(node_dir(ip_addr), "image")
    entries = mount_entries()
    on_target = [entry for entry in entries if entry.point == target]
    return entry_disk(on_target[-1], entries) if on_target else None


def disk_used(disk_name: str) -> bool:
    """A root filesystem of a node is still mounted from the disk"""
    _, mount_point = experiment_disk_paths(disk_name)
    entries = mount_entries()
    return any(entry.point != mount_point and entry_disk(entry, entries) == disk_name
               for entry in entries)


def is_mounted(path: str) -> bool:
    """A filesystem is mounted on the path"""
    return mount_count(path) > 0


def cleanup_node(ip_addr: str) -> int:
    """Unexport and unmount the directories of a node, stacked mounts of
    previous runs included. Only the exported directories are unexported:
    an idle node has no user shared directory."""
    result = 0
    exported = exported_paths(ip_addr)
    for path in node_exports(ip_addr):
        if path in exported:
            result |= run(["exportfs", "-u", f"{ip_addr}:{path}"]) != 0
    for name in ("shared", "image"):
        path = os.path.join(node_dir(ip_addr), name)
        for _ in range(min(mount_count(path), MAX_STACKED_MOUNTS)):
            if run(["umount", "-l", path]) != 0:
                result = 1
                break
    return int(result)


def parse_exports(output: str) -> set[tuple[str, str]]:
    """(path, client) pairs of exportfs -v: the client follows the path on
    the same line, or on the next one (indented) for long paths

    >>> sorted(parse_exports(
    ...     "/iotlab/images/10.0.118.7/conf\\n\\t\\t10.0.118.7(sync,ro)\\n"
    ...     "/iotlab/oci    172.16.112.0/21(sync,ro)\\n"))
    [('/iotlab/images/10.0.118.7/conf', '10.0.118.7'), ('/iotlab/oci', '172.16.112.0/21')]
    """
    pairs = set()
    path = None
    for line in output.splitlines():
        if not line.strip():
            continue
        fields = line.split()
        if not line[0].isspace():
            path = fields[0]
            fields = fields[1:]
        if path and fields:
            pairs.add((path, fields[0].split("(")[0]))
    return pairs


def exported_paths(ip_addr: str) -> set[str]:
    """Directories of the node exported to it"""
    proc = subprocess.run(["exportfs", "-v"], stdout=subprocess.PIPE,
                          universal_newlines=True, check=False)
    return {path for path, client in parse_exports(proc.stdout) if client == ip_addr}


def is_exported(ip_addr: str) -> bool:
    """A directory of the node is exported (previous experiment)"""
    exported = exported_paths(ip_addr)
    return any(path in exported for path in node_exports(ip_addr))


def mount_shared(user: str, ip_addr: str) -> int:
    """User shared directory of the node"""
    return run(["mount", "--bind", os.path.join(USERS_DIR, user, "shared"),
                os.path.join(node_dir(ip_addr), "shared")])


def export_node(user: str, ip_addr: str, fsid: Optional[str]) -> int:
    """Export the directories of the node, to the node only"""
    pwd_entry = get_user(user)
    image, conf, shared = node_exports(ip_addr)
    image_options = f"rw,no_root_squash,{EXPORT_OPTIONS}"
    if fsid is not None:
        image_options += f",fsid={fsid}"
    exports = [
        (image_options, image),
        (f"ro,no_root_squash,{EXPORT_OPTIONS}", conf),
        (f"rw,all_squash,anonuid={pwd_entry[0]},anongid={pwd_entry[1]},{EXPORT_OPTIONS}",
         shared),
    ]
    result = 0
    for options, path in exports:
        result |= run(["exportfs", "-o", options, f"{ip_addr}:{path}"])
    return result


def idle_fsid() -> str:
    """NFS filesystem id of an idle root filesystem: a new one for each, an
    idle root filesystem is rebuilt at the end of every experiment. With a
    fixed id, nfsd may resolve the file handles of the node to the previous
    (lazily unmounted) idle overlay still in its cache: the node hangs at
    boot.

    >>> idle_fsid() != idle_fsid()
    True
    """
    return str(uuid.uuid4())


def export_idle_node(ip_addr: str, fsid: str) -> int:
    """Export the idle root filesystem and the configuration of the node"""
    image, conf, _ = node_exports(ip_addr)
    exports = [
        (f"rw,no_root_squash,{EXPORT_OPTIONS},fsid={fsid}", image),
        (f"ro,no_root_squash,{EXPORT_OPTIONS}", conf),
    ]
    result = 0
    for options, path in exports:
        result |= run(["exportfs", "-o", options, f"{ip_addr}:{path}"])
    return result


def get_user(user: str) -> tuple[int, int]:
    """uid and gid of a user (LDAP through nss)"""
    import pwd  # pylint: disable=import-outside-toplevel

    entry = pwd.getpwnam(user)
    return entry.pw_uid, entry.pw_gid


#
# Journal of the nodes
#


def user_exp_dir(exp_id: str) -> str:
    """Directory of an experiment in the experiment data directory of the
    user, created by the site manager. exp_id is <experiment>_<index>
    (index of the Linux distribution of the nodes).

    >>> user_exp_dir('42_1')
    '42'
    >>> user_exp_dir('42')
    '42'
    """
    return exp_id.split('_')[0]


def write_user_image_log(user: str, exp_id: str, message: str) -> None:
    """Append a line to log/user-image.log of the experiment of the user,
    the log of the site manager for the user images: no link of the user
    followed, created owned by the user"""
    log_fd = open_user_data_dir(user)
    for name in (user_exp_dir(exp_id), "log"):
        try:
            next_fd = open_dir_nofollow_at(log_fd, name)
        finally:
            os.close(log_fd)
        log_fd = next_fd
    try:
        fd = os.open(USER_IMAGE_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
                     | os.O_CLOEXEC, 0o660, dir_fd=log_fd)
    finally:
        os.close(log_fd)
    with os.fdopen(fd, "a", encoding="utf-8") as log:
        if os.fstat(fd).st_size == 0:
            os.fchown(fd, *get_user(user))
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        log.write(f"{stamp} {message}\n")


def open_user_data_dir(user: str) -> int:
    """Open ~/.iot-lab of a user, written as root: the home is the user's,
    no link is followed but the one of home_users_sync, to the real directory
    (.iot-lab -> .senslab), that the user could point anywhere else.

    Returns a file descriptor, closed by the caller.
    """
    home_fd = open_dir_nofollow(USERS_DIR, user)
    try:
        try:
            return open_dir_nofollow_at(home_fd, USER_DATA_DIR)
        except OSError as err:
            # O_NOFOLLOW on a link: ELOOP, or ENOTDIR with O_DIRECTORY
            if err.errno not in (errno.ELOOP, errno.ENOTDIR):
                raise
        target = os.readlink(USER_DATA_DIR, dir_fd=home_fd)
        if target != USER_DATA_REAL_DIR:
            raise ValueError(f"{user}: {USER_DATA_DIR} links to {target!r}, "
                             f"not {USER_DATA_REAL_DIR}")
        return open_dir_nofollow_at(home_fd, USER_DATA_REAL_DIR)
    finally:
        os.close(home_fd)


def node_hostname(ip_addr: str) -> str:
    """Host name of a node (conf/hostname, written by iot-lab-testbed)"""
    with open(os.path.join(node_dir(ip_addr), "conf", "hostname"), encoding="utf-8") as conf:
        hostname = conf.read().strip()
    if not HOSTNAME_RE.match(hostname):
        raise ValueError(f"{ip_addr}: invalid host name: {hostname!r}")
    return hostname


def node_name(ip_addr: str) -> str:
    """Name of a node in the experiments (conf/name, written by
    iot-lab-testbed: a8-12 for the open Linux node-a8-12), its host name for
    a configuration tree without it"""
    try:
        with open(os.path.join(node_dir(ip_addr), "conf", "name"), encoding="utf-8") as conf:
            name = conf.read().strip()
    except FileNotFoundError:
        return node_hostname(ip_addr)
    if not HOSTNAME_RE.match(name):
        raise ValueError(f"{ip_addr}: invalid node name: {name!r}")
    return name


def copy_file_nofollow(src_dir_fd: int, dst_dir_fd: int, name: str, max_bytes: int,
                       owner: tuple[int, int]) -> int:
    """Copy a regular file between two directories, at most max_bytes,
    without following symbolic links and without overwriting. Returns the
    number of bytes copied."""
    src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK,
                  dir_fd=src_dir_fd)
    with os.fdopen(src, "rb") as src_file:
        if not stat.S_ISREG(os.fstat(src_file.fileno()).st_mode):
            raise ValueError(f"{name}: not a regular file")
        dst = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                      0o640, dir_fd=dst_dir_fd)
        with os.fdopen(dst, "wb") as dst_file:
            os.fchown(dst_file.fileno(), *owner)
            copied = 0
            while copied < max_bytes:
                chunk = src_file.read(min(1024 * 1024, max_bytes - copied))
                if not chunk:
                    break
                dst_file.write(chunk)
                copied += len(chunk)
    return copied


def copy_journal(user: str, exp_id: str, ip_addr: str) -> None:
    """Copy the journal of a node (<machine id>/*.journal) from its root
    filesystem to journal/<node name>/ in the directory of the experiment of
    the user, beside consumption/, radio/..., owned by the user,
    JOURNAL_MAX_BYTES at most.

    The root filesystem is the one of the user (root on the node), the log
    directory is in the home of the user: no symbolic link is followed in
    either."""
    owner = get_user(user)
    try:
        journal_fd = open_dir_nofollow(os.path.join(node_dir(ip_addr), "image"),
                                       ROOTFS_JOURNAL_DIR)
    except FileNotFoundError:
        LOGGER.info("%s: no journal", ip_addr)
        return
    try:
        data_fd = open_user_data_dir(user)
        try:
            exp_fd = open_dir_nofollow_at(data_fd, user_exp_dir(exp_id))
        finally:
            os.close(data_fd)
        try:
            # journal/, shared by the nodes of the experiment
            try:
                os.mkdir(JOURNAL_DIR, 0o750, dir_fd=exp_fd)
                created = True
            except FileExistsError:
                created = False
            journals_fd = open_dir_nofollow_at(exp_fd, JOURNAL_DIR)
            try:
                if created:
                    os.fchown(journals_fd, *owner)
                name = node_name(ip_addr)
                os.mkdir(name, 0o750, dir_fd=journals_fd)
                dst_fd = open_dir_nofollow_at(journals_fd, name)
                os.fchown(dst_fd, *owner)
            finally:
                os.close(journals_fd)
        finally:
            os.close(exp_fd)
        try:
            left = JOURNAL_MAX_BYTES
            for machine_id in sorted(os.listdir(journal_fd)):
                try:
                    src_fd = open_dir_nofollow_at(journal_fd, machine_id)
                except (OSError, ValueError):
                    continue
                try:
                    os.mkdir(machine_id, 0o750, dir_fd=dst_fd)
                    machine_fd = open_dir_nofollow_at(dst_fd, machine_id)
                    try:
                        os.fchown(machine_fd, *owner)
                        # the active journal last: the archived ones first
                        # when the copy is cut
                        for file_name in sorted(os.listdir(src_fd),
                                                key=lambda n: (not n.endswith("~") and "@" not in n, n)):
                            if left <= 0:
                                LOGGER.warning("%s: journal copy cut at %d bytes",
                                               ip_addr, JOURNAL_MAX_BYTES)
                                return
                            if not file_name.endswith((".journal", ".journal~")):
                                continue
                            try:
                                left -= copy_file_nofollow(src_fd, machine_fd, file_name,
                                                           left, owner)
                            except (OSError, ValueError) as err:
                                LOGGER.warning("%s: journal %s/%s: %r", ip_addr,
                                               machine_id, file_name, err)
                    finally:
                        os.close(machine_fd)
                finally:
                    os.close(src_fd)
        finally:
            os.close(dst_fd)
    finally:
        os.close(journal_fd)


def open_dir_nofollow_at(dir_fd: int, name: str) -> int:
    """Open a sub-directory of a directory, not a symbolic link"""
    if name in ("", ".", "..") or "/" in name:
        raise ValueError(f"invalid directory name: {name!r}")
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                   dir_fd=dir_fd)


#
# Boot of the nodes
#
# A node with a boot configuration (<images>/<ip>/boot.json, written by
# iot-lab-testbed setup_nodes) boots the image chosen for the experiment:
# start.py points <TFTP_DIR>/<ip> to the kernel directory of the choice and
# sets the root filesystem of the same build up; stop.py points it back to
# the default of the node. A choice the node can't boot falls back to the
# default, with the reason in the user image log of the experiment.
#


class Choice(NamedTuple):
    """Image chosen for the nodes of an experiment"""
    kind: str  # default|yocto|oci|user
    value: str  # distro (yocto), version directory or path (user), else ""


def parse_choice(arg: str) -> Choice:
    """First argument of start.py and stop.py: default, yocto:<distro>, oci
    or an image of the user (USER_IMAGES_DIR). Any other absolute path (the
    Yocto archive passed by the site manager before the image choice) is
    the default. Anything else (an OCI reference: the site manager passes
    the image it pulled) is a ValueError.

    >>> parse_choice('yocto:walnascar')
    Choice(kind='yocto', value='walnascar')
    >>> parse_choice('/iotlab/images/open_a8_images/image.tar.gz')
    Choice(kind='default', value='')
    >>> parse_choice('yocto:../x')
    Traceback (most recent call last):
    ValueError: invalid Yocto distro: '../x'
    >>> parse_choice('oci:docker.io/alice/image:1')
    Traceback (most recent call last):
    ValueError: invalid image: 'oci:docker.io/alice/image:1'
    """
    if arg.startswith("yocto:"):
        distro = arg[len("yocto:"):]
        if not DISTRO_RE.match(distro):
            raise ValueError(f"invalid Yocto distro: {distro!r}")
        return Choice("yocto", distro)
    if arg == "oci":
        return Choice("oci", "")
    if arg.startswith(USER_IMAGES_DIR + "/"):
        return Choice("user", arg)
    if arg == "default" or arg.startswith("/"):
        return Choice("default", "")
    raise ValueError(f"invalid image: {arg!r}")


class NodeBoot(NamedTuple):
    """How a node boots a choice"""
    kind: str  # yocto|rootfs
    # overlay lower layer: root of the Yocto build, or version directory;
    # the Yocto archive for the tree of the nodes without boot configuration
    root: str
    tftp: str  # target of the TFTP link of the node, relative to TFTP_DIR


def read_boot_config(ip_addr: str) -> Optional[dict]:
    """Boot configuration of a node, None for a node without one (its boot
    is fixed: the code of before the image choice). An invalid one is a
    ValueError.

    {"target": "a8", "kernel": "uImage", "default": "yocto:walnascar",
     "yocto": ["walnascar", "dunfell"], "oci": true}
    """
    path = os.path.join(node_dir(ip_addr), BOOT_FILE)
    try:
        with open(path, encoding="utf-8") as boot_file:
            content = boot_file.read()
    except FileNotFoundError:
        return None
    try:
        boot_config = json.loads(content)
    except ValueError as err:
        raise ValueError(f"{path}: invalid JSON: {err}") from None
    if not isinstance(boot_config, dict):
        raise ValueError(f"{path}: not a JSON object")
    for name in ("target", "kernel"):
        value = boot_config.get(name)
        if not isinstance(value, str) or not BOOT_NAME_RE.match(value):
            raise ValueError(f"{path}: invalid {name}: {value!r}")
    distros = boot_config.get("yocto", [])
    if not isinstance(distros, list) or not all(
            isinstance(distro, str) and DISTRO_RE.match(distro) for distro in distros):
        raise ValueError(f"{path}: invalid yocto: {distros!r}")
    oci = boot_config.get("oci", False)
    if not isinstance(oci, bool):
        raise ValueError(f"{path}: invalid oci: {oci!r}")
    default = boot_config.get("default")
    if not isinstance(default, str) or parse_choice(default).kind not in ("yocto", "oci"):
        raise ValueError(f"{path}: invalid default: {default!r}")
    return {"target": boot_config["target"], "kernel": boot_config["kernel"],
            "default": default, "yocto": distros, "oci": oci}


def resolve_yocto(distro: str, boot_config: dict) -> NodeBoot:
    """Current build of a distro for the target of the node, resolved now:
    the TFTP link names the build directory (never the <target> link that
    an upload moves), the root is the overlay lower layer of the same build
    (rootfs/, unpacked by the upload). The cleanup of the uploads keeps a
    build a TFTP link points into or an overlay mounts."""
    if distro not in boot_config["yocto"]:
        raise ValueError(f"yocto:{distro} not offered")
    target = boot_config["target"]
    distro_dir = os.path.realpath(os.path.join(YOCTO_DIR, distro))
    build_dir = os.path.realpath(os.path.join(distro_dir, target))
    build = os.path.basename(build_dir)
    rootfs = os.path.join(build_dir, YOCTO_ROOTFS)
    # .complete is written last by the upload, rootfs/ renamed once
    # unpacked: never a half-copied build nor a half-unpacked root
    if (os.path.dirname(build_dir) != distro_dir
            or not build.startswith(f"{target}.")
            or not os.path.isfile(os.path.join(build_dir, ".complete"))
            or not os.path.isfile(os.path.join(build_dir, boot_config["kernel"]))
            or os.path.islink(rootfs) or not os.path.isdir(rootfs)):
        raise ValueError(f"yocto:{distro} not uploaded on the site")
    return NodeBoot("yocto", rootfs, f"yocto/{distro}/{build}")


def resolve_oci(ip_addr: str, boot_config: dict) -> NodeBoot:
    """Deployed root filesystem version of the node and its kernel in the
    TFTP root (the version, never the tag)"""
    if not boot_config["oci"]:
        raise ValueError("oci not offered")
    version_dir = node_rootfs_version(ip_addr)
    if version_dir is None:
        raise ValueError("oci: no root filesystem image deployed")
    flavour_dir, version = os.path.split(version_dir)
    tftp = "/".join((TFTP_OCI_DIR, os.path.basename(flavour_dir), version,
                     boot_config["target"]))
    if not os.path.isfile(os.path.join(TFTP_DIR, tftp, boot_config["kernel"])):
        raise ValueError("oci: kernel not deployed")
    return NodeBoot("rootfs", version_dir, tftp)


def resolve_boot(ip_addr: str, choice: Choice, boot_config: dict) -> NodeBoot:
    """How the node boots the choice, a ValueError with the reason when it
    can't. A user image (choice value: its version directory, checked by
    user_image_dir) is the lower layer on the kernel of the deployed
    version."""
    if choice.kind == "default":
        default = parse_choice(boot_config["default"])
        if default.kind not in ("yocto", "oci"):
            raise ValueError(f"invalid default: {boot_config['default']!r}")
        return resolve_boot(ip_addr, default, boot_config)
    if choice.kind == "yocto":
        return resolve_yocto(choice.value, boot_config)
    if choice.kind == "oci":
        return resolve_oci(ip_addr, boot_config)
    if choice.kind == "user":
        deployed = resolve_oci(ip_addr, boot_config)
        check_user_image(choice.value, deployed.root)
        return deployed._replace(root=choice.value)
    raise ValueError(f"invalid choice: {choice!r}")


def node_user_log(user: str, exp_id: str, ip_addr: str, message: str) -> None:
    """"<node>: <message>" in the user image log, a failure logged only"""
    guarded(f"{ip_addr}: user image log", lambda: write_user_image_log(
        user, exp_id, f"{node_name(ip_addr)}: {message}"))


def node_boot(user: str, exp_id: str, ip_addr: str, choice: Choice,
              boot_config: dict, reason: Optional[str] = None) -> Optional[NodeBoot]:
    """The choice, or the default of the node with the reason in the user
    image log. An image of the user that can't boot falls back to the
    IoT-LAB OCI image of the site (oci) when the node offers it, before the
    default. reason: why the choice can't boot, known beforehand (invalid
    image argument, build removed during the start), the choice is then not
    resolved. None when the default can't boot either ("not set up" in the
    user image log)."""
    if reason is None and choice.kind != "default":
        try:
            return resolve_boot(ip_addr, choice, boot_config)
        except ValueError as err:
            reason = str(err)
    if reason is not None and choice.kind == "user":
        try:
            boot = resolve_boot(ip_addr, Choice("oci", ""), boot_config)
        except ValueError as err:
            reason = f"{reason}; IoT-LAB OCI image: {err}"
        else:
            LOGGER.warning("%s: %s not booted, IoT-LAB OCI image: %s", ip_addr,
                           choice.value, reason)
            node_user_log(user, exp_id, ip_addr, f"IoT-LAB OCI image: {reason}")
            return boot
    try:
        boot = resolve_boot(ip_addr, Choice("default", ""), boot_config)
    except ValueError as err:
        message = f"not set up: {err}"
        if reason is not None and choice.kind != "default":
            message = f"not set up: {reason}; default: {err}"
        LOGGER.error("%s: %s", ip_addr, message)
        node_user_log(user, exp_id, ip_addr, message)
        return None
    if reason is not None and choice.kind != "default":
        LOGGER.warning("%s: %s not booted, default image: %s", ip_addr,
                       choice.value or choice.kind, reason)
        node_user_log(user, exp_id, ip_addr, f"default image: {reason}")
    return boot


def boot_kernel_path(tftp: str, kernel: str) -> str:
    """Kernel of a TFTP link target, as seen in the nfs container: the
    Yocto builds in YOCTO_DIR (yocto/ of the TFTP root is a volume of the
    TFTP container only)

    >>> boot_kernel_path('yocto/walnascar/a8.x-1', 'uImage')
    '/iotlab/images/yocto/walnascar/a8.x-1/uImage'
    >>> boot_kernel_path('oci/open/debian-armhf/0123456789ab/a8', 'uImage')
    '/iotlab/tftpd/oci/open/debian-armhf/0123456789ab/a8/uImage'
    """
    if tftp.startswith("yocto/"):
        return os.path.join(YOCTO_DIR, tftp[len("yocto/"):], kernel)
    return os.path.join(TFTP_DIR, tftp, kernel)


def set_tftp_link(ip_addr: str, target: str) -> int:
    """Point <TFTP_DIR>/<ip> to target (relative to TFTP_DIR), replaced
    atomically: the node may read its kernel at any time. Anything but a
    link in place is left alone (error)."""
    link = os.path.join(TFTP_DIR, ip_addr)
    tmp_link = os.path.join(TFTP_DIR, f".{ip_addr}.new")
    try:
        if os.path.lexists(link) and not os.path.islink(link):
            raise ValueError(f"{link}: not a symbolic link")
        if os.path.lexists(tmp_link):
            os.unlink(tmp_link)
        os.symlink(target, tmp_link)
        os.replace(tmp_link, link)
    except (OSError, ValueError) as err:
        LOGGER.error("%s: TFTP link not set to %s: %r", ip_addr, target, err)
        if os.path.islink(tmp_link):
            os.unlink(tmp_link)
        return 1
    LOGGER.info("%s: boots %s", ip_addr, target)
    return 0


def reset_boot(ip_addr: str) -> int:
    """Point the TFTP link of a node with a boot configuration to its
    default (end of an experiment), 0 for a node without one"""
    try:
        boot_config = read_boot_config(ip_addr)
        if boot_config is None:
            return 0
        boot = resolve_boot(ip_addr, Choice("default", ""), boot_config)
    except ValueError as err:
        LOGGER.error("%s: default boot not set: %s", ip_addr, err)
        return 1
    return set_tftp_link(ip_addr, boot.tftp)


class NodeRoot(NamedTuple):
    """Root filesystem of a node in an experiment"""
    # tree: Yocto tree of the experiment shared by the nodes without boot
    # configuration, bind mounted; rootfs, yocto: overlay (or copy) of a
    # deployed version or of the root of a Yocto build
    kind: str
    path: str  # Yocto tree, or lower layer
    tftp: Optional[str]  # TFTP link, None for a node without boot configuration


def boot_roots(boots: dict[str, NodeBoot]) -> dict[str, NodeRoot]:
    """Roots of the nodes with a boot configuration: each node its own
    overlay, the root of a Yocto build or a deployed version as lower layer
    (two nodes on the same build share the lower layer, not their writes)"""
    return {ip_addr: NodeRoot(boot.kind, boot.root, boot.tftp)
            for ip_addr, boot in boots.items()}


def extract_trees(exp_id: str, trees: dict[str, NodeBoot], done: set[str],
                  roots: dict[str, NodeRoot], user_keys: dict[str, bytes],
                  keys: bytes) -> int:
    """Extract the Yocto tree of the nodes without boot configuration, with
    the ssh keys of the user, unless done; its nodes lose their root when it
    fails"""
    result = 0
    for tree_dir in sorted(trees):
        if tree_dir in done:
            continue
        done.add(tree_dir)
        archive = trees[tree_dir].root
        step = guarded(f"Yocto image {archive}", lambda: setup_yocto_image(archive, tree_dir))
        step = step or guarded(f"ssh keys of the Yocto image {archive}", lambda: install_ssh_keys(
            tree_dir, YOCTO_SSH_DIR, user_keys, keys))
        if step:
            result |= step
            for ip_addr, root in list(roots.items()):
                if root.kind == "tree" and root.path == tree_dir:
                    del roots[ip_addr]
    return result


def cleanup_previous(ip_addr: str, exp_id: str) -> int:
    """cleanup_node of a node still set up for a previous experiment
    (missed stop, or its idle root filesystem). The disk of that previous
    experiment is then unmounted and its file deleted, once no root
    filesystem of another node uses it."""
    previous = node_disk(ip_addr)
    result = cleanup_node(ip_addr)
    if previous is None or previous == disk_id(exp_id):
        return result
    with disk_lock():
        if disk_used(previous):
            LOGGER.info("%s: disk of the experiment %s kept, used by other nodes",
                        ip_addr, previous)
            return result
        LOGGER.warning("%s: removing the disk of the experiment %s (missed stop)",
                       ip_addr, previous)
        return result | remove_experiment_disk(previous)


def release_node(ip_addr: str, exp_id: str) -> int:
    """A node of the experiment that is not set up: the mounts and exports
    of a previous experiment (missed stop) removed, its TFTP link back to
    its default, so that it never boots on them"""
    result = 0
    if is_mounted(os.path.join(node_dir(ip_addr), "image")) or is_exported(ip_addr):
        LOGGER.warning("%s: not set up, cleaning up a previous experiment", ip_addr)
        result |= cleanup_previous(ip_addr, exp_id)
    if os.path.lexists(os.path.join(node_dir(ip_addr), BOOT_FILE)):
        result |= reset_boot(ip_addr)
    return result


#
# Start and stop
#


def guarded_error(func: Callable[[], object]) -> Optional[str]:
    """Message of the ValueError raised by func, None if it succeeds"""
    try:
        func()
    except ValueError as err:
        return str(err)
    return None


def guarded(step: str, func: Callable[[], object]) -> int:
    """Run a step, log its failure, return 0 on success"""
    try:
        func()
    except Exception as err:  # pylint: disable=broad-except
        LOGGER.error("%s: %r", step, err)
        return 1
    return 0


def start(image_path: str, user: str, exp_id: str, ip_addrs: list[str],
          config: Optional[Config] = None) -> int:
    """Setup the boot, the root filesystems and the exports of the nodes.

    image_path: the image chosen for the experiment (parse_choice):
    default, yocto:<distro>, oci or an image of the user (USER_IMAGES_DIR).

    The nodes with a boot configuration boot the choice, or their default
    when they can't or when image_path is invalid (reason in the user image
    log); a node that can't boot its default is not set up. A node not set
    up is released (release_node): never left on the mounts, exports and
    TFTP link of a previous experiment.

    The nodes without one boot as before the image choice: image_path is
    the Yocto archive of the nodes without a deployed root filesystem
    version; an image of the user is the root filesystem of the nodes of
    the same flavour and base version, the others boot their deployed
    version, the nodes without a deployed version are not set up.
    """
    LOGGER.info("Start experiment: %s-%s %s %s", user, exp_id, image_path, ip_addrs)
    config = config or Config.load()
    check_user(user)
    check_exp_id(exp_id)

    try:
        choice = parse_choice(image_path)
        invalid = None
    except ValueError:
        # the nodes with a boot configuration boot their default
        choice = Choice("invalid", image_path)
        invalid = f"invalid image {image_path}"
    user_dir = user_image_dir(image_path, user, exp_id) if choice.kind == "user" else None
    node_choice = Choice("user", user_dir) if user_dir is not None else choice
    user_keys, keys, result = experiment_keys(config, user)

    boots: dict[str, NodeBoot] = {}
    boot_configs: dict[str, dict] = {}
    legacy: list[str] = []
    for ip_addr in ip_addrs:
        try:
            boot_config = read_boot_config(ip_addr)
        except ValueError as err:
            LOGGER.error("%s: not set up: %s", ip_addr, err)
            result |= 1
            continue
        if boot_config is None:
            legacy.append(ip_addr)
            continue
        boot_configs[ip_addr] = boot_config
        boot = node_boot(user, exp_id, ip_addr, node_choice, boot_config, invalid)
        if boot is None:
            result |= 1
        else:
            boots[ip_addr] = boot

    roots: dict[str, NodeRoot] = {}
    trees: dict[str, NodeBoot] = {}
    versions = {ip_addr: node_rootfs_version(ip_addr) for ip_addr in legacy}
    if user_dir is not None:
        # the open Linux nodes boot root filesystem images: a node without a
        # deployed version is not set up; a node that can't boot the image
        # of the user boots its deployed version (the IoT-LAB OCI image of
        # the site, its default)
        for ip_addr, version_dir in list(versions.items()):
            if version_dir is None:
                LOGGER.error("%s: no root filesystem image deployed, user image %s "
                             "not used", ip_addr, user_dir)
                result |= 1
                del versions[ip_addr]
                continue
            reason = guarded_error(lambda: check_user_image(user_dir, version_dir))
            if reason:
                LOGGER.warning("%s: user image %s not used, IoT-LAB OCI image: %s",
                               ip_addr, user_dir, reason)
                # the user sees why, as for a refused pull (site manager)
                node_user_log(user, exp_id, ip_addr, f"IoT-LAB OCI image: {reason}")
            else:
                versions[ip_addr] = user_dir
    legacy_tree = yocto_tree_dir(exp_id)
    for ip_addr, version_dir in versions.items():
        if version_dir is not None:
            roots[ip_addr] = NodeRoot("rootfs", version_dir, None)
        elif image_path.startswith("/"):
            roots[ip_addr] = NodeRoot("tree", legacy_tree, None)
            trees.setdefault(legacy_tree, NodeBoot("yocto", image_path, ""))
        else:
            LOGGER.error("%s: no boot configuration and no Yocto archive (%s), "
                         "not set up", ip_addr, image_path)
            result |= 1

    # the kernel of a resolved build may be removed by an upload until the
    # TFTP link names it: checked once the Yocto tree of the nodes without
    # boot configuration is extracted, the node then boots its default (one
    # more resolution), else is not set up
    extracted: set[str] = set()
    pending = boots
    for last in (False, True):
        roots.update(boot_roots(pending))
        result |= extract_trees(exp_id, trees, extracted, roots, user_keys, keys)
        retried: dict[str, NodeBoot] = {}
        for ip_addr in pending:
            root = roots.get(ip_addr)
            if root is None or os.path.isfile(boot_kernel_path(
                    root.tftp, boot_configs[ip_addr]["kernel"])):
                continue
            del roots[ip_addr]
            reason = f"{root.tftp} removed from the site"
            if last:
                LOGGER.error("%s: not set up: %s", ip_addr, reason)
                node_user_log(user, exp_id, ip_addr, f"not set up: {reason}")
                result |= 1
                continue
            boot = node_boot(user, exp_id, ip_addr, node_choice, boot_configs[ip_addr], reason)
            if boot is None:
                result |= 1
            else:
                retried[ip_addr] = boot
        pending = retried
        if not pending:
            break

    # the disk of the experiment, before the root filesystems on it
    on_disk = [ip_addr for ip_addr, root in roots.items() if root.kind in ("rootfs", "yocto")]
    if on_disk:
        user_reason = "no disk for the root filesystems of the experiment on the site"
        try:
            reason = setup_experiment_disk(config, exp_id)
        except DiskSpaceError as err:
            reason = f"not enough free space: {err}"
            user_reason = ("not enough disk space on the site for the root "
                           "filesystems of the experiment")
        except OSError as err:
            reason = repr(err)
        if reason is not None:
            LOGGER.error("%s: disk of the experiment not set up, nodes %s not set up: %s",
                         exp_id, on_disk, reason)
            result |= 1
            for ip_addr in on_disk:
                del roots[ip_addr]
                node_user_log(user, exp_id, ip_addr, f"not set up: {user_reason}")

    for ip_addr in ip_addrs:
        if ip_addr not in roots:
            result |= release_node(ip_addr, exp_id)

    for ip_addr in ip_addrs:
        root = roots.get(ip_addr)
        if root is None:
            continue
        target = os.path.join(node_dir(ip_addr), "image")
        idle = node_has(ip_addr, IDLE_MARKER)
        # before the power cycle of the node: its experiment boot is restricted
        result |= set_restricted_boot(ip_addr)
        if is_mounted(target) or is_exported(ip_addr):
            if idle:
                LOGGER.info("%s: leaving the idle root filesystem", ip_addr)
            else:
                LOGGER.warning("%s: cleaning up a previous experiment", ip_addr)
            result |= cleanup_previous(ip_addr, exp_id)
        if idle:
            result |= remove_tree(node_exp_dir(IDLE_ID, ip_addr))
        # before the mounts: the gateway powers the node on after start.py
        if root.tftp is not None and set_tftp_link(ip_addr, root.tftp):
            result |= 1
            continue
        if root.kind == "tree":
            result |= run(["mount", "--bind", root.path, target])
            if shell_enabled():
                guarded(f"{ip_addr}: web shell known_hosts", lambda: add_known_host(
                    ip_addr, yocto_host_keys(user_keys)))
            fsid = None
        elif not disk_mounted(exp_id):
            # disk gone since the start of the group: never a root on the
            # disk of the site host, the node released as for a failed disk
            LOGGER.error("%s: disk of the experiment not mounted, not set up", ip_addr)
            node_user_log(user, exp_id, ip_addr,
                          "not set up: no disk for the root filesystems of the "
                          "experiment on the site")
            result |= 1 | release_node(ip_addr, exp_id)
            continue
        elif root.kind == "yocto":
            # the ssh keys of the user are the host keys of the Yocto images
            lower = root.path
            step = guarded(f"{ip_addr}: root filesystem {lower}",
                           lambda: setup_node_rootfs(config, lower, exp_id, ip_addr, yocto=True))
            if step:
                result |= step
                continue
            result |= guarded(f"{ip_addr}: ssh keys", lambda: install_ssh_keys(
                target, YOCTO_SSH_DIR, user_keys, keys))
            if shell_enabled():
                guarded(f"{ip_addr}: web shell known_hosts", lambda: add_known_host(
                    ip_addr, yocto_host_keys(user_keys)))
            fsid = export_fsid(exp_id, ip_addr) if config.rootfs_mode == "overlay" else None
        else:
            version_dir = root.path
            step = guarded(f"{ip_addr}: root filesystem {version_dir}",
                           lambda: setup_node_rootfs(config, version_dir, exp_id, ip_addr))
            if step:
                result |= step
                continue
            result |= guarded(f"{ip_addr}: ssh keys", lambda: install_ssh_keys(
                target, ROOTFS_SSH_DIR, user_keys, keys))
            result |= guarded(f"{ip_addr}: ssh host keys", lambda: install_host_keys(
                target, node_host_keys(ip_addr)))
            if shell_enabled():
                # only the web shell depends on it: the experiment starts anyway
                guarded(f"{ip_addr}: web shell known_hosts", lambda: add_known_host(
                    ip_addr, [node_host_keys(ip_addr)["ssh_host_ed25519_key.pub"]]))
            fsid = export_fsid(exp_id, ip_addr) if config.rootfs_mode == "overlay" else None
            if node_has(ip_addr, DOCKER_DISK_MARKER):
                result |= create_docker_disk(config, ip_addr)
        result |= mount_shared(user, ip_addr)
        result |= export_node(user, ip_addr, fsid)

    LOGGER.log(logging.INFO if result == 0 else logging.ERROR,
               "Start experiment: %s-%s %s", user, exp_id,
               "SUCCESS" if result == 0 else "FAILED")
    return 1 if result else 0


def remove_tree(path: str) -> int:
    """rm -rf, 0 on success"""
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError as err:
        LOGGER.error("rm -rf %s: %r", path, err)
        return 1
    return 0


def setup_idle(config: Config, ip_addr: str) -> int:
    """Idle root filesystem of a node: overlay on its deployed version, ssh
    keys of the administrators and servers only, no user shared directory"""
    version_dir = node_rootfs_version(ip_addr)
    if version_dir is None:
        LOGGER.error("%s: idle node without a root filesystem image", ip_addr)
        return 1
    result = guarded(f"{ip_addr}: idle root filesystem {version_dir}",
                     lambda: setup_node_rootfs(config, version_dir, IDLE_ID, ip_addr))
    if result:
        return result
    with open(SITE_AUTHORIZED_KEYS, encoding="utf-8") as site_keys:
        keys = f"\n# Admin and servers ssh keys:\n{site_keys.read().strip()}\n".encode()
    target = os.path.join(node_dir(ip_addr), "image")
    result |= guarded(f"{ip_addr}: ssh keys", lambda: install_ssh_keys(
        target, ROOTFS_SSH_DIR, {}, keys))
    result |= guarded(f"{ip_addr}: ssh host keys", lambda: install_host_keys(
        target, node_host_keys(ip_addr)))
    fsid = idle_fsid()
    result |= guarded(f"{ip_addr}: idle root filesystem state", lambda: save_idle_state(
        ip_addr, fsid, version_dir))
    set_unrestricted_boot(ip_addr)
    return result | export_idle_node(ip_addr, fsid)


def tftp_state_path(ip_addr: str) -> str:
    """
    >>> tftp_state_path('10.0.12.3')
    '/iotlab/tftpd-state/10.0.12.3.cfg'
    """
    return os.path.join(TFTP_STATE_DIR, f"{ip_addr}.cfg")


def set_unrestricted_boot(ip_addr: str) -> None:
    """Boot of the idle root filesystem: no restriction of the experiments.
    A failure is logged only (the node boots restricted)."""
    try:
        with open(tftp_state_path(ip_addr), "w", encoding="utf-8") as state:
            state.write(UNRESTRICTED_BOOT)
    except OSError as err:
        LOGGER.warning("%s: unrestricted boot not set: %r", ip_addr, err)


def set_restricted_boot(ip_addr: str) -> int:
    """Boot of an experiment: the restrictions of the experiments"""
    try:
        os.remove(tftp_state_path(ip_addr))
    except FileNotFoundError:
        pass
    except OSError as err:
        LOGGER.error("%s: restricted boot not set: %r", ip_addr, err)
        return 1
    return 0


def save_idle_state(ip_addr: str, fsid: str, version_dir: str) -> None:
    """NFS filesystem id and lower layer of the idle root filesystem"""
    idle_dir = node_exp_dir(IDLE_ID, ip_addr)
    for name, value in ((IDLE_FSID_FILE, fsid), (IDLE_LOWER_FILE, version_dir)):
        with open(os.path.join(idle_dir, name), "w", encoding="utf-8") as state:
            state.write(f"{value}\n")


def read_idle_state(ip_addr: str) -> Optional[tuple[str, str]]:
    """NFS filesystem id and lower layer of the idle root filesystem of a
    node, None if it has none (or an invalid one): its lower layer must
    still be a complete deployed version"""
    idle_dir = node_exp_dir(IDLE_ID, ip_addr)
    try:
        with open(os.path.join(idle_dir, IDLE_FSID_FILE), encoding="utf-8") as state:
            fsid = str(uuid.UUID(state.read().strip()))
        with open(os.path.join(idle_dir, IDLE_LOWER_FILE), encoding="utf-8") as state:
            version_dir = state.read().strip()
    except (OSError, ValueError):
        return None
    flavour_dir, version = os.path.split(version_dir)
    if (os.path.dirname(flavour_dir) != ROOTFS_DIR or not VERSION_RE.match(version)
            or not os.path.isfile(os.path.join(version_dir, ".complete"))):
        return None
    return fsid, version_dir


def resume_idle(config: Config, ip_addr: str) -> Optional[int]:
    """Mount and export again the idle root filesystem of a node, unchanged
    (same layers, same NFS filesystem id), after a restart of the nfs
    container: the running node keeps using it. Returns None when there is
    nothing to resume, the result of the exports otherwise."""
    state = read_idle_state(ip_addr)
    if state is None:
        return None
    fsid, version_dir = state
    idle_dir = node_exp_dir(IDLE_ID, ip_addr)
    target = os.path.join(node_dir(ip_addr), "image")
    upper = os.path.join(idle_dir, "upper")
    work = os.path.join(idle_dir, "work")
    copy = os.path.join(idle_dir, "root")
    if config.rootfs_mode == "overlay" and os.path.isdir(upper) and os.path.isdir(work):
        argv = ["mount", "-t", "overlay", "overlay",
                "-o", overlay_options(version_dir, upper, work), target]
    elif config.rootfs_mode == "copy" and os.path.isdir(copy):
        argv = ["mount", "--bind", copy, target]
    else:
        return None
    if run(argv) != 0:
        LOGGER.warning("%s: the idle root filesystem can't be mounted again", ip_addr)
        return None
    LOGGER.info("%s: idle root filesystem mounted again (%s)", ip_addr, version_dir)
    set_unrestricted_boot(ip_addr)
    return export_idle_node(ip_addr, fsid)


def idle(ip_addrs: list[str], config: Optional[Config] = None) -> int:
    """Setup the idle root filesystem of nodes not in an experiment"""
    LOGGER.info("Idle nodes: %s", ip_addrs)
    config = config or Config.load()
    result = 0
    for ip_addr in ip_addrs:
        if not node_has(ip_addr, IDLE_MARKER):
            LOGGER.error("%s: not an idle node", ip_addr)
            result = 1
            continue
        if is_mounted(os.path.join(node_dir(ip_addr), "image")) or is_exported(ip_addr):
            LOGGER.info("%s: root filesystem already set up, left unchanged", ip_addr)
            continue
        resumed = resume_idle(config, ip_addr)
        if resumed is not None:
            result |= resumed
            continue
        result |= remove_tree(node_exp_dir(IDLE_ID, ip_addr))
        result |= setup_idle(config, ip_addr)
    LOGGER.log(logging.INFO if result == 0 else logging.ERROR,
               "Idle nodes: %s", "SUCCESS" if result == 0 else "FAILED")
    return 1 if result else 0


def idle_nodes() -> list[str]:
    """Nodes with the idle marker"""
    try:
        names = sorted(os.listdir(IMAGES_DIR))
    except FileNotFoundError:
        return []
    return [name for name in names if node_has(name, IDLE_MARKER)]


def stop(exp_id: str, ip_addrs: list[str], config: Optional[Config] = None,
         user: Optional[str] = None, image_path: Optional[str] = None) -> int:
    """Unexport and unmount the directories of the nodes, remove the root
    filesystems (the disk of the experiment: unmounted, file deleted) and
    the Docker disks of the experiment, back to their idle
    root filesystem for the idle nodes. With the user, the journal of the
    nodes booting a root filesystem image is copied for the user first (a
    failure is logged, the stop goes on). A user image of the experiment
    (image_path) is removed once its nodes are cleaned up."""
    LOGGER.info("Stop experiment: %s %s", exp_id, ip_addrs)
    check_exp_id(exp_id)
    if user is not None:
        check_user(user)
    result = 0
    for ip_addr in ip_addrs:
        if user is not None and node_has_rootfs(exp_id, ip_addr):
            guarded(f"{ip_addr}: journal copy", lambda: copy_journal(user, exp_id, ip_addr))
        if shell_enabled():
            guarded(f"{ip_addr}: web shell known_hosts",
                    lambda: remove_known_host(ip_addr))
        result |= cleanup_node(ip_addr)
        # a failure is counted, the stop goes on
        result |= reset_boot(ip_addr)
        remove_docker_disk(ip_addr)
    result |= remove_tree(os.path.join(EXP_DIR, exp_id))
    # once the overlays of the nodes are unmounted and unexported
    result |= release_experiment_disk(exp_id)
    if user is not None and image_path is not None:
        result |= remove_user_image(image_path, user, exp_id)
    idle_addrs = []
    for ip_addr in ip_addrs:
        if not node_has(ip_addr, IDLE_MARKER):
            continue
        if os.path.lexists(os.path.join(node_dir(ip_addr), BOOT_FILE)):
            # its kernel is the default of the node, not the idle one
            LOGGER.warning("%s: idle marker ignored, the node has a boot configuration",
                           ip_addr)
            continue
        idle_addrs.append(ip_addr)
    if idle_addrs:
        config = config or Config.load()
        for ip_addr in idle_addrs:
            result |= remove_tree(node_exp_dir(IDLE_ID, ip_addr))
            result |= setup_idle(config, ip_addr)
    LOGGER.log(logging.INFO if result == 0 else logging.ERROR,
               "Stop experiment: %s %s", exp_id, "SUCCESS" if result == 0 else "FAILED")
    return 1 if result else 0
