"""Tests of start_stop.py, without root: commands and LDAP are mocked.

    python3 -m pytest --doctest-modules tools/start_stop_experiment
"""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest

import start_stop

VERSION = "0123456789ab"
IP_ROOTFS = "10.0.12.1"
IP_YOCTO = "10.0.12.2"
# idle node with a Docker disk (Jetson)
IP_IDLE = "10.0.14.7"


@pytest.fixture(name="site")
def fixture_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Directories of the nfs container in tmp_path, a deployed version, a
    node booting it and a node booting the Yocto image"""
    images = tmp_path / "images"
    rootfs = tmp_path / "oci" / "open"
    users = tmp_path / "users"
    monkeypatch.setattr(start_stop, "IMAGES_DIR", str(images))
    monkeypatch.setattr(start_stop, "EXP_DIR", str(images / "experiments"))
    monkeypatch.setattr(start_stop, "EXP_ROOTFS_DIR", str(images / "experiments-rootfs"))
    monkeypatch.setattr(start_stop, "ROOTFS_DIR", str(rootfs))
    monkeypatch.setattr(start_stop, "USERS_DIR", str(users))
    monkeypatch.setattr(start_stop, "NBD_DIR", str(tmp_path / "nbd"))
    (tmp_path / "nbd").mkdir()
    monkeypatch.setattr(start_stop, "TFTP_STATE_DIR", str(tmp_path / "tftpd-state"))
    (tmp_path / "tftpd-state").mkdir()
    # files are owned by root in the nfs container
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: None)

    version = rootfs / "debian-armhf" / VERSION
    (version / "root").mkdir(parents=True)
    (version / ".complete").write_text("image\n")
    (rootfs / "debian-armhf" / "1.0").symlink_to(VERSION)
    for ip_addr in (IP_ROOTFS, IP_YOCTO):
        for name in ("image", "conf", "shared"):
            (images / ip_addr / name).mkdir(parents=True)
    (images / IP_ROOTFS / "rootfs").symlink_to(rootfs / "debian-armhf" / "1.0")
    for name in ("image", "conf", "shared"):
        (images / IP_IDLE / name).mkdir(parents=True)
    (images / IP_IDLE / "rootfs").symlink_to(rootfs / "debian-armhf" / "1.0")
    (images / IP_IDLE / "idle").write_text("")
    (images / IP_IDLE / "docker-disk").write_text("")
    # host keys of the nodes already generated
    for ip_addr in (IP_ROOTFS, IP_IDLE):
        keys_dir = images / ip_addr / "ssh-host-keys"
        keys_dir.mkdir(mode=0o700)
        for key_type in start_stop.HOST_KEY_TYPES:
            for suffix in ("", ".pub"):
                (keys_dir / f"ssh_host_{key_type}_key{suffix}").write_text(f"{ip_addr} {key_type}\n")

    ssh = users / "alice" / ".ssh"
    ssh.mkdir(parents=True)
    (users / "alice" / "shared").mkdir()
    (ssh / "id_rsa").write_text("private\n")
    (ssh / "id_rsa.pub").write_text("ssh-rsa FRONTEND\n")

    site_keys = tmp_path / "authorized_keys"
    site_keys.write_text("ssh-ed25519 ADMIN\n")
    monkeypatch.setattr(start_stop, "SITE_AUTHORIZED_KEYS", str(site_keys))
    monkeypatch.setattr(start_stop, "SHELL_AUTHORIZED_KEY",
                        str(tmp_path / "shell_authorized_key"))
    monkeypatch.setattr(start_stop, "SHELL_DIR", str(tmp_path / "shell"))
    monkeypatch.setattr(start_stop, "ldap_user_public_keys",
                        lambda url, user: ["ssh-ed25519 PORTAL"])
    monkeypatch.setattr(start_stop, "get_user", lambda user: (1000, 1000))
    monkeypatch.setattr(start_stop, "is_exported", lambda ip_addr: False)
    monkeypatch.setattr(start_stop, "loop_devices", lambda disk: ["/dev/loop3"])
    # the disk of the experiment mounted (mount mocked) unless a test says
    monkeypatch.setattr(start_stop, "disk_mounted", lambda exp_id: True)
    # plenty of free space on the site host unless a test says
    monkeypatch.setattr(os, "statvfs", lambda path: os.statvfs_result(
        (4096, 4096, 1 << 40, 1 << 40, 1 << 40, 0, 0, 0, 0, 255)))
    # loop device nodes: regular files, the major and minor in them
    (tmp_path / "dev").mkdir()
    monkeypatch.setattr(start_stop, "DEV_DIR", str(tmp_path / "dev"))

    def mknod(path: str, mode: int, device: int) -> None:
        with open(path, "x") as node:
            node.write(f"{mode:o} {os.major(device)}:{os.minor(device)}\n")

    monkeypatch.setattr(os, "mknod", mknod)
    # cleanups unexport the three directories of a node unless a test says
    monkeypatch.setattr(start_stop, "exported_paths",
                        lambda ip_addr: set(start_stop.node_exports(ip_addr)))
    return tmp_path


@pytest.fixture(name="commands")
def fixture_commands(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Commands run, all successful. tar creates the Yocto home directory."""
    commands: list[list[str]] = []

    def run(argv: list[str]) -> int:
        commands.append(argv)
        if argv[0] == "tar":
            os.makedirs(os.path.join(argv[-1], "home", "root"))
        if argv[0] == "ssh-keygen":
            for key_type in start_stop.HOST_KEY_TYPES:
                for suffix in ("", ".pub"):
                    name = f"ssh_host_{key_type}_key{suffix}"
                    with open(os.path.join(argv[-1], "etc", "ssh", name), "w") as key:
                        key.write(f"{name} {len(commands)}\n")
        return 0

    monkeypatch.setattr(start_stop, "run", run)
    return commands


def config(mode: str = "overlay") -> start_stop.Config:
    """Configuration of the tests"""
    return start_stop.Config(ldap_url="ldap://ldap", rootfs_mode=mode)


def disk_commands(site: Path, exp: str = "42", size: str = "10G") -> list[list[str]]:
    """Creation and mount of the disk of an experiment, direct I/O"""
    mount_point = site / "images" / "experiments-rootfs" / exp
    disk = f"{mount_point}.img"
    return [
        ["truncate", "-s", size, disk],
        ["mkfs.ext4", "-q", "-F", "-E", "lazy_itable_init=1,lazy_journal_init=1", "-m", "0",
         disk],
        ["mount", "-o", "loop", disk, str(mount_point)],
        ["losetup", "--direct-io=on", "/dev/loop3"],
    ]


def test_node_rootfs_version(site: Path) -> None:
    """The tag of the node resolves to its version"""
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    assert start_stop.node_rootfs_version(IP_ROOTFS) == str(version)
    assert start_stop.node_rootfs_version(IP_YOCTO) is None


def test_node_rootfs_version_invalid(site: Path) -> None:
    """A link out of the deployed versions, or to an incomplete one"""
    link = site / "images" / IP_YOCTO / "rootfs"
    link.symlink_to(site / "users")
    with pytest.raises(ValueError, match="not a deployed"):
        start_stop.node_rootfs_version(IP_YOCTO)
    (site / "oci" / "open" / "debian-armhf" / VERSION / ".complete").unlink()
    with pytest.raises(ValueError, match="incomplete"):
        start_stop.node_rootfs_version(IP_ROOTFS)


def test_install_ssh_keys(site: Path) -> None:
    """Key pairs written, authorized keys appended to the ones of the image"""
    root = site / "root"
    (root / "root" / ".ssh").mkdir(parents=True)
    (root / "root" / ".ssh" / "authorized_keys").write_text("image key\n")
    start_stop.install_ssh_keys(str(root), "root/.ssh", {"id_rsa": b"private\n"}, b"keys\n")
    assert (root / "root" / ".ssh" / "id_rsa").read_text() == "private\n"
    assert (root / "root" / ".ssh" / "id_rsa").stat().st_mode & 0o777 == 0o600
    assert (root / "root" / ".ssh" / "authorized_keys").read_text() == "image key\nkeys\n"


def test_install_ssh_keys_creates_directories(site: Path) -> None:
    """Missing ssh directory created"""
    root = site / "root"
    root.mkdir()
    start_stop.install_ssh_keys(str(root), "home/root/.ssh", {}, b"keys\n")
    assert (root / "home" / "root" / ".ssh").stat().st_mode & 0o777 == 0o700
    assert (root / "home" / "root" / ".ssh" / "authorized_keys").read_text() == "keys\n"


@pytest.mark.parametrize("link", ["root", "root/.ssh", "root/.ssh/authorized_keys"])
def test_install_ssh_keys_symlinks(site: Path, link: str) -> None:
    """A symbolic link of the image never makes the keys written out of it"""
    root = site / "root"
    outside = site / "outside"
    outside.mkdir()
    (outside / "authorized_keys").write_text("outside\n")
    # the directories up to the link
    (root / link).parent.mkdir(parents=True)
    (root / link).symlink_to(outside if link != "root/.ssh/authorized_keys"
                             else outside / "authorized_keys")
    with pytest.raises(OSError):
        start_stop.install_ssh_keys(str(root), "root/.ssh", {}, b"keys\n")
    assert (outside / "authorized_keys").read_text() == "outside\n"
    assert sorted(os.listdir(outside)) == ["authorized_keys"]


@pytest.mark.parametrize("link", [".ssh", ".ssh/id_rsa"])
def test_read_user_keys_symlinks(site: Path, link: str) -> None:
    """A symbolic link of the user directory is never read"""
    secret = site / "secret"
    secret.mkdir()
    (secret / "id_rsa").write_text("secret\n")
    path = site / "users" / "alice" / link
    if path.is_dir():
        for child in path.iterdir():
            child.unlink()
        path.rmdir()
    else:
        path.unlink()
    path.symlink_to(secret if link == ".ssh" else secret / "id_rsa")
    with pytest.raises(OSError):
        start_stop.read_user_keys("alice")


def test_start_overlay(site: Path, commands: list[list[str]]) -> None:
    """Overlay on the deployed version for the root filesystem node, the
    Yocto image for the other one"""
    ret = start_stop.start("/images/yocto.tar.gz", "alice", "42_0",
                           [IP_ROOTFS, IP_YOCTO], config())
    assert ret == 0
    images = site / "images"
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    node_exp = images / "experiments-rootfs" / "42" / "42_0" / IP_ROOTFS
    yocto = images / "experiments" / "42_0"
    fsid = start_stop.export_fsid("42_0", IP_ROOTFS)
    assert commands == [
        ["tar", "xf", "/images/yocto.tar.gz", "-C", str(yocto)],
        *disk_commands(site),
        ["mount", "-t", "overlay", "overlay", "-o",
         f"lowerdir={version},upperdir={node_exp}/upper,workdir={node_exp}/work,"
         "index=on,nfs_export=on,metacopy=off", str(images / IP_ROOTFS / "image")],
        ["mount", "--bind", str(site / "users" / "alice" / "shared"),
         str(images / IP_ROOTFS / "shared")],
        ["exportfs", "-o", f"rw,no_root_squash,sync,no_subtree_check,fsid={fsid}",
         f"{IP_ROOTFS}:{images / IP_ROOTFS / 'image'}"],
        ["exportfs", "-o", "ro,no_root_squash,sync,no_subtree_check",
         f"{IP_ROOTFS}:{images / IP_ROOTFS / 'conf'}"],
        ["exportfs", "-o", "rw,all_squash,anonuid=1000,anongid=1000,sync,no_subtree_check",
         f"{IP_ROOTFS}:{images / IP_ROOTFS / 'shared'}"],
        ["mount", "--bind", str(yocto), str(images / IP_YOCTO / "image")],
        ["mount", "--bind", str(site / "users" / "alice" / "shared"),
         str(images / IP_YOCTO / "shared")],
        ["exportfs", "-o", "rw,no_root_squash,sync,no_subtree_check",
         f"{IP_YOCTO}:{images / IP_YOCTO / 'image'}"],
        ["exportfs", "-o", "ro,no_root_squash,sync,no_subtree_check",
         f"{IP_YOCTO}:{images / IP_YOCTO / 'conf'}"],
        ["exportfs", "-o", "rw,all_squash,anonuid=1000,anongid=1000,sync,no_subtree_check",
         f"{IP_YOCTO}:{images / IP_YOCTO / 'shared'}"],
    ]
    # the mount is mocked: keys written in the mount point
    keys = (images / IP_ROOTFS / "image" / "root" / ".ssh" / "authorized_keys").read_text()
    assert "ssh-ed25519 ADMIN" in keys
    assert "ssh-rsa FRONTEND" in keys
    assert "ssh-ed25519 PORTAL" in keys
    assert (yocto / "home" / "root" / ".ssh" / "authorized_keys").read_text() == keys
    assert (images / IP_ROOTFS / "image" / "root" / ".ssh" / "id_rsa").read_text() == "private\n"


