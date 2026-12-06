#!/usr/bin/env python3
"""
Pull and unpack the open Linux image of a user, on the site host
(doc/OPEN_LINUX_ROOTFS.md, User images).

    iotlab-user-image pull <user> <exp_id> <flavour> <image reference> [<max size>]

<image reference> is an OCI image reference, e.g.
docker.io/<namespace>/<image>:<tag> or <namespace>/<image>@sha256:<digest>
(Docker Hub by default). Its size for the platform of the flavour is read
from the registry first (manifest, compressed layers): a larger image than
max_download_size is not pulled. The image is then pulled, checked
(platform, unpacked size, base image label) and unpacked in
<user images>/<user>/<exp_id>/<flavour>/<version>/ (version: 12 first
characters of the image ID), the directory start.py takes as the root
filesystem of the nodes of the experiment, removed by stop.py at its end.
The path as seen in the nfs container is printed on stdout.

<max size> (bytes, the max_user_image_size of the site manager) lowers the
max_size of the configuration for this pull, never raises it.

Exit status: 0 the path printed, 1 image refused or failure, 2 usage,
3 image too large: the nodes boot the default image of the site. The last
line of stderr says why ("image too large: <size> bytes, at most <max>").

    iotlab-user-image gc

The pulled images stay in the Docker of the site host, a cache: the next
image built on the same IoT-LAB image only downloads its own layers. The
user images pulled here are listed in <user images>/.docker-cache.json
with their last use; gc (also run after each pull) removes the ones unused
for cache_max_age_days, then the least recently used beyond
cache_max_images. The other images of the host are never removed.

gc also removes the unpacked images left by the experiments that didn't
stop cleanly (stop.py never run, or run without the image path: a pull
finished after the site manager gave up). The images of an experiment are
in use while start.py's experiment root filesystems exist
(experiments_rootfs_dir/<exp_id>, the disk of the experiment, or
<exp_id>_<n> before the disks, from its start to its stop), or
during the first hour after the pull (start.py not run yet). If the
experiment root filesystems can't be listed, nothing is removed.

The user images are never exported as a whole (outside /iotlab/oci and
/iotlab/images): a node only gets the overlay of its own experiment.

The images are untrusted: they are unpacked from `docker export` (a single
flattened tree, no layer handling here) by GNU tar, which doesn't write
through the symbolic links of the archive, and nothing of the site is
written in them (no site layer). Only the file capabilities and the user
extended attributes are restored: the trusted ones (trusted.overlay.* of
overlayfs, as the image is the lower layer of the nodes) and the other
security ones are not. The files Docker adds to the export are
removed without following links.

Configuration: /etc/iotlab/user-image.json (install_user_image role):

    {"registries": ["docker.io"], "max_download_size": <bytes>,
     "max_size": <bytes>, "flavours": {"<flavour>": "<platform>", ...},
     "cache_max_images": 20, "cache_max_age_days": 7,
     "experiments_rootfs_dir": "/iotlab/data/images/experiments-rootfs"}
"""

from __future__ import annotations

import fcntl
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Optional

CONFIG_PATH = "/etc/iotlab/user-image.json"
USER_IMAGES_DIR = "/iotlab/data/user-images"
# USER_IMAGES_DIR as seen in the nfs container (start.py)
NFS_USER_IMAGES_DIR = "/iotlab/user-images"
BASE_VERSION_LABEL = "org.iot-lab.linux-base.version"
DEFAULT_REGISTRY = "docker.io"

LOGGER = logging.getLogger("iotlab-user-image")

USAGE = ("usage: {0} pull <user> <exp_id> <flavour> <image reference> [<max size>]\n"
         "       {0} gc")
CACHE_FILE = ".docker-cache.json"
CACHE_MAX_IMAGES = 20
CACHE_MAX_AGE_DAYS = 7
# start.py's root filesystems of the running experiments, on the site host
EXPERIMENTS_ROOTFS_DIR = "/iotlab/data/images/experiments-rootfs"
# An unpacked image younger than this is kept: start.py may not have run
LEFTOVER_MIN_AGE = 3600  # seconds
EXIT_TOO_LARGE = 3

USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
EXP_ID_RE = re.compile(r"^[0-9]{1,10}$")
MAX_SIZE_RE = re.compile(r"^[1-9][0-9]{0,19}$")
FLAVOUR_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# [registry/]path[:tag][@sha256:digest], lower case path components
REGISTRY_RE = r"(?:[a-z0-9.-]+(?::[0-9]+)?/)?"
PATH_RE = r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)*"
TAG_RE = r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?"
DIGEST_RE = r"(?:@sha256:[0-9a-f]{64})?"
REFERENCE_RE = re.compile(f"^{REGISTRY_RE}{PATH_RE}{TAG_RE}{DIGEST_RE}$")
IMAGE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class UserImageError(Exception):
    """The image can't be used"""


class ImageTooLarge(UserImageError):
    """The image is larger than allowed: the default image is used"""


def check_exp_id(exp_id: str) -> str:
    """OAR experiment id

    >>> check_exp_id('4242')
    '4242'
    >>> check_exp_id('42_0')
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: invalid experiment id: '42_0'
    """
    if not EXP_ID_RE.match(exp_id):
        raise UserImageError(f"invalid experiment id: {exp_id!r}")
    return exp_id


def platform_matches(entry_platform: dict, platform: str) -> bool:
    """A manifest entry is for the platform (os/architecture[/variant])

    >>> platform_matches({'os': 'linux', 'architecture': 'arm64', 'variant': 'v8'}, 'linux/arm64')
    True
    >>> platform_matches({'os': 'linux', 'architecture': 'arm', 'variant': 'v5'}, 'linux/arm/v7')
    False
    >>> platform_matches({'os': 'unknown', 'architecture': 'unknown'}, 'linux/arm64')
    False
    """
    parts = platform.split("/")
    if (entry_platform.get("os"), entry_platform.get("architecture")) != (parts[0], parts[1]):
        return False
    return len(parts) < 3 or entry_platform.get("variant") == parts[2]


def manifest_size(manifest: object, platform: str) -> int:
    """Download size of the image for the platform: config and layers of
    its manifest (docker manifest inspect --verbose: one entry, or a list
    for a multi-platform image)

    >>> entry = {'Descriptor': {'platform': {'os': 'linux', 'architecture': 'arm64'}},
    ...          'OCIManifest': {'config': {'size': 10}, 'layers': [{'size': 100}, {'size': 5}]}}
    >>> manifest_size([entry], 'linux/arm64')
    115
    >>> manifest_size(entry, 'linux/arm/v7')
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: no image for linux/arm/v7 in the registry
    """
    entries = manifest if isinstance(manifest, list) else [manifest]
    for entry in entries:
        descriptor = entry.get("Descriptor") or {}
        if not platform_matches(descriptor.get("platform") or {}, platform):
            continue
        image_manifest = entry.get("OCIManifest") or entry.get("SchemaV2Manifest") or {}
        layers = image_manifest.get("layers") or []
        config_size = int((image_manifest.get("config") or {}).get("size", 0))
        return config_size + sum(int(layer.get("size", 0)) for layer in layers)
    raise UserImageError(f"no image for {platform} in the registry")


def check_user(user: str) -> str:
    """
    >>> check_user('jdoe')
    'jdoe'
    >>> check_user('../root')
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: invalid user: '../root'
    """
    if not USER_RE.match(user):
        raise UserImageError(f"invalid user: {user!r}")
    return user


def check_flavour(flavour: str, flavours: dict[str, str]) -> str:
    """Platform of the flavour

    >>> check_flavour('jetson-orin', {'jetson-orin': 'linux/arm64'})
    'linux/arm64'
    >>> check_flavour('x86', {'jetson-orin': 'linux/arm64'})
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: unknown flavour: 'x86' (jetson-orin)
    """
    if not FLAVOUR_RE.match(flavour) or flavour not in flavours:
        raise UserImageError(f"unknown flavour: {flavour!r} ({', '.join(sorted(flavours))})")
    return flavours[flavour]


