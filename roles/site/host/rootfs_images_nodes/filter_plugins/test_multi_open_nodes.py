"""Tests of the multi_open_nodes filter (gateways with several open nodes)"""

import json

import pytest

from multi_open_nodes import MultiOpenNodesError, multi_open_nodes


def node(node_id, detail="virtual", mac="b8:27:eb:00:00:01", **extra):
    values = {
        "hostname": f"dwm1001-{node_id}", "ip_addr": f"172.16.30.{node_id}",
        "hwaddr": mac, "node_id": node_id, "gw_detail": detail,
        "board_type": "DWM1001", "cn_type": "no", "usbserial": f"00076{node_id:07d}",
    }
    values.update(extra)
    return values


def files(result):
    return {f["path"]: f["content"] for f in result["files"]}


def test_physical_gateway_first_then_node_id():
    result = multi_open_nodes([node(3), node(4, "rpi3bplus"), node(2), node(1)], "toulouse")
    assert [n["node_id"] for n in result["groups"]["172.16.30.4"]] == [4, 1, 2, 3]
    assert result["virtual_ips"] == ["172.16.30.1", "172.16.30.2", "172.16.30.3"]


def test_layout_of_iot_lab_dev():
    result = multi_open_nodes([node(1, "rpi3bplus"), node(2)], "toulouse")
    assert files(result) == {
        "172.16.30.1/conf/open_node1/hostname": "dwm1001-1\n",
        "172.16.30.1/conf/open_node1/board_type": "DWM1001\n",
        "172.16.30.1/conf/open_node1/control_node_type": "no\n",
        "172.16.30.1/conf/open_node1/ip": "172.16.30.1\n",
        "172.16.30.1/conf/open_node1/site": "toulouse\n",
        "172.16.30.1/conf/open_node1/serial_number": "000760000001\n",
        "172.16.30.1/conf/open_node2/hostname": "dwm1001-2\n",
        "172.16.30.1/conf/open_node2/board_type": "DWM1001\n",
        "172.16.30.1/conf/open_node2/control_node_type": "no\n",
        "172.16.30.1/conf/open_node2/ip": "172.16.30.2\n",
        "172.16.30.1/conf/open_node2/site": "toulouse\n",
        "172.16.30.1/conf/open_node2/serial_number": "000760000002\n",
    }


def test_empty_detail_is_virtual():
    result = multi_open_nodes([node(5, ""), node(6, "rpi3bplus")])
    assert list(result["groups"]) == ["172.16.30.6"]


def test_no_physical_gateway_lowest_node_id():
    result = multi_open_nodes([node(8), node(7)])
    assert list(result["groups"]) == ["172.16.30.7"]


def test_two_physical_gateways_refused():
    with pytest.raises(MultiOpenNodesError, match="several physical gateways"):
        multi_open_nodes([node(1, "rpi3bplus"), node(2, "rpi3bplus")])


def test_single_open_node_gateways_untouched():
    result = multi_open_nodes([node(1, "rpi3bplus", mac="aa:00"), node(2, "rpi3bplus", mac="bb:00"),
                               node(3, mac="")])
    assert result == {"groups": {}, "virtual_ips": [], "files": []}


def test_mac_case_and_optional_files():
    gpios = [{"name": "gpio0", "source": "gateway", "line": "GPIO23"}]
    result = multi_open_nodes([node(1, "rpi3bplus", mac="B8:27:EB:00:00:01", gpios=gpios),
                               node(2, usbserial="")])
    found = files(result)
    assert json.loads(found["172.16.30.1/conf/open_node1/gpios"]) == gpios
    assert "172.16.30.1/conf/open_node2/serial_number" not in found
    assert "172.16.30.1/conf/open_node1/site" not in found