def test_start_copy(site: Path, commands: list[list[str]]) -> None:
    """Full copy of the deployed version, no Yocto image"""
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config("copy")) == 0
    images = site / "images"
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    copy = images / "experiments-rootfs" / "42" / "42_0" / IP_ROOTFS / "root"
    assert commands[:6] == [
        *disk_commands(site),
        ["cp", "-a", "--reflink=auto", str(version), str(copy)],
        ["mount", "--bind", str(copy), str(images / IP_ROOTFS / "image")],
    ]
    assert commands[7] == ["exportfs", "-o", "rw,no_root_squash,sync,no_subtree_check",
                           f"{IP_ROOTFS}:{images / IP_ROOTFS / 'image'}"]


def test_start_ldap_error(site: Path, commands: list[list[str]],
                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The nodes are setup without the portal keys, the start fails"""
    def ldap_error(url: str, user: str) -> list[str]:
        raise LookupError(user)

    monkeypatch.setattr(start_stop, "ldap_user_public_keys", ldap_error)
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config()) == 1
    assert len(commands) == 9


def test_start_mount_error(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A node whose root filesystem can't be mounted is not exported"""
    commands: list[list[str]] = []

    def run(argv: list[str]) -> int:
        commands.append(argv)
        return 32 if argv[:2] == ["mount", "-t"] else 0

    monkeypatch.setattr(start_stop, "run", run)
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config()) == 1
    assert commands[:4] == disk_commands(site)
    assert [argv[0] for argv in commands[4:]] == ["mount"]


def test_stop(site: Path, commands: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    """Unexport, unmount, remove the root filesystems of the experiment"""
    images = site / "images"
    (images / "experiments" / "42_0").mkdir(parents=True)
    (images / "experiments-rootfs" / "42" / "42_0" / IP_ROOTFS / "upper").mkdir(parents=True)
    (images / "experiments-rootfs" / "42.img").write_text("disk")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 1)
    assert start_stop.stop("42_0", [IP_ROOTFS]) == 0
    # overlays unmounted and unexported, then the disk unmounted, then its
    # file deleted
    assert commands == [
        ["exportfs", "-u", f"{IP_ROOTFS}:{images / IP_ROOTFS / 'image'}"],
        ["exportfs", "-u", f"{IP_ROOTFS}:{images / IP_ROOTFS / 'conf'}"],
        ["exportfs", "-u", f"{IP_ROOTFS}:{images / IP_ROOTFS / 'shared'}"],
        ["umount", "-l", str(images / IP_ROOTFS / "shared")],
        ["umount", "-l", str(images / IP_ROOTFS / "image")],
        ["umount", str(images / "experiments-rootfs" / "42")],
    ]
    assert not (images / "experiments" / "42_0").exists()
    assert not (images / "experiments-rootfs" / "42").exists()
    assert not (images / "experiments-rootfs" / "42.img").exists()


def test_start_idle_node(site: Path, commands: list[list[str]],
                         monkeypatch: pytest.MonkeyPatch) -> None:
    """The idle root filesystem is left, the node gets its experiment root
    filesystem and an empty Docker disk"""
    images = site / "images"
    idle_dir = images / "experiments-rootfs" / "idle" / IP_IDLE
    (idle_dir / "upper").mkdir(parents=True)
    (site / "nbd" / f"{IP_IDLE}.img").write_text("previous experiment")
    monkeypatch.setattr(start_stop, "is_exported", lambda ip_addr: ip_addr == IP_IDLE)
    assert start_stop.start("unused", "alice", "42_0", [IP_IDLE], config()) == 0
    assert not idle_dir.exists()
    assert not (site / "nbd" / f"{IP_IDLE}.img").exists()
    assert commands[:4] == disk_commands(site)
    assert commands[4:7] == [
        ["exportfs", "-u", f"{IP_IDLE}:{images / IP_IDLE / 'image'}"],
        ["exportfs", "-u", f"{IP_IDLE}:{images / IP_IDLE / 'conf'}"],
        ["exportfs", "-u", f"{IP_IDLE}:{images / IP_IDLE / 'shared'}"],
    ]
    assert ["truncate", "-s", "16G", str(site / "nbd" / f"{IP_IDLE}.img")] in commands
    node_exp = images / "experiments-rootfs" / "42" / "42_0" / IP_IDLE
    assert any(argv[:4] == ["mount", "-t", "overlay", "overlay"]
               and f"upperdir={node_exp}/upper" in argv[5] for argv in commands)


def test_start_no_docker_disk(site: Path, commands: list[list[str]]) -> None:
    """Only the nodes with the marker get a Docker disk"""
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config()) == 0
    assert not any(argv[0] == "truncate" and "nbd" in argv[-1] for argv in commands)