def registry_of(reference: str) -> str:
    """Registry of a reference, as docker resolves it

    >>> registry_of('jdoe/image:1.0')
    'docker.io'
    >>> registry_of('docker.io/jdoe/image:1.0')
    'docker.io'
    >>> registry_of('ghcr.io/jdoe/image')
    'ghcr.io'
    >>> registry_of('localhost:5000/image')
    'localhost:5000'
    """
    first, _, rest = reference.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        return first
    return DEFAULT_REGISTRY


def check_reference(reference: str, registries: list[str]) -> str:
    """
    >>> check_reference('docker.io/jdoe/image:1.0', ['docker.io'])
    'docker.io/jdoe/image:1.0'
    >>> check_reference('jdoe/image', ['docker.io'])
    'jdoe/image'
    >>> check_reference('ghcr.io/jdoe/image:1.0', ['docker.io'])
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: registry not allowed: 'ghcr.io' (docker.io)
    >>> check_reference('jdoe/image:1.0; reboot', ['docker.io'])
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: invalid image reference: 'jdoe/image:1.0; reboot'
    >>> check_reference('--help', ['docker.io'])
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: invalid image reference: '--help'
    """
    if len(reference) > 255 or not REFERENCE_RE.match(reference):
        raise UserImageError(f"invalid image reference: {reference!r}")
    registry = registry_of(reference)
    if registry not in registries:
        raise UserImageError(f"registry not allowed: {registry!r} ({', '.join(registries)})")
    return reference


def check_image(info: dict, platform: str, max_size: int) -> tuple[str, str]:
    """Version and base version of an inspected image

    >>> info = {'Id': 'sha256:' + 'a' * 64, 'Os': 'linux', 'Architecture': 'arm64',
    ...         'Size': 1000, 'Config': {'Labels': {BASE_VERSION_LABEL: '1.2.0'}}}
    >>> check_image(info, 'linux/arm64', 2000)
    ('aaaaaaaaaaaa', '1.2.0')
    >>> check_image(info, 'linux/arm/v7', 2000)
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: image platform linux/arm64, expected linux/arm/v7
    >>> check_image(info, 'linux/arm64', 999)
    Traceback (most recent call last):
    iotlab_user_image.ImageTooLarge: image too large: 1000 bytes, at most 999
    >>> check_image(dict(info, Config={'Labels': None}), 'linux/arm64', 2000)
    Traceback (most recent call last):
    iotlab_user_image.UserImageError: no org.iot-lab.linux-base.version label: build the image FROM an IoT-LAB open Linux image
    """
    image_id = info.get("Id", "")
    if not IMAGE_ID_RE.match(image_id):
        raise UserImageError(f"invalid image id: {image_id!r}")
    os_name, arch = platform.split("/")[:2]
    if (info.get("Os"), info.get("Architecture")) != (os_name, arch):
        raise UserImageError(
            f"image platform {info.get('Os')}/{info.get('Architecture')}, expected {platform}")
    size = int(info.get("Size", 0))
    if size > max_size:
        raise ImageTooLarge(f"image too large: {size} bytes, at most {max_size}")
    labels = (info.get("Config") or {}).get("Labels") or {}
    base_version = labels.get(BASE_VERSION_LABEL)
    if not base_version or not re.match(r"^[A-Za-z0-9_.+-]{1,64}$", base_version):
        raise UserImageError(
            f"no {BASE_VERSION_LABEL} label: build the image FROM an IoT-LAB open Linux image")
    return image_id.split(":")[1][:12], base_version


def load_config(path: str = CONFIG_PATH) -> dict:
    """Allowed registries, maximum image size, platform of each flavour"""
    with open(path, encoding="utf-8") as config_file:
        config = json.load(config_file)
    return {
        "registries": list(config["registries"]),
        "max_download_size": int(config["max_download_size"]),
        "max_size": int(config["max_size"]),
        "flavours": dict(config["flavours"]),
        "cache_max_images": int(config.get("cache_max_images", CACHE_MAX_IMAGES)),
        "cache_max_age_days": float(config.get("cache_max_age_days", CACHE_MAX_AGE_DAYS)),
        "experiments_rootfs_dir": str(config.get("experiments_rootfs_dir",
                                                 EXPERIMENTS_ROOTFS_DIR)),
    }


