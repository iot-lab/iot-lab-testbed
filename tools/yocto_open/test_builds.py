"""Tests of the build directories of the Yocto open images: names and
cleanup rule (filter plugin of site/host/upload_yocto).

    python3 -m pytest --doctest-modules tools/yocto_open
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "roles/site/host/upload_yocto/filter_plugins/yocto_open.py"
_spec = importlib.util.spec_from_file_location("yocto_open_filters", PLUGIN)
assert _spec is not None and _spec.loader is not None
yocto_open = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(yocto_open)

OLD = "a8.iotlab-image-open-a8-var-som-am35-20221007140106"
NEW = "a8.iotlab-image-open-a8-var-som-am35-20221110080000"
OTHER = "a8.iotlab-image-open-a8-var-som-am35-20221001000000"


def test_build_name_dunfell() -> None:
    assert yocto_open.build_name("a8", "iotlab-image-open-a8-var-som-am35-20221007140106.rootfs.tar.gz") == OLD


def test_build_name_walnascar() -> None:
    assert (yocto_open.build_name("rpi3", "/x/iotlab-image-open-rpi3-raspberrypi3.rootfs-20261203101738.tar.gz")
            == "rpi3.iotlab-image-open-rpi3-raspberrypi3-20261203101738")


def test_removable_unused_old_builds() -> None:
    assert yocto_open.removable_builds([OLD, NEW, OTHER], NEW, [], "walnascar") == [OTHER, OLD]


def test_removable_keeps_current() -> None:
    assert yocto_open.removable_builds([NEW], NEW, [], "walnascar") == []


def test_removable_keeps_build_of_a_running_node() -> None:
    links = [f"yocto/walnascar/{OLD}", "oci/open/debian-armhf/0123456789ab/a8"]
    assert yocto_open.removable_builds([OLD, NEW, OTHER], NEW, links, "walnascar") == [OTHER]


def test_removable_absolute_and_nested_links() -> None:
    links = [f"/iotlab/data/images/yocto/walnascar/{OLD}/", f"../images/yocto/walnascar/{OTHER}/uImage"]
    assert yocto_open.removable_builds([OLD, NEW, OTHER], NEW, links, "walnascar") == []


def test_removable_other_distro_link_does_not_keep() -> None:
    links = [f"yocto/dunfell/{OLD}"]
    assert yocto_open.removable_builds([OLD, NEW], NEW, links, "walnascar") == [OLD]


def test_removable_prefix_name_does_not_keep() -> None:
    links = [f"yocto/walnascar/{OLD}x"]
    assert yocto_open.removable_builds([OLD, NEW], NEW, links, "walnascar") == [OLD]


def test_removable_without_current_keeps_everything() -> None:
    # no link in place (first upload failed): nothing is removed
    assert yocto_open.removable_builds([OLD, NEW], "", [], "walnascar") == []