def test_stop_idle_node(site: Path, commands: list[list[str]],
                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Back to the idle root filesystem, with the admin keys only, Docker
    disk removed"""
    images = site / "images"
    (images / "experiments-rootfs" / "42" / "42_0" / IP_IDLE / "upper").mkdir(parents=True)
    (site / "nbd" / f"{IP_IDLE}.img").write_text("disk")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    fsid = "00000000-0000-4000-8000-000000000001"
    monkeypatch.setattr(start_stop, "idle_fsid", lambda: fsid)
    assert start_stop.stop("42_0", [IP_IDLE], config()) == 0
    assert not (site / "nbd" / f"{IP_IDLE}.img").exists()
    assert not (images / "experiments-rootfs" / "42").exists()
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    idle_dir = images / "experiments-rootfs" / "idle" / IP_IDLE
    assert commands[-3:] == [
        ["mount", "-t", "overlay", "overlay", "-o",
         f"lowerdir={version},upperdir={idle_dir}/upper,workdir={idle_dir}/work,"
         "index=on,nfs_export=on,metacopy=off", str(images / IP_IDLE / "image")],
        ["exportfs", "-o", f"rw,no_root_squash,sync,no_subtree_check,fsid={fsid}",
         f"{IP_IDLE}:{images / IP_IDLE / 'image'}"],
        ["exportfs", "-o", "ro,no_root_squash,sync,no_subtree_check",
         f"{IP_IDLE}:{images / IP_IDLE / 'conf'}"],
    ]
    keys = (images / IP_IDLE / "image" / "root" / ".ssh" / "authorized_keys").read_text()
    assert "ssh-ed25519 ADMIN" in keys
    assert "PORTAL" not in keys and "FRONTEND" not in keys


def test_stop_not_idle(site: Path, commands: list[list[str]]) -> None:
    """The other nodes get no idle root filesystem"""
    assert start_stop.stop("42_0", [IP_ROOTFS]) == 0
    assert not any(argv[0] == "mount" for argv in commands)


def test_idle(site: Path, commands: list[list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    """Idle setup of the idle nodes not set up yet, error for the others"""
    assert start_stop.idle_nodes() == [IP_IDLE]
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert [argv[0] for argv in commands] == ["mount", "exportfs", "exportfs"]
    assert start_stop.idle([IP_ROOTFS], config()) == 1


def test_idle_already_set_up(site: Path, commands: list[list[str]],
                             monkeypatch: pytest.MonkeyPatch) -> None:
    """A node in an experiment (or already idle) is left unchanged"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 1)
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert not commands


def test_config_docker_disk_size() -> None:
    """The size is passed to truncate: checked"""
    with pytest.raises(ValueError, match="docker disk size"):
        start_stop.Config(ldap_url="ldap://ldap", rootfs_mode="overlay",
                          docker_disk_size="16G; rm -rf /")


def test_host_keys_stable(site: Path, commands: list[list[str]],
                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The host keys of a node are generated once, then installed in each of
    its root filesystems: idle and experiments"""
    images = site / "images"
    keys_dir = images / IP_IDLE / "ssh-host-keys"
    shutil.rmtree(keys_dir)
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    key = (keys_dir / "ssh_host_ed25519_key").read_text()
    assert keys_dir.stat().st_mode & 0o777 == 0o700
    installed = images / IP_IDLE / "image" / "etc" / "ssh" / "ssh_host_ed25519_key"
    assert installed.read_text() == key
    assert installed.stat().st_mode & 0o777 == 0o600
    installed.unlink()
    assert start_stop.start("unused", "alice", "42_0", [IP_IDLE], config()) == 0
    assert installed.read_text() == key
    assert [argv[0] for argv in commands].count("ssh-keygen") == 1
    assert not (keys_dir / "new").exists()


def test_host_keys_symlink(site: Path, commands: list[list[str]]) -> None:
    """A link of the image never makes the host keys written out of it"""
    root = site / "root"
    outside = site / "outside"
    outside.mkdir()
    (root / "etc").mkdir(parents=True)
    (root / "etc" / "ssh").symlink_to(outside)
    with pytest.raises(OSError):
        start_stop.install_host_keys(str(root), start_stop.node_host_keys(IP_ROOTFS))
    assert not os.listdir(outside)


def test_mount_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bind mounts and stacked mounts are counted, escaped paths decoded"""
    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text(
        "36 25 0:32 / /iotlab/images/10.0.118.7/image rw - overlay overlay rw\n"
        "40 25 253:0 /iotlab/data/users/u/shared /iotlab/images/10.0.118.7/shared rw - ext4 /dev/sda rw\n"
        "41 40 253:0 /iotlab/data/users/u/shared /iotlab/images/10.0.118.7/shared rw - ext4 /dev/sda rw\n"
        "42 25 253:0 / /mnt/with\\040space rw - ext4 /dev/sda rw\n")
    monkeypatch.setattr(start_stop, "MOUNTINFO_PATH", str(mountinfo))
    assert start_stop.mount_count("/iotlab/images/10.0.118.7/shared") == 2
    assert start_stop.mount_count("/iotlab/images/10.0.118.7/image/") == 1
    assert start_stop.mount_count("/mnt/with space") == 1
    assert not start_stop.is_mounted("/iotlab/images/10.0.118.7/conf")


def test_stop_stacked_shared_mounts(site: Path, commands: list[list[str]],
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """The stacked shared mounts of previous experiments are all unmounted"""
    images = site / "images"
    counts = {str(images / IP_ROOTFS / "shared"): 3, str(images / IP_ROOTFS / "image"): 1}
    monkeypatch.setattr(start_stop, "mount_count", lambda path: counts.get(path, 0))
    assert start_stop.stop("42_0", [IP_ROOTFS]) == 0
    umounts = [argv[-1] for argv in commands if argv[0] == "umount"]
    assert umounts == [str(images / IP_ROOTFS / "shared")] * 3 + [str(images / IP_ROOTFS / "image")]


def test_start_leaves_idle_without_shared(site: Path, commands: list[list[str]],
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """An idle node has no shared directory exported: not unexported, the
    start succeeds"""
    images = site / "images"
    monkeypatch.setattr(start_stop, "is_exported", lambda ip_addr: True)
    monkeypatch.setattr(start_stop, "exported_paths", lambda ip_addr: {
        str(images / IP_IDLE / "image"), str(images / IP_IDLE / "conf")})

    def run(argv: list[str]) -> int:
        commands.append(argv)
        # exportfs fails on a directory that is not exported
        return 1 if argv[:2] == ["exportfs", "-u"] and argv[2].endswith("/shared") else 0

    monkeypatch.setattr(start_stop, "run", run)
    assert start_stop.start("unused", "alice", "42_0", [IP_IDLE], config()) == 0
    unexports = [argv[2] for argv in commands if argv[:2] == ["exportfs", "-u"]]
    assert unexports == [f"{IP_IDLE}:{images / IP_IDLE / 'image'}",
                         f"{IP_IDLE}:{images / IP_IDLE / 'conf'}"]


def journal(site: Path, ip_addr: str = IP_ROOTFS, rootfs: bool = True) -> Path:
    """Journal of a node in its root filesystem, log directory of the
    experiment of the user (created by the site manager). With rootfs, the
    node booted a root filesystem image in the experiment 42_0."""
    images = site / "images"
    if rootfs:
        (images / "experiments-rootfs" / "42" / "42_0" / ip_addr / "upper").mkdir(parents=True)
    (images / ip_addr / "conf" / "hostname").write_text("jetson-nano-1\n")
    machine = images / ip_addr / "image" / "var" / "log" / "journal" / "abcd"
    machine.mkdir(parents=True)
    (machine / "system@0001-0002.journal").write_bytes(b"archived")
    (machine / "system.journal").write_bytes(b"active")
    (machine / "user-1000.journal").write_bytes(b"user")
    (machine / "notes.txt").write_bytes(b"not a journal")
    log_dir = site / "users" / "alice" / ".senslab" / "42" / "log"
    log_dir.mkdir(parents=True)
    # ~/.iot-lab, the link of home_users_sync
    (site / "users" / "alice" / ".iot-lab").symlink_to(".senslab")
    return log_dir


def test_stop_copies_journal(site: Path, commands: list[list[str]]) -> None:
    """The journal files are copied before the cleanup"""
    log_dir = journal(site)
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    copy = log_dir.parent / "journal" / "jetson-nano-1" / "abcd"
    assert sorted(path.name for path in copy.iterdir()) == [
        "system.journal", "system@0001-0002.journal", "user-1000.journal"]
    assert (copy / "system.journal").read_bytes() == b"active"


def test_stop_journal_size_cap(site: Path, commands: list[list[str]],
                               monkeypatch: pytest.MonkeyPatch) -> None:
    """The archived journals first, the copy is cut at the cap"""
    log_dir = journal(site)
    monkeypatch.setattr(start_stop, "JOURNAL_MAX_BYTES", 10)
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    copy = log_dir.parent / "journal" / "jetson-nano-1" / "abcd"
    assert (copy / "system@0001-0002.journal").read_bytes() == b"archived"
    assert (copy / "system.journal").read_bytes() == b"ac"
    assert not (copy / "user-1000.journal").exists()


@pytest.mark.parametrize("link", ["journal", "machine", "file", "log_dir"])
def test_stop_journal_symlinks(site: Path, commands: list[list[str]], tmp_path: Path,
                               link: str) -> None:
    """No symbolic link followed, in the root filesystem of the node or in
    the home of the user: the stop goes on"""
    log_dir = journal(site)
    secret = tmp_path / "secret"
    (secret / "abcd").mkdir(parents=True)
    (secret / "abcd" / "x.journal").write_text("secret")
    journal_dir = site / "images" / IP_ROOTFS / "image" / "var" / "log" / "journal"
    if link == "journal":
        shutil.rmtree(journal_dir)
        journal_dir.symlink_to(secret)
    elif link == "machine":
        shutil.rmtree(journal_dir / "abcd")
        (journal_dir / "abcd").symlink_to(secret / "abcd")
    elif link == "file":
        (journal_dir / "abcd" / "system.journal").unlink()
        (journal_dir / "abcd" / "system.journal").symlink_to(secret / "abcd" / "x.journal")
    else:
        shutil.rmtree(log_dir)
        log_dir.symlink_to(secret)
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    assert ["exportfs", "-u", f"{IP_ROOTFS}:{site / 'images' / IP_ROOTFS / 'image'}"] in commands
    copied = [path.read_text() for path in (site / "users").rglob("*.journal")
              if path.is_file() and not path.is_symlink()]
    assert "secret" not in copied
    assert sorted(path.name for path in secret.rglob("*")) == ["abcd", "x.journal"]


def test_stop_journal_yocto_node(site: Path, commands: list[list[str]]) -> None:
    """No journal copy for the nodes booting the Yocto image"""
    log_dir = journal(site, IP_YOCTO, rootfs=False)
    assert start_stop.stop("42_0", [IP_YOCTO], user="alice") == 0
    assert list(log_dir.iterdir()) == []


def test_stop_without_journal(site: Path, commands: list[list[str]]) -> None:
    """A node without journal (volatile) is stopped as usual"""
    log_dir = journal(site)
    shutil.rmtree(site / "images" / IP_ROOTFS / "image" / "var")
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    assert list(log_dir.iterdir()) == []


def exported_fsid(commands: list[list[str]]) -> str:
    """NFS filesystem id of the root filesystem export of the commands"""
    (options,) = [argv[2] for argv in commands
                  if argv[:2] == ["exportfs", "-o"] and argv[-1].endswith("/image")]
    return options.split("fsid=")[1]


def test_idle_saves_state(site: Path, commands: list[list[str]],
                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The NFS filesystem id and the lower layer of an idle root filesystem
    are saved next to it"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    idle_dir = site / "images" / "experiments-rootfs" / "idle" / IP_IDLE
    assert (idle_dir / "fsid").read_text().strip() == exported_fsid(commands)
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    assert (idle_dir / "lower").read_text().strip() == str(version)


def test_idle_resumed_after_nfs_restart(site: Path, commands: list[list[str]],
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """After a restart of the nfs container (nothing mounted or exported),
    the idle root filesystem is mounted and exported again unchanged: same
    upper layer, same NFS filesystem id, no new keys"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    fsid = exported_fsid(commands)
    idle_dir = site / "images" / "experiments-rootfs" / "idle" / IP_IDLE
    (idle_dir / "upper" / "written-by-the-node").write_text("kept")
    commands.clear()

    assert start_stop.idle([IP_IDLE], config()) == 0
    assert (idle_dir / "upper" / "written-by-the-node").read_text() == "kept"
    assert exported_fsid(commands) == fsid
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    assert commands[0] == [
        "mount", "-t", "overlay", "overlay", "-o",
        f"lowerdir={version},upperdir={idle_dir}/upper,workdir={idle_dir}/work,"
        "index=on,nfs_export=on,metacopy=off", str(site / "images" / IP_IDLE / "image")]
    assert [argv[0] for argv in commands] == ["mount", "exportfs", "exportfs"]


def test_idle_resume_keeps_lower_layer(site: Path, commands: list[list[str]],
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """A version deployed meanwhile is not used for the running node: its
    overlay keeps the version it was built on"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    rootfs = site / "oci" / "open" / "debian-armhf"
    new_version = rootfs / "ba9876543210"
    new_version.mkdir()
    (new_version / ".complete").write_text("image\n")
    (rootfs / "1.0").unlink()
    (rootfs / "1.0").symlink_to("ba9876543210")
    commands.clear()
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert f"lowerdir={rootfs / VERSION}," in commands[0][5]


@pytest.mark.parametrize("damage", ["fsid", "lower", "version", "upper", "mount"])
def test_idle_rebuilt_without_state(site: Path, commands: list[list[str]],
                                    monkeypatch: pytest.MonkeyPatch, damage: str) -> None:
    """No valid state to resume (lost file, removed version, failed mount):
    a new idle root filesystem with a new NFS filesystem id"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    fsid = exported_fsid(commands)
    idle_dir = site / "images" / "experiments-rootfs" / "idle" / IP_IDLE
    (idle_dir / "upper" / "written-by-the-node").write_text("lost")
    if damage == "fsid":
        (idle_dir / "fsid").write_text("not-a-uuid\n")
    elif damage == "lower":
        (idle_dir / "lower").unlink()
    elif damage == "version":
        (site / "oci" / "open" / "debian-armhf" / VERSION / ".complete").unlink()
        (site / "oci" / "open" / "debian-armhf" / "fedcba987654").mkdir()
        (site / "oci" / "open" / "debian-armhf" / "fedcba987654" / ".complete").write_text("")
        (site / "oci" / "open" / "debian-armhf" / "1.0").unlink()
        (site / "oci" / "open" / "debian-armhf" / "1.0").symlink_to("fedcba987654")
    elif damage == "upper":
        shutil.rmtree(idle_dir / "upper")
    commands.clear()
    if damage == "mount":
        mounts: list[list[str]] = []

        def run(argv: list[str]) -> int:
            commands.append(argv)
            if argv[0] == "mount":
                mounts.append(argv)
                return 1 if len(mounts) == 1 else 0
            return 0

        monkeypatch.setattr(start_stop, "run", run)
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert exported_fsid(commands) != fsid
    assert not (idle_dir / "upper" / "written-by-the-node").exists()


def test_stop_new_idle_fsid(site: Path, commands: list[list[str]],
                            monkeypatch: pytest.MonkeyPatch) -> None:
    """At the end of an experiment the idle root filesystem is a new one,
    with a new NFS filesystem id, not resumed"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    fsid = exported_fsid(commands)
    commands.clear()
    assert start_stop.stop("42_0", [IP_IDLE], config()) == 0
    assert exported_fsid(commands) != fsid


def boot_state(site: Path, ip_addr: str = IP_IDLE) -> Path:
    """Boot state file of a node on the TFTP server"""
    return site / "tftpd-state" / f"{ip_addr}.cfg"


def test_idle_boot_unrestricted(site: Path, commands: list[list[str]],
                                monkeypatch: pytest.MonkeyPatch) -> None:
    """An idle root filesystem (new or mounted again) boots without the
    restrictions of the experiments"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert boot_state(site).read_text() == 'set iotlab_restrict=""\n'
    boot_state(site).unlink()
    assert start_stop.idle([IP_IDLE], config()) == 0       # resumed
    assert boot_state(site).exists()


def test_start_boot_restricted(site: Path, commands: list[list[str]],
                               monkeypatch: pytest.MonkeyPatch) -> None:
    """The boot of an experiment is restricted, the stop lifts it again"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert start_stop.start("unused", "alice", "42_0", [IP_IDLE], config()) == 0
    assert not boot_state(site).exists()
    assert start_stop.stop("42_0", [IP_IDLE], config()) == 0
    assert boot_state(site).exists()


def test_boot_state_directory_missing(site: Path, commands: list[list[str]],
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the state directory (nfs container not updated) the idle
    setup and the start still succeed, the nodes boot restricted"""
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 0)
    shutil.rmtree(site / "tftpd-state")
    assert start_stop.idle([IP_IDLE], config()) == 0
    assert start_stop.start("unused", "alice", "42_0", [IP_IDLE], config()) == 0


USER_VERSION = "fedcba987654"


@pytest.fixture(name="user_image")
def fixture_user_image(site: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An image of alice for debian-armhf, on the base version of the
    deployed version"""
    user_images = site / "user-images"
    monkeypatch.setattr(start_stop, "USER_IMAGES_DIR", str(user_images))
    (site / "oci" / "open" / "debian-armhf" / VERSION / ".base-version").write_text("1.2.0\n")
    image = user_images / "alice" / "42" / "debian-armhf" / USER_VERSION
    (image / "root").mkdir(parents=True)
    (image / ".complete").write_text("docker.io/alice/image:1 sha256:fedcba\n")
    (image / ".base-version").write_text("1.2.0\n")
    return image


def test_start_user_image(site: Path, user_image: Path, commands: list[list[str]]) -> None:
    """The user image is the lower layer of the node, no Yocto image"""
    ret = start_stop.start(str(user_image), "alice", "42_0", [IP_ROOTFS], config())
    assert ret == 0
    node_exp = site / "images" / "experiments-rootfs" / "42" / "42_0" / IP_ROOTFS
    assert commands[:4] == disk_commands(site)
    assert commands[4] == [
        "mount", "-t", "overlay", "overlay", "-o",
        f"lowerdir={user_image},upperdir={node_exp}/upper,workdir={node_exp}/work,"
        "index=on,nfs_export=on,metacopy=off", str(site / "images" / IP_ROOTFS / "image")]
    assert not any(argv[0] == "tar" for argv in commands)


def test_start_user_image_default_image(site: Path, user_image: Path,
                                        commands: list[list[str]]) -> None:
    """A node of another base version boots its deployed version; a node
    without a deployed version is not set up (no Yocto image)"""
    (site / "oci" / "open" / "debian-armhf" / VERSION / ".base-version").write_text("1.3.0\n")
    ret = start_stop.start(str(user_image), "alice", "42_0", [IP_ROOTFS, IP_YOCTO], config())
    assert ret == 1
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    assert not any(argv[0] == "tar" for argv in commands)
    assert f"lowerdir={version}," in commands[4][5]
    assert not any(IP_YOCTO in " ".join(argv) for argv in commands)


def test_start_user_image_default_image_user_log(site: Path, user_image: Path,
                                                 commands: list[list[str]]) -> None:
    """Why the deployed version (the IoT-LAB OCI image of the site) is
    booted, in the user image log of the user"""
    (site / "oci" / "open" / "debian-armhf" / VERSION / ".base-version").write_text("1.3.0\n")
    conf = site / "images" / IP_ROOTFS / "conf"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "name").write_text("a8-12\n")
    home = site / "users" / "alice"
    log_dir = home / ".senslab" / "42" / "log"
    log_dir.mkdir(parents=True)
    (home / ".iot-lab").symlink_to(".senslab")
    (log_dir / "user-image.log").write_text("pulled by the site manager\n")
    assert start_stop.start(str(user_image), "alice", "42_0", [IP_ROOTFS], config()) == 0
    lines = (log_dir / "user-image.log").read_text().splitlines()
    assert lines[0] == "pulled by the site manager"
    assert lines[1].endswith(" a8-12: IoT-LAB OCI image: image built on base version 1.2.0, "
                             "the node boots the kernel of base version 1.3.0")


def test_start_user_image_log_link_not_followed(site: Path, user_image: Path,
                                                commands: list[list[str]]) -> None:
    """The log directory replaced by a link of the user: nothing written
    through it, the experiment starts"""
    (site / "oci" / "open" / "debian-armhf" / VERSION / ".base-version").write_text("1.3.0\n")
    home = site / "users" / "alice"
    (home / ".senslab" / "42").mkdir(parents=True)
    elsewhere = site / "elsewhere"
    elsewhere.mkdir()
    (home / ".senslab" / "42" / "log").symlink_to(elsewhere)
    (home / ".iot-lab").symlink_to(".senslab")
    assert start_stop.start(str(user_image), "alice", "42_0", [IP_ROOTFS], config()) == 0
    assert not list(elsewhere.iterdir())


def test_user_image_dir(site: Path, user_image: Path) -> None:
    """Only complete images of the user, not through links"""
    assert start_stop.user_image_dir(str(user_image), "alice", "42_0") == str(user_image)
    with pytest.raises(ValueError, match="not an image of other"):
        start_stop.user_image_dir(str(user_image), "other", "42_0")
    with pytest.raises(ValueError, match="not an image of alice for 43"):
        start_stop.user_image_dir(str(user_image), "alice", "43_0")
    link = site / "user-images" / "other" / "42" / "debian-armhf" / USER_VERSION
    link.parent.mkdir(parents=True)
    link.symlink_to(user_image)
    with pytest.raises(ValueError, match="not an image of other"):
        start_stop.user_image_dir(str(link), "other", "42_0")
    (user_image / ".complete").unlink()
    with pytest.raises(ValueError, match="incomplete"):
        start_stop.user_image_dir(str(user_image), "alice", "42_0")


def test_check_user_image(site: Path, user_image: Path) -> None:
    """Same flavour and base version as the deployed version of the node"""
    version = site / "oci" / "open" / "debian-armhf" / VERSION
    start_stop.check_user_image(str(user_image), str(version))
    (version / ".base-version").unlink()
    with pytest.raises(ValueError, match="base version None"):
        start_stop.check_user_image(str(user_image), str(version))
    other = site / "user-images" / "alice" / "42" / "jetson-orin" / USER_VERSION
    other.mkdir(parents=True)
    with pytest.raises(ValueError, match="image for jetson-orin"):
        start_stop.check_user_image(str(other), str(version))


def test_stop_removes_user_image(site: Path, user_image: Path, commands: list[list[str]]) -> None:
    """The user image of the experiment is removed with its directories"""
    (user_image.parent / ".lock").write_text("")
    assert start_stop.start(str(user_image), "alice", "42_0", [IP_ROOTFS], config()) == 0
    ret = start_stop.stop("42_0", [IP_ROOTFS], config(), user="alice",
                          image_path=str(user_image))
    assert ret == 0
    assert not (site / "user-images" / "alice" / "42").exists()
    assert (site / "user-images" / "alice").is_dir()


def test_stop_keeps_other_images(site: Path, user_image: Path, commands: list[list[str]]) -> None:
    """An image of another experiment is never removed"""
    ret = start_stop.stop("43_0", [IP_ROOTFS], config(), user="alice",
                          image_path=str(user_image))
    assert ret == 1
    assert user_image.is_dir()


def test_stop_journal_iot_lab_link_elsewhere(site: Path, commands: list[list[str]]) -> None:
    """~/.iot-lab changed by the user to point elsewhere: not followed, no
    copy, the stop goes on"""
    log_dir = journal(site)
    link = site / "users" / "alice" / ".iot-lab"
    link.unlink()
    elsewhere = site / "elsewhere" / "42" / "log"
    elsewhere.mkdir(parents=True)
    link.symlink_to(site / "elsewhere")
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    assert not (site / "elsewhere" / "42" / "journal").exists()
    assert not (log_dir.parent / "journal").exists()


def test_stop_journal_iot_lab_directory(site: Path, commands: list[list[str]]) -> None:
    """~/.iot-lab a real directory (no cron link): the journal goes there"""
    journal(site)
    home = site / "users" / "alice"
    (home / ".iot-lab").unlink()
    (home / ".iot-lab" / "42" / "log").mkdir(parents=True)
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    assert (home / ".iot-lab" / "42" / "journal" / "jetson-nano-1" / "abcd").is_dir()


def test_stop_journal_named_in_the_experiment(site: Path, commands: list[list[str]]) -> None:
    """journal/<name>: conf/name (a8-12 for node-a8-12), shared journal/"""
    log_dir = journal(site)
    (site / "images" / IP_ROOTFS / "conf" / "name").write_text("a8-12\n")
    (log_dir.parent / "journal").mkdir()
    assert start_stop.stop("42_0", [IP_ROOTFS], user="alice") == 0
    assert (log_dir.parent / "journal" / "a8-12" / "abcd" / "system.journal").exists()
    assert not (log_dir.parent / "journal" / "jetson-nano-1").exists()


def test_node_name_invalid(site: Path) -> None:
    """A node name that isn't a host name is refused"""
    conf = site / "images" / IP_ROOTFS / "conf"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "name").write_text("../etc\n")
    with pytest.raises(ValueError):
        start_stop.node_name(IP_ROOTFS)


def known_hosts(site: Path) -> str:
    return (site / "shell" / "known_hosts").read_text()


def set_shell_key(site: Path) -> None:
    (site / "shell_authorized_key").write_text('from="172.16.15.198" ssh-ed25519 SHELL\n')
    for number, ip_addr in enumerate((IP_ROOTFS, IP_YOCTO), start=1):
        conf = site / "images" / ip_addr / "conf"
        conf.mkdir(exist_ok=True)
        (conf / "hostname").write_text(f"node-a8-{number}\n")
        (conf / "name").write_text(f"a8-{number}\n")


def test_shell_disabled(site: Path, commands: list[list[str]]) -> None:
    """Without the key file: no key and no known_hosts"""
    assert start_stop.start("/image.tar", "alice", "42_0", [IP_ROOTFS], config()) == 0

    keys = (site / "images" / IP_ROOTFS / "image" / "root" / ".ssh" / "authorized_keys")
    assert "Web shell" not in keys.read_text()
    assert not (site / "shell").exists()


def test_shell_start_stop(site: Path, commands: list[list[str]]) -> None:
    set_shell_key(site)
    host_key = start_stop.node_host_keys(IP_ROOTFS)["ssh_host_ed25519_key.pub"].decode()
    assert start_stop.start("/image.tar", "alice", "42_0", [IP_ROOTFS], config()) == 0

    keys = (site / "images" / IP_ROOTFS / "image" / "root" / ".ssh" / "authorized_keys")
    assert '# Web shell key:\nfrom="172.16.15.198" ssh-ed25519 SHELL\n' in keys.read_text()
    assert known_hosts(site) == f"node-a8-1 {host_key.strip()}\n"

    assert start_stop.stop("42_0", [IP_ROOTFS], config()) == 0
    assert known_hosts(site) == ""


def test_shell_yocto(site: Path, commands: list[list[str]]) -> None:
    """The host keys of a node booting the Yocto image are the keys of the user"""
    set_shell_key(site)
    assert start_stop.start("/image.tar", "alice", "42_0", [IP_YOCTO], config()) == 0
    assert known_hosts(site) == "node-a8-2 ssh-rsa FRONTEND\n"

    keys = site / "images" / "experiments" / "42_0" / "home" / "root" / ".ssh" / "authorized_keys"
    assert "# Web shell key:" in keys.read_text()

    assert start_stop.stop("42_0", [IP_YOCTO], config()) == 0
    assert known_hosts(site) == ""


def test_yocto_host_keys() -> None:
    keys = {"id_rsa": b"private", "id_rsa.pub": b"rsa", "id_ed25519.pub": b"ed25519"}
    assert start_stop.yocto_host_keys(keys) == [b"ed25519", b"rsa"]


def test_add_known_host_no_key(site: Path) -> None:
    set_shell_key(site)
    with pytest.raises(ValueError):
        start_stop.add_known_host(IP_ROOTFS, [])


def test_update_known_hosts_other_nodes(site: Path) -> None:
    start_stop.update_known_hosts(["node-a8-1"], ["node-a8-1 ssh-ed25519 ONE"])
    start_stop.update_known_hosts(["node-a8-2"], ["node-a8-2 ssh-ed25519 TWO"])
    start_stop.update_known_hosts(["node-a8-1"], ["node-a8-1 ssh-ed25519 NEW"])
    assert known_hosts(site) == ("node-a8-2 ssh-ed25519 TWO\n"
                                 "node-a8-1 ssh-ed25519 NEW\n")

    start_stop.update_known_hosts(["node-a8-2"], [])
    assert known_hosts(site) == "node-a8-1 ssh-ed25519 NEW\n"


@pytest.mark.parametrize("hostname, name, expected", [
    ("node-a8-1", "a8-1", ["node-a8-1"]),
    ("node-a8-1", "node-a8-1", ["node-a8-1"]),
    ("jetson-nano-1", "node-custom-7", ["jetson-nano-1", "node-custom-7"]),
])
def test_known_host_names(monkeypatch: pytest.MonkeyPatch, hostname: str, name: str,
                          expected: list[str]) -> None:
    monkeypatch.setattr(start_stop, "node_hostname", lambda ip_addr: hostname)
    monkeypatch.setattr(start_stop, "node_name", lambda ip_addr: name)
    assert start_stop.known_host_names("10.0.8.1") == expected


def test_shell_known_hosts_error(site: Path, commands: list[list[str]],
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """The experiment starts without its web shell"""
    set_shell_key(site)

    def failed(ip_addr: str, public_keys: list[bytes]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(start_stop, "add_known_host", failed)
    assert start_stop.start("/image.tar", "alice", "42_0", [IP_ROOTFS], config()) == 0


#
# Boot of the nodes with a boot configuration (boot.json): Yocto distro, OCI
# or user image per experiment
#

IP_A8 = "10.0.12.4"
IP_A8_2 = "10.0.12.5"
BOOT_CONFIG = ('{"target": "a8", "kernel": "uImage", "default": "yocto:walnascar", '
               '"yocto": ["walnascar", "dunfell"], "oci": true}')
BUILDS = {"walnascar": "a8.iotlab-image-open-a8-var-som-am35-20261203101738",
          "dunfell": "a8.iotlab-image-open-a8-var-som-am35-20220831115257"}
OCI_TFTP = f"oci/open/debian-armhf/{VERSION}/a8"


def yocto_tftp(distro: str) -> str:
    """TFTP link of a node booting the current build of a distro"""
    return f"yocto/{distro}/{BUILDS[distro]}"


@pytest.fixture(name="boot")
def fixture_boot(site: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Two A8 nodes with a boot configuration (Yocto walnascar by default,
    dunfell, OCI), the Yocto builds of the site (kernel, unpacked root
    rootfs/, the archive removed by the upload), the OCI kernel in the TFTP
    root, the log directory of the experiment of alice"""
    images = site / "images"
    tftpd = site / "tftpd"
    monkeypatch.setattr(start_stop, "YOCTO_DIR", str(images / "yocto"))
    monkeypatch.setattr(start_stop, "TFTP_DIR", str(tftpd))
    for distro, build in BUILDS.items():
        build_dir = images / "yocto" / distro / build
        (build_dir / "rootfs" / "home" / "root").mkdir(parents=True)
        (build_dir / "uImage").write_text("kernel\n")
        (build_dir / ".complete").write_text("")
        (images / "yocto" / distro / "a8").symlink_to(build)
    (tftpd / OCI_TFTP).mkdir(parents=True)
    (tftpd / OCI_TFTP / "uImage").write_text("kernel\n")
    for index, ip_addr in enumerate((IP_A8, IP_A8_2), start=4):
        for name in ("image", "conf", "shared"):
            (images / ip_addr / name).mkdir(parents=True)
        (images / ip_addr / "conf" / "name").write_text(f"a8-{index}\n")
        (images / ip_addr / "conf" / "hostname").write_text(f"node-a8-{index}\n")
        (images / ip_addr / "boot.json").write_text(BOOT_CONFIG)
        (images / ip_addr / "rootfs").symlink_to(site / "oci" / "open" / "debian-armhf" / "1.0")
        keys_dir = images / ip_addr / "ssh-host-keys"
        keys_dir.mkdir(mode=0o700)
        for key_type in start_stop.HOST_KEY_TYPES:
            for suffix in ("", ".pub"):
                (keys_dir / f"ssh_host_{key_type}_key{suffix}").write_text(f"{key_type}\n")
    log_dir = site / "users" / "alice" / ".senslab" / "42" / "log"
    log_dir.mkdir(parents=True)
    (site / "users" / "alice" / ".iot-lab").symlink_to(".senslab")
    return site


def user_log(site: Path) -> str:
    """User image log of the experiment 42 of alice"""
    path = site / "users" / "alice" / ".senslab" / "42" / "log" / "user-image.log"
    return path.read_text() if path.exists() else ""


def tftp_link(site: Path, ip_addr: str = IP_A8) -> str:
    """Target of the TFTP link of a node"""
    return os.readlink(site / "tftpd" / ip_addr)


def build_rootfs(site: Path, distro: str) -> Path:
    """Unpacked root of the current build of a distro"""
    return site / "images" / "yocto" / distro / BUILDS[distro] / "rootfs"


def overlays(commands: list[list[str]]) -> dict[str, str]:
    """Overlay options by mount point"""
    return {argv[-1]: argv[5] for argv in commands if argv[:3] == ["mount", "-t", "overlay"]}


def overlay_of(site: Path, lower: Path, exp_id: str, ip_addr: str) -> str:
    """Overlay options of the root of a node in an experiment"""
    upper = site / "images" / "experiments-rootfs" / exp_id.split("_")[0] / exp_id / ip_addr
    return start_stop.overlay_options(str(lower), str(upper / "upper"), str(upper / "work"))


def test_parse_choice(site: Path) -> None:
    """Image argument of start.py and stop.py"""
    assert start_stop.parse_choice("default") == start_stop.Choice("default", "")
    assert start_stop.parse_choice("yocto:dunfell") == start_stop.Choice("yocto", "dunfell")
    assert start_stop.parse_choice("oci") == start_stop.Choice("oci", "")
    # the Yocto archive of the site manager of today
    assert (start_stop.parse_choice("/iotlab/images/open_a8_images/x.tar.gz")
            == start_stop.Choice("default", ""))
    image = f"{start_stop.USER_IMAGES_DIR}/alice/42/debian-armhf/{USER_VERSION}"
    assert start_stop.parse_choice(image) == start_stop.Choice("user", image)
    for value in ("yocto:../x", "yocto:", "yocto:Dunfell", "yocto:a/b",
                  "oci:docker.io/alice/image:1", "docker.io/alice/image:1", "image.tar.gz"):
        with pytest.raises(ValueError):
            start_stop.parse_choice(value)


def test_read_boot_config(boot: Path) -> None:
    """None for a node without boot configuration, an invalid one refused"""
    assert start_stop.read_boot_config(IP_A8)["default"] == "yocto:walnascar"
    assert start_stop.read_boot_config(IP_ROOTFS) is None
    path = boot / "images" / IP_A8 / "boot.json"
    for content in ('{"target": "../a8", "kernel": "uImage", "default": "oci", "oci": true}',
                    '{"target": "a8", "kernel": "a/uImage", "default": "oci", "oci": true}',
                    '{"target": "a8", "kernel": "uImage", "default": "default"}',
                    '{"target": "a8", "kernel": "uImage", "default": "oci", "yocto": ["../x"]}',
                    "not json"):
        path.write_text(content)
        with pytest.raises(ValueError):
            start_stop.read_boot_config(IP_A8)


def test_start_default_yocto(boot: Path, commands: list[list[str]]) -> None:
    """The default of the node: the current walnascar build, its kernel, an
    overlay of the node on the root of the same build, exported like an OCI
    root (NFS filesystem id); no extraction, no shared tree"""
    assert start_stop.start("default", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    image = boot / "images" / IP_A8 / "image"
    assert overlays(commands) == {
        str(image): overlay_of(boot, build_rootfs(boot, "walnascar"), "42_0", IP_A8)}
    assert not any(argv[0] == "tar" or argv[:2] == ["mount", "--bind"]
                   and argv[-1] == str(image) for argv in commands)
    assert not (boot / "images" / "experiments" / "42_0").exists()
    fsid = start_stop.export_fsid("42_0", IP_A8)
    assert ["exportfs", "-o", f"rw,no_root_squash,sync,no_subtree_check,fsid={fsid}",
            f"{IP_A8}:{image}"] in commands
    # the Yocto ssh directory of the user keys, no node host keys
    assert (image / "home" / "root" / ".ssh" / "authorized_keys").is_file()
    assert (image / "home" / "root" / ".ssh" / "id_rsa").read_text() == "private\n"
    assert not (image / "etc" / "ssh").exists()
    assert not (build_rootfs(boot, "walnascar") / "home" / "root" / ".ssh").exists()
    assert user_log(boot) == ""


def test_start_yocto_copy_mode(boot: Path, commands: list[list[str]]) -> None:
    """rootfs_mode copy: a full copy of the root of the build, bind mounted"""
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config("copy")) == 0
    copy = boot / "images" / "experiments-rootfs" / "42" / "42_0" / IP_A8 / "root"
    image = boot / "images" / IP_A8 / "image"
    assert ["cp", "-a", "--reflink=auto", str(build_rootfs(boot, "dunfell")), str(copy)] in commands
    assert ["mount", "--bind", str(copy), str(image)] in commands
    assert ["exportfs", "-o", "rw,no_root_squash,sync,no_subtree_check",
            f"{IP_A8}:{image}"] in commands


def test_stop_removes_yocto_overlay(boot: Path, commands: list[list[str]],
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop unmounts the overlay of the node and removes its upper layer;
    the build is left as it is"""
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    commands.clear()
    image = str(boot / "images" / IP_A8 / "image")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 1 if path == image else 0)
    assert start_stop.stop("42_0", [IP_A8], config(), user="alice") == 0
    assert ["exportfs", "-u", f"{IP_A8}:{image}"] in commands
    assert ["umount", "-l", image] in commands
    assert not (boot / "images" / "experiments-rootfs" / "42").exists()
    assert build_rootfs(boot, "dunfell").is_dir()
    assert tftp_link(boot) == yocto_tftp("walnascar")


def test_start_old_archive_argument_is_default(boot: Path, commands: list[list[str]]) -> None:
    """The archive of the site manager of today is read as the default"""
    archive = "/iotlab/images/open_a8_images/iotlab-image-open-a8-var-som-am35.tar.gz"
    assert start_stop.start(archive, "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert not any(archive in argv for argv in commands)


def test_start_yocto_dunfell(boot: Path, commands: list[list[str]]) -> None:
    """Another offered distro"""
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("dunfell")
    assert list(overlays(commands).values()) == [
        overlay_of(boot, build_rootfs(boot, "dunfell"), "42_0", IP_A8)]


def test_start_yocto_reupload_keeps_build(boot: Path, commands: list[list[str]]) -> None:
    """The link of the node names the build resolved at the start, never the
    <target> link that a new upload moves"""
    start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config())
    link = boot / "images" / "yocto" / "dunfell" / "a8"
    link.unlink()
    link.symlink_to("a8.iotlab-image-open-a8-var-som-am35-20991231000000")
    assert tftp_link(boot) == yocto_tftp("dunfell")


def test_start_oci_on_yocto_default_node(boot: Path, commands: list[list[str]]) -> None:
    """Kernel and root of the deployed OCI version"""
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    version = boot / "oci" / "open" / "debian-armhf" / VERSION
    mounts = [argv for argv in commands if argv[:3] == ["mount", "-t", "overlay"]]
    assert len(mounts) == 1 and f"lowerdir={version}," in mounts[0][5]
    assert not any(argv[0] == "tar" for argv in commands)
    assert (boot / "images" / IP_A8 / "image" / "etc" / "ssh"
            / "ssh_host_ed25519_key.pub").is_file()


def test_start_user_image_on_yocto_default_node(boot: Path, user_image: Path,
                                                commands: list[list[str]]) -> None:
    """The kernel of the deployed version, the user image as lower layer"""
    assert start_stop.start(str(user_image), "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    mounts = [argv for argv in commands if argv[:3] == ["mount", "-t", "overlay"]]
    assert len(mounts) == 1 and f"lowerdir={user_image}," in mounts[0][5]


def test_start_user_image_refused_falls_back(boot: Path, user_image: Path,
                                             commands: list[list[str]]) -> None:
    """A user image of another base version: the IoT-LAB OCI image of the
    site (oci offered), not the default of the node (yocto:walnascar)"""
    (boot / "oci" / "open" / "debian-armhf" / VERSION / ".base-version").write_text("1.3.0\n")
    assert start_stop.start(str(user_image), "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    version = boot / "oci" / "open" / "debian-armhf" / VERSION
    assert list(overlays(commands).values()) == [overlay_of(boot, version, "42_0", IP_A8)]
    assert "a8-4: IoT-LAB OCI image: image built on base version 1.2.0" in user_log(boot)
    assert "default image" not in user_log(boot)


def test_start_user_image_refused_oci_not_bootable(boot: Path, user_image: Path,
                                                   commands: list[list[str]]) -> None:
    """The user image and the IoT-LAB OCI image can't boot (kernel not
    deployed): the default of the node, the user log says both reasons"""
    shutil.rmtree(boot / "tftpd" / "oci")
    assert start_stop.start(str(user_image), "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert ("a8-4: default image: oci: kernel not deployed; "
            "IoT-LAB OCI image: oci: kernel not deployed") in user_log(boot)


def test_start_yocto_not_offered_falls_back(boot: Path, commands: list[list[str]]) -> None:
    """A distro the node does not offer: the default, the user log says why"""
    assert start_stop.start("yocto:kirkstone", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: default image: yocto:kirkstone not offered" in user_log(boot)


def test_start_yocto_incomplete_falls_back(boot: Path, commands: list[list[str]]) -> None:
    """A build without .complete (upload interrupted) is never booted"""
    (boot / "images" / "yocto" / "dunfell" / BUILDS["dunfell"] / ".complete").unlink()
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: default image: yocto:dunfell not uploaded on the site" in user_log(boot)
    assert not any("dunfell" in " ".join(argv) for argv in commands)


@pytest.mark.parametrize("rootfs", ["missing", "link", "file"])
def test_start_yocto_without_rootfs_falls_back(boot: Path, commands: list[list[str]],
                                               rootfs: str) -> None:
    """A build without its unpacked root (layout of before, unpack not
    done): never booted"""
    path = build_rootfs(boot, "dunfell")
    shutil.rmtree(path)
    if rootfs == "link":
        path.symlink_to(build_rootfs(boot, "walnascar"))
    elif rootfs == "file":
        path.write_text("")
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: default image: yocto:dunfell not uploaded on the site" in user_log(boot)
    assert not any("dunfell" in " ".join(argv) for argv in commands)


def test_start_yocto_not_uploaded_falls_back(boot: Path, commands: list[list[str]]) -> None:
    """An offered distro without <target> link on the site"""
    (boot / "images" / "yocto" / "dunfell" / "a8").unlink()
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: default image: yocto:dunfell not uploaded on the site" in user_log(boot)


def test_start_yocto_link_out_of_distro_refused(boot: Path, commands: list[list[str]]) -> None:
    """The <target> link of a distro must name a build of the distro"""
    link = boot / "images" / "yocto" / "dunfell" / "a8"
    link.unlink()
    link.symlink_to(boot / "images" / "yocto" / "walnascar" / BUILDS["walnascar"])
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert "a8-4: default image: yocto:dunfell not uploaded on the site" in user_log(boot)


def test_start_oci_not_deployed_falls_back(boot: Path, commands: list[list[str]]) -> None:
    """No OCI kernel in the TFTP root: the default"""
    shutil.rmtree(boot / "tftpd" / "oci")
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: default image: oci: kernel not deployed" in user_log(boot)
    assert list(overlays(commands).values()) == [
        overlay_of(boot, build_rootfs(boot, "walnascar"), "42_0", IP_A8)]


def test_start_oci_not_offered_falls_back(boot: Path, commands: list[list[str]]) -> None:
    """A node without OCI image (no rootfs link, oci false)"""
    (boot / "images" / IP_A8 / "boot.json").write_text(BOOT_CONFIG.replace("true", "false"))
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: default image: oci not offered" in user_log(boot)


@pytest.mark.parametrize("image", [
    "default", "oci", "yocto:walnascar",
    "/iotlab/images/open_a8_images/iotlab-image-open-a8-var-som-am35.tar.gz"])
def test_start_oci_default_without_yocto(boot: Path, commands: list[list[str]],
                                         image: str) -> None:
    """A site without Yocto build for the A8 (rootfs_images_nodes falls
    back to oci): the deployed version for every argument, a Yocto distro
    of boot.json not uploaded falls back to it, stop resets the link to it"""
    shutil.rmtree(boot / "images" / "yocto")
    (boot / "images" / IP_A8 / "boot.json").write_text(
        BOOT_CONFIG.replace('"default": "yocto:walnascar"', '"default": "oci"'))
    assert start_stop.start(image, "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    version = boot / "oci" / "open" / "debian-armhf" / VERSION
    assert list(overlays(commands).values()) == [overlay_of(boot, version, "42_0", IP_A8)]
    assert not any(argv[0] == "tar" for argv in commands)
    if image == "yocto:walnascar":
        assert "a8-4: default image: yocto:walnascar not uploaded on the site" in user_log(boot)
    assert start_stop.stop("42_0", [IP_A8], config(), user="alice") == 0
    assert tftp_link(boot) == OCI_TFTP


def test_start_default_not_bootable(boot: Path, commands: list[list[str]]) -> None:
    """The default can't boot either: the node is not set up, the start
    fails, the user log says so"""
    shutil.rmtree(boot / "images" / "yocto" / "walnascar")
    assert start_stop.start("default", "alice", "42_0", [IP_A8], config()) == 1
    assert not (boot / "tftpd" / IP_A8).exists()
    assert not any(IP_A8 in " ".join(argv) for argv in commands)
    assert "a8-4: not set up: yocto:walnascar not uploaded on the site" in user_log(boot)


def test_start_choice_and_default_not_bootable(boot: Path, commands: list[list[str]]) -> None:
    """Neither the choice nor the default: no "default image" line"""
    shutil.rmtree(boot / "images" / "yocto" / "walnascar")
    assert start_stop.start("yocto:kirkstone", "alice", "42_0", [IP_A8], config()) == 1
    log = user_log(boot)
    assert "default image" not in log
    assert ("a8-4: not set up: yocto:kirkstone not offered; "
            "default: yocto:walnascar not uploaded on the site") in log


@pytest.mark.parametrize("arg", ["yocto:Walnascar", "yocto:", "oci:docker.io/alice/image:1",
                                 "docker.io/alice/image:1"])
def test_start_invalid_image_falls_back(boot: Path, commands: list[list[str]], arg: str) -> None:
    """An image argument start.py can't read: the default of the nodes with
    a boot configuration, the user log says why; the other nodes start"""
    assert start_stop.start(arg, "alice", "42_0", [IP_A8, IP_ROOTFS], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert f"a8-4: default image: invalid image {arg}" in user_log(boot)
    assert any(argv[:3] == ["mount", "-t", "overlay"] and argv[-1].endswith(f"{IP_ROOTFS}/image")
               for argv in commands)


def test_start_dropped_node_cleaned_up(boot: Path, commands: list[list[str]],
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """Missed stop of 42, the dunfell build of 43 removed during its start:
    the mounts, exports and TFTP link of 42 are removed, the node is not
    set up"""
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    commands.clear()
    image = str(boot / "images" / IP_A8 / "image")
    monkeypatch.setattr(start_stop, "mount_count",
                        lambda path: 1 if path.startswith(str(boot / "images" / IP_A8)) else 0)
    monkeypatch.setattr(start_stop, "is_exported", lambda ip_addr: True)
    # offered only dunfell: no default left once its build is removed
    (boot / "images" / IP_A8 / "boot.json").write_text(
        BOOT_CONFIG.replace('"yocto:walnascar"', '"yocto:dunfell"'))
    remove_builds_in_boot_roots(monkeypatch, ["dunfell"], kernel_only=True)
    assert start_stop.start("yocto:dunfell", "alice", "43_0", [IP_A8], config()) == 1
    assert ["exportfs", "-u", f"{IP_A8}:{image}"] in commands
    assert ["umount", "-l", image] in commands
    assert not any(argv[0] == "mount" or argv[:2] == ["exportfs", "-o"] for argv in commands)


def test_start_invalid_boot_config_cleaned_up(boot: Path, commands: list[list[str]],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """An invalid boot.json on a node of a missed stop: cleaned up, not set
    up, the TFTP link left (no default known)"""
    (boot / "images" / IP_A8 / "boot.json").write_text("not json")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: 1)
    image = str(boot / "images" / IP_A8 / "image")
    assert start_stop.start("default", "alice", "43_0", [IP_A8], config()) == 1
    assert ["umount", "-l", image] in commands
    assert not any(argv[0] == "mount" for argv in commands)


def remove_builds_in_boot_roots(monkeypatch: pytest.MonkeyPatch, distros: list[str],
                                kernel_only: bool = False) -> None:
    """The upload cleanup removes the builds of these distros (or their
    kernel) once start.py resolved them, before their TFTP link is set"""
    boot_roots = start_stop.boot_roots

    def remove(boots: dict[str, start_stop.NodeBoot]) -> dict[str, start_stop.NodeRoot]:
        roots = boot_roots(boots)
        for distro in distros:
            build = Path(start_stop.YOCTO_DIR) / distro / BUILDS[distro]
            if kernel_only:
                (build / "uImage").unlink(missing_ok=True)
            else:
                shutil.rmtree(build, ignore_errors=True)
        return roots

    monkeypatch.setattr(start_stop, "boot_roots", remove)


def test_start_build_removed_during_start(boot: Path, commands: list[list[str]],
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The upload cleanup removes the resolved dunfell build during the
    start: the node boots the default, on its own overlay, never a link to
    the removed build"""
    remove_builds_in_boot_roots(monkeypatch, ["dunfell"])
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert list(overlays(commands).values()) == [
        overlay_of(boot, build_rootfs(boot, "walnascar"), "42_0", IP_A8)]
    assert (f"a8-4: default image: {yocto_tftp('dunfell')} removed from the site"
            in user_log(boot))


def test_start_default_build_removed_during_start(boot: Path, commands: list[list[str]],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """The default build removed during the start, no other one: not set
    up"""
    remove_builds_in_boot_roots(monkeypatch, ["walnascar"])
    assert start_stop.start("default", "alice", "42_0", [IP_A8], config()) == 1
    assert not os.path.lexists(boot / "tftpd" / IP_A8)
    assert not any(argv[0] == "mount" for argv in commands)
    assert "a8-4: not set up: yocto:walnascar not uploaded on the site" in user_log(boot)


def test_stop_no_idle_with_boot_config(boot: Path, commands: list[list[str]]) -> None:
    """An idle marker on a node with a boot configuration: no idle root
    filesystem (its kernel is the default of the node, not the idle one)"""
    (boot / "images" / IP_A8 / "idle").write_text("")
    assert start_stop.stop("42_0", [IP_A8], config()) == 0
    assert not any(argv[0] == "mount" for argv in commands)
    assert not (boot / "images" / "experiments-rootfs" / "idle" / IP_A8).exists()
    assert tftp_link(boot) == yocto_tftp("walnascar")


def test_stop_resets_boot_to_default(boot: Path, commands: list[list[str]]) -> None:
    """The node boots its default again after the experiment"""
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    assert start_stop.stop("42_0", [IP_A8], config(), user="alice", image_path="oci") == 0
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert not (boot / "images" / "experiments-rootfs" / "42").exists()


def test_stop_reset_boot_failure_goes_on(boot: Path, commands: list[list[str]]) -> None:
    """A reset failure is counted, the other nodes are stopped"""
    (boot / "tftpd" / IP_A8).mkdir(parents=True)
    assert start_stop.stop("42_0", [IP_A8, IP_A8_2], config()) == 1
    assert tftp_link(boot, IP_A8_2) == yocto_tftp("walnascar")
    assert ["exportfs", "-u", f"{IP_A8_2}:{boot / 'images' / IP_A8_2 / 'image'}"] in commands


def test_stop_journal_of_the_experiment_root(boot: Path, commands: list[list[str]]) -> None:
    """The journal is copied when the node booted a root filesystem image in
    the experiment, not when it booted Yocto (rootfs link or not)"""
    machine = boot / "images" / IP_A8 / "image" / "var" / "log" / "journal" / "abcd"
    machine.mkdir(parents=True)
    (machine / "system.journal").write_bytes(b"active")
    copy = boot / "users" / "alice" / ".senslab" / "42" / "journal" / "a8-4"
    assert start_stop.start("default", "alice", "42_0", [IP_A8], config()) == 0
    assert start_stop.stop("42_0", [IP_A8], config(), user="alice") == 0
    assert not copy.exists()
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert start_stop.stop("42_0", [IP_A8], config(), user="alice") == 0
    assert (copy / "abcd" / "system.journal").read_bytes() == b"active"


def test_start_after_missed_stop_switches_boot(boot: Path, commands: list[list[str]],
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Experiment 43 starts on a node whose stop of 42 never ran: its own
    kernel link and root, the mounts and exports of 42 removed first"""
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    commands.clear()
    image = str(boot / "images" / IP_A8 / "image")
    monkeypatch.setattr(start_stop, "mount_count",
                        lambda path: 1 if path.startswith(str(boot / "images" / IP_A8)) else 0)
    monkeypatch.setattr(start_stop, "is_exported", lambda ip_addr: True)
    assert start_stop.start("oci", "alice", "43_0", [IP_A8], config()) == 0
    assert tftp_link(boot) == OCI_TFTP
    umount = commands.index(["umount", "-l", image])
    unexport = commands.index(["exportfs", "-u", f"{IP_A8}:{image}"])
    overlay = [index for index, argv in enumerate(commands)
               if argv[:3] == ["mount", "-t", "overlay"]]
    assert len(overlay) == 1 and unexport < umount < overlay[0]


def test_tftp_link_not_a_link_refused(boot: Path, commands: list[list[str]]) -> None:
    """<tftpd>/<ip> that is not a link is left alone, the node not set up"""
    (boot / "tftpd" / IP_A8).mkdir()
    assert start_stop.start("default", "alice", "42_0", [IP_A8], config()) == 1
    assert (boot / "tftpd" / IP_A8).is_dir()
    assert not os.path.lexists(boot / "tftpd" / f".{IP_A8}.new")
    assert not any(argv[0] == "mount" and IP_A8 in " ".join(argv) for argv in commands)


def test_set_tftp_link_replaces(boot: Path) -> None:
    """An existing link (or a stale temporary one) is replaced"""
    (boot / "tftpd" / IP_A8).symlink_to("uImage")
    (boot / "tftpd" / f".{IP_A8}.new").symlink_to("stale")
    assert start_stop.set_tftp_link(IP_A8, OCI_TFTP) == 0
    assert tftp_link(boot) == OCI_TFTP
    assert not os.path.lexists(boot / "tftpd" / f".{IP_A8}.new")


def test_node_without_boot_config_unchanged(boot: Path, commands: list[list[str]]) -> None:
    """Nodes without boot.json: the archive argument and the commands of
    today, no TFTP change"""
    images = boot / "images"
    assert start_stop.start("/images/yocto.tar.gz", "alice", "42_0",
                            [IP_ROOTFS, IP_YOCTO], config()) == 0
    assert commands[0] == ["tar", "xf", "/images/yocto.tar.gz", "-C",
                           str(images / "experiments" / "42_0")]
    assert ["mount", "--bind", str(images / "experiments" / "42_0"),
            str(images / IP_YOCTO / "image")] in commands
    assert sorted(os.listdir(boot / "tftpd")) == ["oci"]
    assert start_stop.stop("42_0", [IP_ROOTFS, IP_YOCTO], config()) == 0
    assert sorted(os.listdir(boot / "tftpd")) == ["oci"]


def test_node_without_boot_config_no_archive(boot: Path, commands: list[list[str]]) -> None:
    """A Yocto node without boot.json and a choice instead of an archive:
    not set up, the others are"""
    assert start_stop.start("default", "alice", "42_0", [IP_YOCTO, IP_A8], config()) == 1
    assert not any(argv[0] == "mount" and IP_YOCTO in " ".join(argv) for argv in commands)
    assert tftp_link(boot) == yocto_tftp("walnascar")


def test_start_two_nodes_same_build(boot: Path, commands: list[list[str]]) -> None:
    """Two A8 nodes booting dunfell in one experiment: the same lower layer,
    two upper layers (the nodes don't see each other's writes), two NFS
    filesystem ids, no tar"""
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8, IP_A8_2], config()) == 0
    lower = build_rootfs(boot, "dunfell")
    assert overlays(commands) == {
        str(boot / "images" / ip_addr / "image"): overlay_of(boot, lower, "42_0", ip_addr)
        for ip_addr in (IP_A8, IP_A8_2)}
    assert not any(argv[0] == "tar" for argv in commands)
    assert start_stop.export_fsid("42_0", IP_A8) != start_stop.export_fsid("42_0", IP_A8_2)
    assert tftp_link(boot, IP_A8) == tftp_link(boot, IP_A8_2) == yocto_tftp("dunfell")


def test_start_mixed_fallback_and_choice(boot: Path, commands: list[list[str]]) -> None:
    """One node falls back to walnascar, the other boots dunfell: each on
    the root of its build"""
    (boot / "images" / IP_A8_2 / "boot.json").write_text(
        BOOT_CONFIG.replace(', "dunfell"', ""))
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8, IP_A8_2], config()) == 0
    assert overlays(commands) == {
        str(boot / "images" / IP_A8 / "image"):
            overlay_of(boot, build_rootfs(boot, "dunfell"), "42_0", IP_A8),
        str(boot / "images" / IP_A8_2 / "image"):
            overlay_of(boot, build_rootfs(boot, "walnascar"), "42_0", IP_A8_2)}
    assert tftp_link(boot, IP_A8_2) == yocto_tftp("walnascar")
    assert "a8-5: default image: yocto:dunfell not offered" in user_log(boot)


#
# Disk of an experiment
#


def test_config_experiment_size(tmp_path: Path) -> None:
    """10G by default, read from start_stop.ini, passed to truncate:
    checked"""
    assert config().experiment_size == "10G"
    ini = tmp_path / "start_stop.ini"
    ini.write_text("[start_stop]\nldap_url = ldap://ldap\nrootfs_experiment_size = 15G\n")
    assert start_stop.Config.load(str(ini)).experiment_size == "15G"
    with pytest.raises(ValueError, match="experiment disk size"):
        start_stop.Config(ldap_url="ldap://ldap", rootfs_mode="overlay",
                          experiment_size="10G -o x")
    with pytest.raises(ValueError, match="1G at least"):
        start_stop.Config(ldap_url="ldap://ldap", rootfs_mode="overlay",
                          experiment_size="512M")
    assert config().loop_devices == 128
    ini.write_text("[start_stop]\nldap_url = ldap://ldap\nloop_devices = 16\n")
    assert start_stop.Config.load(str(ini)).loop_devices == 16


def test_start_disk_size(site: Path, commands: list[list[str]]) -> None:
    """The disk has the size of the configuration"""
    conf = start_stop.Config(ldap_url="ldap://ldap", rootfs_mode="overlay",
                             experiment_size="15G")
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], conf) == 0
    assert commands[:4] == disk_commands(site, size="15G")


def test_start_no_disk_without_overlay(site: Path, commands: list[list[str]]) -> None:
    """The nodes on the Yocto tree of the experiment need no disk"""
    assert start_stop.start("/images/yocto.tar.gz", "alice", "42_0", [IP_YOCTO], config()) == 0
    assert not any(argv[0] in ("truncate", "mkfs.ext4") for argv in commands)
    assert not (site / "images" / "experiments-rootfs" / "42.img").exists()


def test_start_disk_kept_when_mounted(site: Path, commands: list[list[str]],
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """A start run again keeps the disk mounted by the first one"""
    mount_point = str(site / "images" / "experiments-rootfs" / "42")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: int(path == mount_point))
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config()) == 0
    assert not any(argv[0] in ("truncate", "mkfs.ext4") for argv in commands)
    assert commands[0][:3] == ["mount", "-t", "overlay"]


@pytest.mark.parametrize("failing", ["truncate", "mkfs.ext4", "mount -o loop"])
def test_start_disk_failure(boot: Path, monkeypatch: pytest.MonkeyPatch,
                            caplog: pytest.LogCaptureFixture, failing: str) -> None:
    """No disk (disk full, mkfs error, no free loop device): no node on an
    overlay set up, never an unbounded directory; the user and the operator
    see why, nothing left behind"""
    commands: list[list[str]] = []

    def run(argv: list[str]) -> int:
        commands.append(argv)
        return 1 if " ".join(argv).startswith(failing) else 0

    monkeypatch.setattr(start_stop, "run", run)
    images = boot / "images"
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8, IP_A8_2], config()) == 1
    assert not any(argv[:3] == ["mount", "-t", "overlay"] for argv in commands)
    assert not any(argv[:2] == ["exportfs", "-o"] for argv in commands)
    assert os.listdir(images / "experiments-rootfs") == [".disks.lock"]
    log = user_log(boot)
    assert "a8-4: not set up: no disk for the root filesystems of the experiment" in log
    assert "a8-5: not set up: no disk" in log
    assert "disk of the experiment not set up" in caplog.text
    # released: back to their default boot
    assert tftp_link(boot) == yocto_tftp("walnascar")


def test_start_disk_failure_tree_nodes_set_up(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The nodes on the Yocto tree of the experiment don't need the disk"""
    commands: list[list[str]] = []

    def run(argv: list[str]) -> int:
        commands.append(argv)
        if argv[0] == "tar":
            os.makedirs(os.path.join(argv[-1], "home", "root"))
        return 1 if argv[0] == "mkfs.ext4" else 0

    monkeypatch.setattr(start_stop, "run", run)
    images = site / "images"
    assert start_stop.start("/images/yocto.tar.gz", "alice", "42_0",
                            [IP_ROOTFS, IP_YOCTO], config()) == 1
    assert ["mount", "--bind", str(images / "experiments" / "42_0"),
            str(images / IP_YOCTO / "image")] in commands
    assert not any(IP_ROOTFS in argv[-1] for argv in commands if argv[0] == "exportfs")


def test_stop_disk_busy(site: Path, commands: list[list[str]],
                        monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy disk is unmounted lazily, its file deleted"""
    rootfs = site / "images" / "experiments-rootfs"
    (rootfs / "42").mkdir(parents=True)
    (rootfs / "42.img").write_text("disk")
    mount_point = str(rootfs / "42")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: int(path == mount_point))
    monkeypatch.setattr(start_stop, "run", lambda argv: commands.append(argv) or int(
        argv == ["umount", mount_point]))
    assert start_stop.stop("42_0", [IP_ROOTFS]) == 0
    assert commands[-2:] == [["umount", mount_point], ["umount", "-l", mount_point]]
    assert not (rootfs / "42.img").exists()
    assert not (rootfs / "42").exists()


def test_stop_disk_not_unmounted(site: Path, commands: list[list[str]],
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """A disk that can't be unmounted is kept: error"""
    rootfs = site / "images" / "experiments-rootfs"
    (rootfs / "42" / "lost+found").mkdir(parents=True)
    (rootfs / "42.img").write_text("disk")
    mount_point = str(rootfs / "42")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: int(path == mount_point))
    monkeypatch.setattr(start_stop, "run", lambda argv: commands.append(argv) or int(
        argv[0] == "umount"))
    assert start_stop.stop("42_0", [IP_ROOTFS]) == 1
    assert (rootfs / "42.img").exists()
    assert (rootfs / "42" / "lost+found").exists()


def test_stop_without_disk(site: Path, commands: list[list[str]]) -> None:
    """An experiment started before the disks: its directory removed"""
    rootfs = site / "images" / "experiments-rootfs"
    (rootfs / "42_0" / IP_ROOTFS / "upper").mkdir(parents=True)
    assert start_stop.stop("42_0", [IP_ROOTFS]) == 0
    assert not any(argv[0] == "umount" and argv[-1].endswith("42_0") for argv in commands)
    assert not (rootfs / "42_0").exists()


def mountinfo_line(mount_id: int, device: str, point: str, fstype: str, options: str) -> str:
    """A line of /proc/self/mountinfo"""
    return f"{mount_id} 25 {device} / {point} rw,relatime shared:1 - {fstype} src {options}\n"


@pytest.fixture(name="mountinfo")
def fixture_mountinfo(boot: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Mounts of the nfs container in a file, the mocked umount removing
    them; experiment 41_0 left mounted by a missed stop on IP_A8"""
    path = boot / "mountinfo"
    rootfs = boot / "images" / "experiments-rootfs"
    upper = rootfs / "41" / "41_0" / IP_A8
    path.write_text(
        mountinfo_line(30, "7:3", str(rootfs / "41"), "ext4", "rw")
        + mountinfo_line(31, "0:50", str(boot / "images" / IP_A8 / "image"), "overlay",
                         f"rw,lowerdir=/l,upperdir={upper}/upper,workdir={upper}/work"))
    (upper / "upper").mkdir(parents=True)
    (rootfs / "41.img").write_text("disk")
    monkeypatch.setattr(start_stop, "MOUNTINFO_PATH", str(path))
    monkeypatch.setattr(start_stop, "is_exported", lambda ip_addr: True)
    return path


@pytest.fixture(name="umount_commands")
def fixture_umount_commands(mountinfo: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Commands run, umount removes the last mount of its mount point"""
    commands: list[list[str]] = []

    def run(argv: list[str]) -> int:
        commands.append(argv)
        if argv[0] == "umount":
            lines = mountinfo.read_text().splitlines(keepends=True)
            for index in reversed(range(len(lines))):
                if lines[index].split()[4] == argv[-1]:
                    del lines[index]
                    break
            mountinfo.write_text("".join(lines))
        return 0

    monkeypatch.setattr(start_stop, "run", run)
    return commands


def test_start_after_missed_stop_removes_disk(boot: Path, umount_commands: list[list[str]]) -> None:
    """Experiment 42 starts on a node whose stop of 41 never ran: the root
    of the node unmounted, then the disk of 41 unmounted and deleted"""
    rootfs = boot / "images" / "experiments-rootfs"
    image = str(boot / "images" / IP_A8 / "image")
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    node_umount = umount_commands.index(["umount", "-l", image])
    disk_umount = umount_commands.index(["umount", str(rootfs / "41")])
    overlay = [index for index, argv in enumerate(umount_commands)
               if argv[:3] == ["mount", "-t", "overlay"]]
    assert node_umount < disk_umount < overlay[0]
    assert not (rootfs / "41.img").exists()
    assert not (rootfs / "41").exists()
    assert (rootfs / "42").is_dir()


def test_start_after_missed_stop_disk_used(boot: Path, mountinfo: Path,
                                           umount_commands: list[list[str]]) -> None:
    """The disk of 41 is kept while another node still has its root on it"""
    rootfs = boot / "images" / "experiments-rootfs"
    upper = rootfs / "41" / "41_0" / IP_A8_2
    with mountinfo.open("a") as info:
        info.write(mountinfo_line(
            32, "0:51", str(boot / "images" / IP_A8_2 / "image"), "overlay",
            f"rw,lowerdir=/l,upperdir={upper}/upper,workdir={upper}/work"))
    assert start_stop.start("oci", "alice", "42_0", [IP_A8], config()) == 0
    assert ["umount", str(rootfs / "41")] not in umount_commands
    assert (rootfs / "41.img").exists()


def test_release_node_removes_disk(boot: Path, umount_commands: list[list[str]]) -> None:
    """A node not set up (no disk for 42) still gets the disk of the missed
    stop of 41 removed"""
    rootfs = boot / "images" / "experiments-rootfs"
    assert start_stop.release_node(IP_A8, "42_0") == 0
    assert ["umount", str(rootfs / "41")] in umount_commands
    assert not (rootfs / "41.img").exists()


def test_node_experiment_copy_mode(boot: Path, mountinfo: Path) -> None:
    """copy mode: the root of the node is a bind mount from the disk"""
    rootfs = boot / "images" / "experiments-rootfs"
    mountinfo.write_text(
        mountinfo_line(30, "7:3", str(rootfs / "41"), "ext4", "rw")
        + mountinfo_line(31, "7:3", str(boot / "images" / IP_A8 / "image"), "ext4", "rw")
        + mountinfo_line(32, "0:52", str(boot / "images" / IP_A8_2 / "image"), "overlay",
                         f"rw,upperdir={rootfs}/idle/{IP_A8_2}/upper"))
    assert start_stop.node_disk(IP_A8) == "41"
    assert start_stop.disk_used("41")
    # idle roots have no disk
    assert start_stop.node_disk(IP_A8_2) is None
    assert start_stop.node_disk(IP_ROOTFS) is None


def test_start_creates_loop_nodes(site: Path, commands: list[list[str]]) -> None:
    """The missing loop device nodes are created before the mount, block
    devices of major 7; the existing ones are kept"""
    dev = site / "dev"
    (dev / "loop1").write_text("host\n")
    conf = start_stop.Config(ldap_url="ldap://ldap", rootfs_mode="overlay", loop_devices=4)
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], conf) == 0
    assert sorted(os.listdir(dev)) == ["loop0", "loop1", "loop2", "loop3"]
    assert (dev / "loop1").read_text() == "host\n"
    mode = f"{stat.S_IFBLK | 0o660:o}"
    assert (dev / "loop0").read_text() == f"{mode} 7:0\n"
    assert (dev / "loop3").read_text() == f"{mode} 7:3\n"


def test_start_loop_nodes_not_created(site: Path, commands: list[list[str]],
                                      monkeypatch: pytest.MonkeyPatch,
                                      caplog: pytest.LogCaptureFixture) -> None:
    """mknod refused: logged, the mount is still tried"""
    def mknod(path: str, mode: int, device: int) -> None:
        raise PermissionError(path)

    monkeypatch.setattr(os, "mknod", mknod)
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config()) == 0
    assert "loop device nodes" in caplog.text
    assert commands[:4] == disk_commands(site)


def test_start_no_direct_io(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Direct I/O refused by the kernel: cached I/O, the start goes on"""
    commands: list[list[str]] = []

    def run(argv: list[str]) -> int:
        commands.append(argv)
        return 1 if argv[0] == "losetup" else 0

    monkeypatch.setattr(start_stop, "run", run)
    assert start_stop.start("unused", "alice", "42_0", [IP_ROOTFS], config()) == 0
    assert commands[:4] == disk_commands(site)
    assert any(argv[:3] == ["mount", "-t", "overlay"] for argv in commands)


@pytest.fixture(name="fake_mounts")
def fixture_fake_mounts(boot: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Commands run, the mounts and unmounts kept in a fake mountinfo"""
    path = boot / "mountinfo"
    path.write_text("")
    monkeypatch.setattr(start_stop, "MOUNTINFO_PATH", str(path))
    commands: list[list[str]] = []
    devices = {}

    def run(argv: list[str]) -> int:
        commands.append(argv)
        lines = path.read_text().splitlines(keepends=True)
        if argv[:3] == ["mount", "-o", "loop"]:
            devices[argv[4]] = f"7:{len(devices)}"
            lines.append(mountinfo_line(30 + len(lines), devices[argv[4]], argv[4],
                                        "ext4", "rw"))
        elif argv[:3] == ["mount", "-t", "overlay"]:
            lines.append(mountinfo_line(30 + len(lines), "0:99", argv[-1], "overlay",
                                        f"rw,{argv[5]}"))
        elif argv[0] == "umount":
            for index in reversed(range(len(lines))):
                if lines[index].split()[4] == argv[-1]:
                    del lines[index]
                    break
        path.write_text("".join(lines))
        return 0

    monkeypatch.setattr(start_stop, "run", run)
    return commands


def test_start_groups_share_the_disk(boot: Path, fake_mounts: list[list[str]]) -> None:
    """The start groups of an experiment share its disk: created by the
    first, kept at the stop of the first, removed with the last"""
    rootfs = boot / "images" / "experiments-rootfs"
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 0
    assert start_stop.start("oci", "alice", "42_1", [IP_A8_2], config()) == 0
    assert [argv[0] for argv in fake_mounts].count("truncate") == 1
    overlays_ = overlays(fake_mounts)
    assert f"upperdir={rootfs}/42/42_0/{IP_A8}/upper" in overlays_[
        str(boot / "images" / IP_A8 / "image")]
    assert f"upperdir={rootfs}/42/42_1/{IP_A8_2}/upper" in overlays_[
        str(boot / "images" / IP_A8_2 / "image")]

    fake_mounts.clear()
    assert start_stop.stop("42_0", [IP_A8], config()) == 0
    assert ["umount", str(rootfs / "42")] not in fake_mounts
    assert start_stop.is_mounted(str(rootfs / "42"))
    assert not (rootfs / "42" / "42_0").exists()
    assert (rootfs / "42" / "42_1" / IP_A8_2).is_dir()

    assert start_stop.stop("42_1", [IP_A8_2], config()) == 0
    node_umount = fake_mounts.index(["umount", "-l", str(boot / "images" / IP_A8_2 / "image")])
    assert node_umount < fake_mounts.index(["umount", str(rootfs / "42")])
    assert not start_stop.is_mounted(str(rootfs / "42"))
    assert not (rootfs / "42").exists()


def test_cleanup_disks(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Start of the nfs container: the disks not mounted removed, the
    mounted ones, the idle roots and the directories of before the disks
    kept"""
    rootfs = site / "images" / "experiments-rootfs"
    for name in ("41", "42", "idle", "40_0"):
        (rootfs / name / "x").mkdir(parents=True)
    for name in ("41.img", "42.img"):
        (rootfs / name).write_text("disk")
    mounted = str(rootfs / "42")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: int(path == mounted))
    assert start_stop.cleanup_disks() == 0
    assert sorted(os.listdir(rootfs)) == [".disks.lock", "40_0", "42", "42.img", "idle"]
    assert (rootfs / "42" / "x").is_dir()


def test_start_disk_not_mounted(boot: Path, commands: list[list[str]],
                                monkeypatch: pytest.MonkeyPatch) -> None:
    """A disk not mounted when the roots are set up: no root directory on the
    disk of the site host, the node released (default boot), the user told"""
    monkeypatch.setattr(start_stop, "disk_mounted", lambda exp_id: False)
    rootfs = boot / "images" / "experiments-rootfs"
    assert start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config()) == 1
    assert not (rootfs / "42" / "42_0").exists()
    assert not overlays(commands)
    assert not any(argv[:2] == ["exportfs", "-o"] for argv in commands)
    assert tftp_link(boot) == yocto_tftp("walnascar")
    assert "a8-4: not set up: no disk for the root filesystems" in user_log(boot)


def test_setup_node_rootfs_needs_the_disk(site: Path, commands: list[list[str]],
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """setup_node_rootfs refuses a root out of the disk; idle roots have none"""
    monkeypatch.setattr(start_stop, "disk_mounted", lambda exp_id: False)
    version = str(site / "oci" / "open" / "debian-armhf" / VERSION)
    with pytest.raises(RuntimeError, match="disk of the experiment 42 not mounted"):
        start_stop.setup_node_rootfs(config(), version, "42_0", IP_ROOTFS)
    assert not (site / "images" / "experiments-rootfs" / "42").exists()
    start_stop.setup_node_rootfs(config(), version, start_stop.IDLE_ID, IP_IDLE)
    assert (site / "images" / "experiments-rootfs" / "idle" / IP_IDLE / "upper").is_dir()


def test_disk_mounted(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The mount point of the disk of the OAR id"""
    monkeypatch.undo()
    mount_point = str(site / "images" / "experiments-rootfs" / "42")
    monkeypatch.setattr(start_stop, "EXP_ROOTFS_DIR", str(site / "images" / "experiments-rootfs"))
    monkeypatch.setattr(start_stop, "mount_count", lambda path: int(path == mount_point))
    assert start_stop.disk_mounted("42_1")
    assert not start_stop.disk_mounted("43_0")


def test_user_image_kept_for_other_groups(boot: Path, fake_mounts: list[list[str]],
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """Two start groups boot the same user image: the stop of the first
    keeps it (lower layer of the other), the stop of the last removes it"""
    user_images = boot / "user-images"
    monkeypatch.setattr(start_stop, "USER_IMAGES_DIR", str(user_images))
    (boot / "oci" / "open" / "debian-armhf" / VERSION / ".base-version").write_text("1.2.0\n")
    image = user_images / "alice" / "42" / "debian-armhf" / USER_VERSION
    (image / "root").mkdir(parents=True)
    (image / ".complete").write_text("docker.io/alice/image:1 sha256:fedcba\n")
    (image / ".base-version").write_text("1.2.0\n")
    assert start_stop.start(str(image), "alice", "42_0", [IP_A8], config()) == 0
    assert start_stop.start(str(image), "alice", "42_1", [IP_A8_2], config()) == 0
    assert all(f"lowerdir={image}," in options for options in overlays(fake_mounts).values())
    assert start_stop.stop("42_0", [IP_A8], config(), user="alice",
                           image_path=str(image)) == 0
    assert (image / ".complete").exists()
    assert start_stop.stop("42_1", [IP_A8_2], config(), user="alice",
                           image_path=str(image)) == 0
    assert not image.exists()
    assert not (user_images / "alice" / "42").exists()


def statvfs(free: int) -> object:
    """os.statvfs with free bytes available (4 KiB fragments)"""
    return lambda path: os.statvfs_result((4096, 4096, 1 << 40, free // 4096, free // 4096,
                                           0, 0, 0, 0, 255))


@pytest.mark.parametrize("free, created", [(30 * 1024 ** 3, True), (30 * 1024 ** 3 - 1, False)])
def test_start_free_space(boot: Path, commands: list[list[str]], monkeypatch: pytest.MonkeyPatch,
                          caplog: pytest.LogCaptureFixture, free: int, created: bool) -> None:
    """A new disk needs its size (10G) and the margin (20G) free: else no
    disk, no overlay node, the user and the operator told"""
    monkeypatch.setattr(os, "statvfs", statvfs(free))
    ret = start_stop.start("yocto:dunfell", "alice", "42_0", [IP_A8], config())
    assert ret == (0 if created else 1)
    assert any(argv[0] == "truncate" for argv in commands) == created
    assert bool(overlays(commands)) == created
    if not created:
        assert ("a8-4: not set up: not enough disk space on the site for the root "
                "filesystems of the experiment") in user_log(boot)
        assert f"{free // 4096 * 4096} bytes free, {30 * 1024 ** 3} needed" in caplog.text
        assert tftp_link(boot) == yocto_tftp("walnascar")
        assert os.listdir(boot / "images" / "experiments-rootfs") == [".disks.lock"]


def test_start_reused_disk_no_free_space_check(site: Path, commands: list[list[str]],
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """A later start group reuses the disk: no free space needed"""
    mount_point = str(site / "images" / "experiments-rootfs" / "42")
    monkeypatch.setattr(start_stop, "mount_count", lambda path: int(path == mount_point))
    monkeypatch.setattr(os, "statvfs", statvfs(0))
    assert start_stop.start("unused", "alice", "42_1", [IP_ROOTFS], config()) == 0
    assert not any(argv[0] == "truncate" for argv in commands)


def test_config_free_margin(tmp_path: Path) -> None:
    """20G by default, read from start_stop.ini, size syntax"""
    assert config().free_margin == "20G"
    ini = tmp_path / "start_stop.ini"
    ini.write_text("[start_stop]\nldap_url = ldap://ldap\nrootfs_experiment_free_margin = 0\n")
    assert start_stop.Config.load(str(ini)).free_margin == "0"
    with pytest.raises(ValueError, match="free space margin"):
        start_stop.Config(ldap_url="ldap://ldap", rootfs_mode="overlay", free_margin="-1G")
