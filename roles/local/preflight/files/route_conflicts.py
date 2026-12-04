#!/usr/bin/env python3
"""Routes of this machine that overlap the networks of the local testbed.

Usage: route_conflicts.py <ignored device>... -- <network>...

Prints one line per conflicting route (network, route, device), nothing
when there is none. The default routes and the routes of the ignored
devices (the bridges of the testbed, on a rerun) don't count.

>>> conflicts([{'dst': 'default', 'dev': 'wlp0s20f3'},
...            {'dst': '192.168.0.0/24', 'dev': 'wlp0s20f3'},
...            {'dst': '172.16.200.0/21', 'dev': 'br-iotlab-nodes'},
...            {'dst': '10.8.0.1', 'dev': 'tun0'}],
...           ['br-iotlab-nodes'], ['192.168.0.0/24', '172.16.200.0/21', '10.0.200.0/21'])
['192.168.0.0/24 192.168.0.0/24 wlp0s20f3']
"""

import ipaddress
import json
import subprocess
import sys


def conflicts(routes: list[dict], ignored: list[str], networks: list[str]) -> list[str]:
    """Routes overlapping the networks"""
    result = []
    for route in routes:
        if route.get("dst", "default") == "default" or route.get("dev") in ignored:
            continue
        try:
            dst = ipaddress.ip_network(route["dst"], strict=False)
        except ValueError:
            continue
        for network in networks:
            if dst.overlaps(ipaddress.ip_network(network)):
                result.append(f"{network} {route['dst']} {route.get('dev', '')}")
    return result


def main(argv: list[str]) -> int:
    sep = argv.index("--")
    routes = json.loads(subprocess.run(["ip", "-j", "-4", "route", "show", "table", "all"],
                                       check=True, capture_output=True, text=True).stdout)
    for line in conflicts(routes, argv[1:sep], argv[sep + 1:]):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