def docker(*args: str, stdout: Optional[int] = subprocess.PIPE) -> subprocess.CompletedProcess:
    """Run docker, raise UserImageError on failure"""
    proc = subprocess.run(["docker", *args], stdout=stdout, stderr=subprocess.PIPE,
                          text=True, check=False)
    if proc.returncode != 0:
        raise UserImageError(f"docker {args[0]}: {proc.stderr.strip()}")
    return proc


# Extended attributes restored from the images: file capabilities (ping) and
# user attributes
TAR_XATTRS = ("--xattrs", "--xattrs-include=security.capability",
              "--xattrs-include=user.*")


def unpack(reference: str, platform: str, dest: str) -> None:
    """Root filesystem of the image in dest (created, must not exist)"""
    os.makedirs(dest, mode=0o755)
    cid = docker("create", "--platform", platform, "--", reference, "/bin/true").stdout.strip()
    try:
        export = subprocess.Popen(["docker", "export", cid], stdout=subprocess.PIPE)
        assert export.stdout is not None
        tar = subprocess.run(
            ["tar", "-C", dest, "-xpf", "-", "--numeric-owner", *TAR_XATTRS],
            stdin=export.stdout, stderr=subprocess.PIPE, text=True, check=False)
        export.stdout.close()
        if export.wait() != 0 or tar.returncode != 0:
            raise UserImageError(f"unpacking {reference} failed: {tar.stderr.strip()}")
    finally:
        subprocess.run(["docker", "rm", "-f", cid], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)


HOSTS = b"127.0.0.1\tlocalhost\n::1\t\tlocalhost ip6-localhost ip6-loopback\n"


def export_fixup(root: str) -> None:
    """Remove the files written by Docker for the container, as the
    official images (deploy_rootfs_images export_fixup.yml), without
    following the links of the image: /etc must be a directory."""
    try:
        os.unlink(os.path.join(root, ".dockerenv"))
    except FileNotFoundError:
        pass
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        etc_fd = os.open(os.path.join(root, "etc"), flags)
    except OSError as err:
        raise UserImageError(f"/etc of the image is not a directory: {err}") from None
    try:
        for name in ("hostname", "hosts"):
            try:
                os.unlink(name, dir_fd=etc_fd)
            except FileNotFoundError:
                pass
        hosts_fd = os.open("hosts", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                           0o644, dir_fd=etc_fd)
        try:
            os.write(hosts_fd, HOSTS)
            os.fchown(hosts_fd, 0, 0)
        finally:
            os.close(hosts_fd)
    finally:
        os.close(etc_fd)


def check_download_size(reference: str, platform: str, max_size: int) -> int:
    """Size of the image in the registry, before pulling it"""
    manifest = json.loads(docker("manifest", "inspect", "--verbose", "--", reference).stdout)
    size = manifest_size(manifest, platform)
    if size > max_size:
        raise ImageTooLarge(f"image too large to download: {size} bytes, at most {max_size}")
    return size


