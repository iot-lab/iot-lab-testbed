"""Gateways with several open nodes (Toulouse: a Raspberry Pi 3 with up to
four DWM boards on USB).

The inventory declares one node per open node. The open nodes of one
gateway share its MAC address (hwaddr): the physical gateway is the node
whose gw_detail is not "virtual" (or empty), the others are "virtual". The
gateway gets the address of the physical node from the DHCP server; its
configuration directory (<images>/<ip>/conf, /var/local/config on the
gateway) holds one subdirectory per open node, open_node<N>, and no
board_type at its top: the gateway code then starts one gateway server per
subdirectory (gateway-server-daemon, IOTLAB_GATEWAY_CFG_DIR), bound to its
ip, and gateway-server-network adds that address to eth0. serial_number
selects the open node of each instance (/dev/iotlab/tty_<serial>, adapter
serial of openocd).

The layout of iot-lab-dev (install_lib/utils/nfs.py,
setup_node_directory_multi_on), with the files the gateway code reads
today (site, gpios, streaming_url) in each subdirectory.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any

# gw_detail of the open nodes without a gateway of their own
VIRTUAL_DETAILS = ("virtual", "")


class MultiOpenNodesError(ValueError):
    """Inconsistent inventory of a gateway with several open nodes"""


def _is_virtual(node: dict[str, Any]) -> bool:
    return str(node.get("gw_detail") or "").strip().lower() in VIRTUAL_DETAILS


def _sort_group(mac: str, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The physical gateway first, then the open nodes by node id"""
    physical = [node for node in nodes if not _is_virtual(node)]
    if len(physical) > 1:
        names = ", ".join(node["hostname"] for node in physical)
        raise MultiOpenNodesError(
            f"MAC {mac}: several physical gateways ({names}), at most one may "
            "have a gw_detail other than virtual")
    by_id = sorted(nodes, key=lambda node: int(node["node_id"]))
    if not physical:
        return by_id
    return physical + [node for node in by_id if node is not physical[0]]


def multi_open_nodes(nodes: list[dict[str, Any]], site: str = "",
                     streaming_url: str = "") -> dict[str, Any]:
    """Gateways with several open nodes of a site.

    nodes: the gateway nodes of the site, each with hostname, ip_addr,
    hwaddr, node_id, gw_detail, board_type, cn_type, and optionally
    usbserial and gpios.

    Returns:
      groups: {ip of the gateway: [open nodes, the gateway first]}
      virtual_ips: the addresses of the other open nodes (no DHCP entry, no
        directory, no root filesystem of their own)
      files: [{path, content}] of the configuration subdirectories, paths
        relative to the images directory (<ip>/conf/open_node<N>/<key>)

    >>> nodes = [
    ...     {"hostname": "dwm1001-2", "ip_addr": "172.16.1.2", "hwaddr": "AA:00", "node_id": 2,
    ...      "gw_detail": "virtual", "board_type": "DWM1001", "cn_type": "no", "usbserial": "S2"},
    ...     {"hostname": "dwm1001-1", "ip_addr": "172.16.1.1", "hwaddr": "aa:00", "node_id": 1,
    ...      "gw_detail": "rpi3bplus", "board_type": "DWM1001", "cn_type": "no", "usbserial": "S1"},
    ...     {"hostname": "m3-3", "ip_addr": "172.16.1.3", "hwaddr": "bb:00", "node_id": 3,
    ...      "gw_detail": "", "board_type": "M3", "cn_type": "iotlab"}]
    >>> result = multi_open_nodes(nodes, "toulouse")
    >>> [node["hostname"] for node in result["groups"]["172.16.1.1"]]
    ['dwm1001-1', 'dwm1001-2']
    >>> result["virtual_ips"]
    ['172.16.1.2']
    >>> [f["path"] for f in result["files"] if f["path"].endswith("/ip")]
    ['172.16.1.1/conf/open_node1/ip', '172.16.1.1/conf/open_node2/ip']
    """
    by_mac: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for node in nodes:
        mac = str(node.get("hwaddr") or "").strip().lower()
        if mac:
            by_mac.setdefault(mac, []).append(node)

    groups: dict[str, list[dict[str, Any]]] = {}
    virtual_ips: list[str] = []
    files: list[dict[str, str]] = []
    for mac, members in by_mac.items():
        if len(members) < 2:
            continue
        members = _sort_group(mac, members)
        gateway_ip = members[0]["ip_addr"]
        groups[gateway_ip] = members
        virtual_ips.extend(node["ip_addr"] for node in members[1:])
        for index, node in enumerate(members, start=1):
            prefix = f"{gateway_ip}/conf/open_node{index}"
            entries = [
                ("hostname", node["hostname"]),
                ("board_type", node["board_type"]),
                ("control_node_type", node.get("cn_type") or "no"),
                ("ip", node["ip_addr"]),
            ]
            if site:
                entries.append(("site", site))
            if node.get("usbserial"):
                entries.append(("serial_number", str(node["usbserial"])))
            if node.get("gpios"):
                entries.append(("gpios", json.dumps(node["gpios"])))
            if streaming_url:
                entries.append(("streaming_url", streaming_url))
            files.extend({"path": f"{prefix}/{key}", "content": f"{value}\n"}
                         for key, value in entries)
    return {"groups": groups, "virtual_ips": sorted(virtual_ips), "files": files}


class FilterModule:  # pylint: disable=too-few-public-methods
    """Ansible filters of rootfs_images_nodes"""

    def filters(self) -> dict[str, Any]:
        return {"multi_open_nodes": multi_open_nodes}
