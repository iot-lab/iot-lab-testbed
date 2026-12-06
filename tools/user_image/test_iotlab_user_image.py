"""Tests of iotlab_user_image.py, without docker: docker and tar are mocked.

    python3 -m pytest --doctest-modules tools/user_image
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

import iotlab_user_image as tool

IMAGE_ID = "sha256:" + "ab" * 32
CONFIG = {
    "registries": ["docker.io"],
    "max_download_size": 500,
    "max_size": 1000,
    "flavours": {"jetson-orin": "linux/arm64"},
    "cache_max_images": 20,
    "cache_max_age_days": 7,
    "experiments_rootfs_dir": "/nonexistent",
}


def inspect(**changes: object) -> dict:
    """docker image inspect output of a valid image"""
    info = {"Id": IMAGE_ID, "Os": "linux", "Architecture": "arm64", "Size": 100,
            "Config": {"Labels": {tool.BASE_VERSION_LABEL: "1.2.0"}}}
    info.update(changes)
    return info


class FakeDocker:
    """docker and the unpack, mocked: commands run and inspected image"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.info = inspect()
        self.layers = [100, 200]

    def docker(self, *args: str, stdout: object = None) -> subprocess.CompletedProcess:
        """docker command, image inspect returns self.info"""
        self.calls.append(args)
        out = ""
        if args[:2] == ("image", "inspect"):
            out = json.dumps([self.info])
        if args[0] == "manifest":
            out = json.dumps([{
                "Descriptor": {"platform": {"os": "linux", "architecture": "arm64"}},
                "OCIManifest": {"config": {"size": 1},
                                "layers": [{"size": size} for size in self.layers]}}])
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    def unpack(self, reference: str, platform: str, dest: str) -> None:
        """Files of a container export"""
        self.calls.append(("unpack", reference, platform))
        os.makedirs(os.path.join(dest, "etc"))
        for name in (".dockerenv", "etc/hostname", "etc/hosts"):
            Path(dest, name).write_text("")

    def run(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        """subprocess.run: docker image rm"""
        self.calls.append(("rm", *argv))
        return subprocess.CompletedProcess(argv, 0)


@pytest.fixture(name="docker")
def fixture_docker(monkeypatch: pytest.MonkeyPatch) -> FakeDocker:
    """Mocked docker"""
    fake = FakeDocker()
    monkeypatch.setattr(tool, "docker", fake.docker)
    monkeypatch.setattr(tool, "unpack", fake.unpack)
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: None)
    return fake


def test_pull(tmp_path: Path, docker: FakeDocker) -> None:
    """Pulled for the platform, unpacked, docker image kept in the cache"""
    version_dir = tool.pull("jdoe", "4242", "jetson-orin", "docker.io/jdoe/image:1", CONFIG,
                            str(tmp_path))
    assert version_dir == str(tmp_path / "jdoe" / "4242" / "jetson-orin" / "abababababab")
    root = Path(version_dir)
    assert (root / ".base-version").read_text() == "1.2.0\n"
    assert (root / ".complete").read_text() == f"docker.io/jdoe/image:1 {IMAGE_ID}\n"
    assert not (root / ".dockerenv").exists()
    assert not (root / "etc" / "hostname").exists()
    assert (root / "etc" / "hosts").read_bytes() == tool.HOSTS
    commands = docker.calls
    assert commands[0] == ("manifest", "inspect", "--verbose", "--", "docker.io/jdoe/image:1")
    assert commands[1] == ("pull", "--quiet", "--platform", "linux/arm64", "--",
                           "docker.io/jdoe/image:1")
    assert ("unpack", "docker.io/jdoe/image:1", "linux/arm64") in commands
    assert not [call for call in commands if call[0] == "rm"]
    index = json.loads((tmp_path / tool.CACHE_FILE).read_text())
    assert list(index) == ["docker.io/jdoe/image:1"]
    assert tool.nfs_path(version_dir, str(tmp_path)) == (
        "/iotlab/user-images/jdoe/4242/jetson-orin/abababababab")