def pull(user: str, exp_id: str, flavour: str, reference: str, config: dict,
         images_dir: str = USER_IMAGES_DIR) -> str:
    """Pull and unpack the image, return its version directory"""
    check_user(user)
    check_exp_id(exp_id)
    platform = check_flavour(flavour, config["flavours"])
    check_reference(reference, config["registries"])

    size = check_download_size(reference, platform, config["max_download_size"])
    LOGGER.info("%s: %s pull %s (%s, %d bytes)", user, exp_id, reference, platform, size)
    started = time.monotonic()
    docker("pull", "--quiet", "--platform", platform, "--", reference)
    LOGGER.info("%s: %s pulled in %.1fs", user, reference, time.monotonic() - started)
    keep = False
    try:
        info = json.loads(docker("image", "inspect", "--", reference).stdout)[0]
        version, base_version = check_image(info, platform, config["max_size"])

        flavour_dir = os.path.join(images_dir, user, exp_id, flavour)
        os.makedirs(flavour_dir, mode=0o700, exist_ok=True)
        version_dir = os.path.join(flavour_dir, version)
        # one unpack at a time (a second start of the experiment)
        with open(os.path.join(flavour_dir, ".lock"), "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if os.path.isfile(os.path.join(version_dir, ".complete")):
                LOGGER.info("%s: %s already unpacked: %s", user, reference, version_dir)
                keep = True
                return version_dir
            tmp = version_dir + ".tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            unpack(reference, platform, tmp)
            export_fixup(tmp)
            with open(os.path.join(tmp, ".base-version"), "w", encoding="utf-8") as out:
                out.write(base_version + "\n")
            with open(os.path.join(tmp, ".complete"), "w", encoding="utf-8") as out:
                out.write(f"{reference} {info['Id']}\n")
            shutil.rmtree(version_dir, ignore_errors=True)
            os.rename(tmp, version_dir)
        keep = True
    finally:
        if keep:
            # in the Docker cache of the host for the next pulls (gc)
            cache_touch(images_dir, reference)
        else:
            # refused or failed: not worth keeping
            docker_image_rm(reference)
    LOGGER.info("%s: %s unpacked: %s", user, reference, version_dir)
    return version_dir


def docker_image_rm(reference: str) -> bool:
    """Remove the reference from the Docker of the host (layers shared with
    other images stay), True if removed"""
    proc = subprocess.run(["docker", "image", "rm", "--", reference],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return proc.returncode == 0


def _cache_update(images_dir: str, update) -> dict:
    """Read, update and write the cache index under its lock"""
    os.makedirs(images_dir, mode=0o700, exist_ok=True)
    path = os.path.join(images_dir, CACHE_FILE)
    with open(path + ".lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as index_file:
                index = {str(ref): float(used) for ref, used in json.load(index_file).items()}
        except (FileNotFoundError, ValueError, AttributeError):
            index = {}
        update(index)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as index_file:
            json.dump(index, index_file, indent=1, sort_keys=True)
        os.rename(tmp, path)
    return index


def cache_touch(images_dir: str, reference: str, now: Optional[float] = None) -> None:
    """Record the use of an image kept in the Docker cache"""
    used = time.time() if now is None else now
    _cache_update(images_dir, lambda index: index.update({reference: used}))


def cache_expired(index: dict[str, float], now: float, max_images: int,
                  max_age_days: float) -> list[str]:
    """Images to remove: unused for max_age_days, then the least recently used
    beyond max_images

    >>> day = 86400
    >>> cache_expired({'a': 0, 'b': 9 * day, 'c': 10 * day}, 10 * day, 20, 7)
    ['a']
    >>> cache_expired({'a': 8 * day, 'b': 9 * day, 'c': 10 * day}, 10 * day, 2, 7)
    ['a']
    """
    expired = [ref for ref, used in index.items() if now - used > max_age_days * 86400]
    kept = sorted((used, ref) for ref, used in index.items() if ref not in expired)
    expired += [ref for _, ref in kept[:max(0, len(kept) - max_images)]]
    return sorted(expired, key=lambda ref: index[ref])


def gc(config: dict, images_dir: str = USER_IMAGES_DIR, now: Optional[float] = None) -> list[str]:
    """Remove the expired images of the cache from Docker, return them"""
    current = time.time() if now is None else now
    removed: list[str] = []

    def update(index: dict[str, float]) -> None:
        for ref in cache_expired(index, current, config["cache_max_images"],
                                 config["cache_max_age_days"]):
            # in use (an unpack in progress) or already gone: forgotten anyway,
            # an image still present is removed by the next pull of it
            docker_image_rm(ref)
            del index[ref]
            removed.append(ref)

    _cache_update(images_dir, update)
    for ref in removed:
        LOGGER.info("cache: removed %s", ref)
    return removed


def running_experiments(experiments_dir: str) -> set[str]:
    """Experiment ids with root filesystems (<exp_id>_<n>) in experiments_dir.
    OSError if it can't be listed: then nothing is known to be unused."""
    return {name.split("_")[0] for name in os.listdir(experiments_dir)
            if EXP_ID_RE.match(name.split("_")[0])}


def leftover_experiments(images_dir: str, running: set[str], now: float,
                         min_age: float = LEFTOVER_MIN_AGE) -> list[str]:
    """<user>/<exp_id> directories of the images of the experiments not
    running, older than min_age"""
    leftovers = []
    for user in sorted(os.listdir(images_dir)):
        user_dir = os.path.join(images_dir, user)
        # .docker-cache.json and its lock, never a link
        if user.startswith(".") or not os.path.isdir(user_dir) or os.path.islink(user_dir):
            continue
        for exp_id in sorted(os.listdir(user_dir)):
            exp_dir = os.path.join(user_dir, exp_id)
            if not EXP_ID_RE.match(exp_id) or exp_id in running:
                continue
            try:
                info = os.lstat(exp_dir)
            except FileNotFoundError:
                continue
            if now - info.st_mtime >= min_age:
                leftovers.append(exp_dir)
    return leftovers


def cleanup(config: dict, images_dir: str = USER_IMAGES_DIR,
            now: Optional[float] = None) -> list[str]:
    """Remove the images of the experiments that didn't stop cleanly,
    return their directories"""
    current = time.time() if now is None else now
    running = running_experiments(config["experiments_rootfs_dir"])
    removed = []
    for exp_dir in leftover_experiments(images_dir, running, current):
        # rmtree doesn't follow the links of the image
        shutil.rmtree(exp_dir, ignore_errors=True)
        if os.path.lexists(exp_dir):
            LOGGER.error("cleanup: %s not removed", exp_dir)
            continue
        try:
            os.rmdir(os.path.dirname(exp_dir))
        except OSError:
            pass  # other experiments of the user
        LOGGER.info("cleanup: removed %s, experiment not running", exp_dir)
        removed.append(exp_dir)
    return removed


def nfs_path(version_dir: str, images_dir: str = USER_IMAGES_DIR) -> str:
    """
    >>> nfs_path('/iotlab/data/user-images/jdoe/4242/jetson-orin/aaaaaaaaaaaa')
    '/iotlab/user-images/jdoe/4242/jetson-orin/aaaaaaaaaaaa'
    """
    return os.path.join(NFS_USER_IMAGES_DIR, os.path.relpath(version_dir, images_dir))


def setup_logging() -> None:
    """Log to syslog (journalctl -t iotlab-user-image) and stderr"""
    LOGGER.setLevel(logging.INFO)
    LOGGER.addHandler(logging.StreamHandler(sys.stderr))
    try:
        handler = logging.handlers.SysLogHandler(address="/dev/log")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("iotlab-user-image: %(message)s"))
    LOGGER.addHandler(handler)


def run_gc(config: dict) -> None:
    """gc and cleanup, a failure is logged only"""
    try:
        gc(config, USER_IMAGES_DIR)
    except (OSError, ValueError) as err:
        LOGGER.error("cache: gc failed: %s", err)
    try:
        cleanup(config, USER_IMAGES_DIR)
    except OSError as err:
        LOGGER.error("cleanup: nothing removed: %s", err)


def main(argv: list[str]) -> int:
    """pull and gc commands"""
    if argv[1:] == ["gc"]:
        setup_logging()
        try:
            config = load_config()
        except (OSError, ValueError, KeyError) as err:
            LOGGER.error("cache: %s", err)
            return 1
        run_gc(config)
        return 0
    if (len(argv) not in (6, 7) or argv[1] != "pull"
            or (len(argv) == 7 and not MAX_SIZE_RE.match(argv[6]))):
        print(USAGE.format(os.path.basename(argv[0])), file=sys.stderr)
        return 2
    setup_logging()
    user, exp_id, flavour, reference = argv[2:6]
    try:
        config = load_config()
    except (OSError, ValueError, KeyError) as err:
        LOGGER.error("%s: %s refused: %s", user, reference, err)
        return 1
    if len(argv) == 7:
        # the limit of the site manager, never above the one of the site
        config["max_size"] = min(config["max_size"], int(argv[6]))
    try:
        version_dir = pull(user, exp_id, flavour, reference, config)
    except ImageTooLarge as err:
        LOGGER.warning("%s: %s refused, default image: %s", user, reference, err)
        return EXIT_TOO_LARGE
    except (UserImageError, OSError, ValueError, KeyError) as err:
        LOGGER.error("%s: %s refused: %s", user, reference, err)
        return 1
    finally:
        run_gc(config)
    print(nfs_path(version_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
