"""Tests of check_kernel.py, on small fixture archives.

    python3 -m pytest --doctest-modules tools/yocto_open
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from check_kernel import kernel_release, main, modules_release

KERNEL_DUNFELL = "uImage--5.4.114+gitAUTOINC+de968c0c35-r0-var-som-am35-20221007140106.bin"
KERNEL_WALNASCAR = "zImage-1-6.6.63+git0+52ff0d7571_e442e5c1ab-r0-raspberrypi3-20261130201440.bin"


def make_archive(path: Path, directories: list[str]) -> Path:
    """A gzip root archive holding the given directories and an etc file."""
    with tarfile.open(path, "w:gz") as tar:
        for name in ["./etc/"] + directories:
            info = tarfile.TarInfo(name.rstrip("/"))
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            tar.addfile(info)
        data = b"iotlab\n"
        info = tarfile.TarInfo("./etc/hostname")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return path


def test_kernel_release_dunfell() -> None:
    assert kernel_release(KERNEL_DUNFELL) == "5.4.114"


def test_kernel_release_walnascar() -> None:
    assert kernel_release(KERNEL_WALNASCAR) == "6.6.63"


def test_kernel_release_without_version() -> None:
    with pytest.raises(ValueError):
        kernel_release("uImage")


def test_modules_release() -> None:
    assert modules_release(["./etc/", "./lib/modules/6.6.63-v7/", "./lib/modules/6.6.63-v7/kernel/"]) == "6.6.63-v7"


def test_modules_release_usr_lib() -> None:
    assert modules_release(["usr/lib/modules/5.4.114", "usr/lib/modules/5.4.114/kernel"]) == "5.4.114"


def test_modules_release_none() -> None:
    assert modules_release(["./etc/", "./lib/firmware/"]) is None


def test_kernel_matches_modules_ok(tmp_path: Path) -> None:
    archive = make_archive(tmp_path / "rootfs.tar.gz", ["./lib/", "./lib/modules/", "./lib/modules/5.4.72/"])
    assert main([str(archive), "zImage-1-5.4.72+gitAUTOINC+5d52d9eea9-r0-raspberrypi3-1.bin"]) == 0


def test_kernel_matches_modules_mismatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    archive = make_archive(tmp_path / "rootfs.tar.gz", ["./lib/", "./lib/modules/", "./lib/modules/5.4.72/"])
    assert main([str(archive), "zImage-1-6.6.63+git0+x-r0-raspberrypi3-1.bin"]) == 1
    err = capsys.readouterr().err
    assert "6.6.63" in err
    assert "5.4.72" in err


def test_kernel_matches_modules_longer_release(tmp_path: Path) -> None:
    # 5.4.1 is a string prefix of 5.4.114 but another release
    archive = make_archive(tmp_path / "rootfs.tar.gz", ["./lib/", "./lib/modules/", "./lib/modules/5.4.114/"])
    assert main([str(archive), "uImage--5.4.1+gitAUTOINC+x-r0-var-som-am35-1.bin"]) == 1


def test_archive_without_modules(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    archive = make_archive(tmp_path / "rootfs.tar.gz", ["./lib/"])
    assert main([str(archive), KERNEL_WALNASCAR]) == 0
    assert "warning" in capsys.readouterr().err


def test_archive_without_modules_same_build(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # dunfell A8: no modules, kernel and image of the same bitbake run
    archive = make_archive(tmp_path / "iotlab-image-open-a8-var-som-am35-20221007140106.rootfs.tar.gz", ["./lib/"])
    assert main([str(archive), KERNEL_DUNFELL]) == 0
    assert capsys.readouterr().err == ""


def test_archive_without_modules_other_build(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # kernel reused from the sstate cache by a later image build
    archive = make_archive(tmp_path / "iotlab-image-open-a8-var-som-am35-20221008000000.rootfs.tar.gz", ["./lib/"])
    assert main([str(archive), KERNEL_DUNFELL]) == 0
    err = capsys.readouterr().err
    assert "warning" in err
    assert "20221008000000" in err
    assert "5.4.114" in err


def test_kernel_link_without_version(tmp_path: Path) -> None:
    archive = make_archive(tmp_path / "rootfs.tar.gz", ["./lib/", "./lib/modules/", "./lib/modules/6.6.63-v7/"])
    assert main([str(archive), "zImage"]) == 1


def test_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage" in capsys.readouterr().err