def test_pull_already_unpacked(tmp_path: Path, docker: FakeDocker) -> None:
    """A complete version is not unpacked again"""
    tool.pull("jdoe", "4242", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    tool.pull("jdoe", "4242", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    assert len([call for call in docker.calls if call[0] == "unpack"]) == 1


@pytest.mark.parametrize("changes,error", [
    ({"Architecture": "arm"}, "image platform linux/arm"),
    ({"Size": 1001}, "image too large: 1001 bytes"),
    ({"Config": {}}, "no org.iot-lab.linux-base.version label"),
])
def test_pull_refused(tmp_path: Path, docker: FakeDocker, changes: dict, error: str) -> None:
    """Nothing unpacked, the pulled image removed"""
    docker.info = inspect(**changes)
    with pytest.raises(tool.UserImageError, match=error):
        tool.pull("jdoe", "4242", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    assert not [call for call in docker.calls if call[0] == "unpack"]
    assert docker.calls[-1][:4] == ("rm", "docker", "image", "rm")


def test_pull_invalid_arguments(tmp_path: Path, docker: FakeDocker) -> None:
    """Nothing pulled"""
    with pytest.raises(tool.UserImageError, match="invalid user"):
        tool.pull("../jdoe", "4242", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    with pytest.raises(tool.UserImageError, match="unknown flavour"):
        tool.pull("jdoe", "4242", "debian-armhf", "jdoe/image:1", CONFIG, str(tmp_path))
    with pytest.raises(tool.UserImageError, match="registry not allowed"):
        tool.pull("jdoe", "4242", "jetson-orin", "quay.io/jdoe/image:1", CONFIG, str(tmp_path))
    with pytest.raises(tool.UserImageError, match="invalid experiment id"):
        tool.pull("jdoe", "42/..", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    assert docker.calls == []


def test_pull_too_large_download(tmp_path: Path, docker: FakeDocker) -> None:
    """Larger than max_download_size in the registry: not pulled"""
    docker.layers = [300, 300]
    with pytest.raises(tool.ImageTooLarge, match="too large to download: 601 bytes"):
        tool.pull("jdoe", "4242", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    assert [call[0] for call in docker.calls] == ["manifest"]


def test_main_too_large(tmp_path: Path, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch,
                        capsys: pytest.CaptureFixture[str]) -> None:
    """Exit 3, nothing on stdout: the default image is used"""
    docker.layers = [1000]
    monkeypatch.setattr(tool, "load_config", lambda: CONFIG)
    monkeypatch.setattr(tool, "USER_IMAGES_DIR", str(tmp_path))
    assert tool.main(["iotlab-user-image", "pull", "jdoe", "4242", "jetson-orin",
                      "jdoe/image:1"]) == tool.EXIT_TOO_LARGE
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("max_size, expected", [("99", 99), ("1000", 1000), ("5000", 1000)])
def test_main_max_size(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
                       max_size: str, expected: int) -> None:
    """The max size argument lowers the one of the configuration (1000),
    never raises it"""
    pulls: list[dict] = []

    def pull(user: str, exp_id: str, flavour: str, reference: str, config: dict) -> str:
        pulls.append(config)
        return "/iotlab/data/user-images/jdoe/4242/jetson-orin/abababababab"

    monkeypatch.setattr(tool, "load_config", lambda: dict(CONFIG))
    monkeypatch.setattr(tool, "pull", pull)
    monkeypatch.setattr(tool, "run_gc", lambda config: None)
    assert tool.main(["iotlab-user-image", "pull", "jdoe", "4242", "jetson-orin",
                      "jdoe/image:1", max_size]) == 0
    assert pulls[0]["max_size"] == expected
    assert capsys.readouterr().out == "/iotlab/user-images/jdoe/4242/jetson-orin/abababababab\n"


def test_main_max_size_too_large(docker: FakeDocker,
                                 monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    """An image of 100 bytes above the max size: exit 3, the sizes on
    stderr"""
    monkeypatch.setattr(tool, "load_config", lambda: dict(CONFIG))
    monkeypatch.setattr(tool, "run_gc", lambda config: None)
    assert tool.main(["iotlab-user-image", "pull", "jdoe", "4242", "jetson-orin",
                      "jdoe/image:1", "99"]) == tool.EXIT_TOO_LARGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "image too large: 100 bytes, at most 99" in captured.err


@pytest.mark.parametrize("max_size", ["0", "-1", "6G", "1" * 21])
def test_main_max_size_invalid(capsys: pytest.CaptureFixture[str], max_size: str) -> None:
    """An invalid max size: usage, exit 2"""
    assert tool.main(["iotlab-user-image", "pull", "jdoe", "4242", "jetson-orin",
                      "jdoe/image:1", max_size]) == 2
    assert "usage: iotlab-user-image pull" in capsys.readouterr().err


def test_export_fixup_etc_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """/etc as a link is refused, the link target is not touched"""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "hosts").write_text("site\n")
    root = tmp_path / "root"
    root.mkdir()
    (root / "etc").symlink_to(outside)
    with pytest.raises(tool.UserImageError, match="not a directory"):
        tool.export_fixup(str(root))
    assert (outside / "hosts").read_text() == "site\n"


def test_export_fixup_hosts_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """/etc/hosts as a link is replaced, its target is not written"""
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: None)
    outside = tmp_path / "outside"
    outside.write_text("site\n")
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc" / "hosts").symlink_to(outside)
    tool.export_fixup(str(root))
    assert outside.read_text() == "site\n"
    assert not (root / "etc" / "hosts").is_symlink()
    assert (root / "etc" / "hosts").read_bytes() == tool.HOSTS


def test_main_usage(capsys: pytest.CaptureFixture[str]) -> None:
    """Wrong arguments: usage, exit 2"""
    assert tool.main(["iotlab-user-image", "pull", "jdoe", "jetson-orin", "jdoe/image:1"]) == 2
    assert "usage: iotlab-user-image pull" in capsys.readouterr().err


def test_pull_refused_removes_image(tmp_path: Path, docker: FakeDocker) -> None:
    """A refused image is not kept in the cache"""
    docker.info = inspect(Architecture="arm")
    with pytest.raises(tool.UserImageError):
        tool.pull("jdoe", "4242", "jetson-orin", "jdoe/image:1", CONFIG, str(tmp_path))
    assert docker.calls[-1] == ("rm", "docker", "image", "rm", "--", "jdoe/image:1")
    assert not (tmp_path / tool.CACHE_FILE).exists()


def test_gc(tmp_path: Path, docker: FakeDocker) -> None:
    """Only the expired user images are removed, by age then by count"""
    day = 86400
    for ref, used in (("old", 0), ("a", 8 * day), ("b", 9 * day), ("c", 10 * day)):
        tool.cache_touch(str(tmp_path), ref, used)
    config = dict(CONFIG, cache_max_images=2)
    assert tool.gc(config, str(tmp_path), now=10 * day) == ["old", "a"]
    assert [call[-1] for call in docker.calls if call[0] == "rm"] == ["old", "a"]
    index = json.loads((tmp_path / tool.CACHE_FILE).read_text())
    assert sorted(index) == ["b", "c"]


def test_gc_corrupted_index(tmp_path: Path, docker: FakeDocker) -> None:
    """A broken index is reset, never removes anything"""
    (tmp_path / tool.CACHE_FILE).write_text("not json")
    assert tool.gc(CONFIG, str(tmp_path)) == []
    assert docker.calls == []


def test_main_gc(tmp_path: Path, docker: FakeDocker, monkeypatch: pytest.MonkeyPatch) -> None:
    """gc command"""
    monkeypatch.setattr(tool, "load_config", lambda: dict(CONFIG, cache_max_images=0))
    monkeypatch.setattr(tool, "USER_IMAGES_DIR", str(tmp_path))
    tool.cache_touch(str(tmp_path), "jdoe/image:1")
    assert tool.main(["iotlab-user-image", "gc"]) == 0
    assert docker.calls[-1][-1] == "jdoe/image:1"


def make_image(images_dir: Path, user: str, exp_id: str, age: float) -> Path:
    """Unpacked image of an experiment, its directory dated age seconds ago"""
    exp_dir = images_dir / user / exp_id
    version_dir = exp_dir / "jetson-orin" / "aaaaaaaaaaaa"
    (version_dir / "bin").mkdir(parents=True)
    (version_dir / "bin" / "sh").write_text("")
    # a link of the image to outside, never followed
    (version_dir / "etc").symlink_to("/etc")
    when = 100000 - age
    os.utime(exp_dir, (when, when))
    return exp_dir


def test_cleanup(tmp_path: Path) -> None:
    """Images of the experiments not running and older than an hour only"""
    images = tmp_path / "user-images"
    experiments = tmp_path / "experiments-rootfs"
    (experiments / "42_0").mkdir(parents=True)
    (experiments / "42_1").mkdir()
    running = make_image(images, "jdoe", "42", 86400)
    leftover = make_image(images, "jdoe", "41", 86400)
    recent = make_image(images, "jdoe", "43", 600)
    other = make_image(images, "alice", "40", 7200)
    (images / tool.CACHE_FILE).write_text("{}")
    (images / "jdoe" / "not-an-id").mkdir()
    config = dict(CONFIG, experiments_rootfs_dir=str(experiments))

    assert tool.cleanup(config, str(images), now=100000) == [str(other), str(leftover)]
    assert running.exists() and recent.exists()
    assert not leftover.exists() and not other.exists()
    # alice had no other experiment, jdoe has
    assert not (images / "alice").exists()
    assert (images / tool.CACHE_FILE).exists()
    assert Path("/etc").exists()


def test_cleanup_experiments_unknown(tmp_path: Path) -> None:
    """The running experiments can't be listed: nothing is removed"""
    images = tmp_path / "user-images"
    leftover = make_image(images, "jdoe", "41", 86400)
    config = dict(CONFIG, experiments_rootfs_dir=str(tmp_path / "missing"))
    with pytest.raises(OSError):
        tool.cleanup(config, str(images), now=100000)
    tool.USER_IMAGES_DIR, saved = str(images), tool.USER_IMAGES_DIR
    try:
        tool.run_gc(config)
    finally:
        tool.USER_IMAGES_DIR = saved
    assert leftover.exists()


def test_cleanup_not_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A directory that can't be removed is reported, not counted"""
    images = tmp_path / "user-images"
    experiments = tmp_path / "experiments-rootfs"
    experiments.mkdir()
    make_image(images, "jdoe", "41", 86400)
    monkeypatch.setattr(tool.shutil, "rmtree", lambda path, ignore_errors: None)
    config = dict(CONFIG, experiments_rootfs_dir=str(experiments))
    assert tool.cleanup(config, str(images), now=100000) == []


def test_load_config_experiments_dir(tmp_path: Path) -> None:
    """Default directory of the experiment root filesystems"""
    path = tmp_path / "user-image.json"
    config = {key: value for key, value in CONFIG.items() if key != "experiments_rootfs_dir"}
    path.write_text(json.dumps(config))
    assert tool.load_config(str(path))["experiments_rootfs_dir"] == tool.EXPERIMENTS_ROOTFS_DIR


def test_unpack_xattrs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """tar restores the file capabilities and user attributes only, not the
    trusted ones (overlayfs metadata)"""
    calls: list[list[str]] = []

    class Export:  # pylint: disable=too-few-public-methods
        """docker export"""
        stdout = open(os.devnull, "rb")  # pylint: disable=consider-using-with

        def __init__(self, argv: list[str], **kwargs: object) -> None:
            calls.append(argv)

        @staticmethod
        def wait() -> int:
            """exit status"""
            return 0

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stderr="")

    monkeypatch.setattr(tool, "docker", lambda *args, **kwargs:
                        subprocess.CompletedProcess(args, 0, stdout="cid\n"))
    monkeypatch.setattr(subprocess, "Popen", Export)
    monkeypatch.setattr(subprocess, "run", run)
    tool.unpack("jdoe/image:1", "linux/arm64", str(tmp_path / "root"))
    Export.stdout.close()
    tar = next(argv for argv in calls if argv[0] == "tar")
    xattrs = [arg for arg in tar if arg.startswith("--xattrs")]
    assert xattrs == ["--xattrs", "--xattrs-include=security.capability",
                      "--xattrs-include=user.*"]
    assert calls[-1][:3] == ["docker", "rm", "-f"]


def test_running_experiments(tmp_path: Path) -> None:
    """The disks of the experiments (<exp_id>/, <exp_id>.img), the roots of
    before the disks (<exp_id>_<n>), not the idle roots nor the lock"""
    for name in ("42", "43_0", "idle"):
        (tmp_path / name).mkdir()
    for name in ("42.img", ".disks.lock"):
        (tmp_path / name).write_text("")
    assert tool.running_experiments(str(tmp_path)) == {"42", "43"}
