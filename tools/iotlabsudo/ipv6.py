#! /usr/bin/env python3

"""
IPv6 validation.
Tells wether an IPv6 network can be used by an user
"""

import sys

import ipaddress


# http://www.iana.org/assignments/ipv6-address-space/
ALLOWED_NETWORKS = (
    # Global Unicast addresses
    ipaddress.IPv6Network('2000::/3'),
    # Reserved by IETF, used in contiki examples
    ipaddress.IPv6Network('a000::/3'),
    # Unique Local Address (ULA), used in contiki examples too
    ipaddress.IPv6Network('fd00::/8'),
)


def check_network_is_free(network_str, prefixlen=64):
    """
    Test if given network can be used

    Sub networks of following networks are authorized
        '2000::/3'  # Global Unicast Addresses
        'a000::/3'  # Reserved by IETF and used in contiki examples

    Check that the network is not used by anyone

    :raises: ValueError on invalid network
    """

    network = ipaddress.IPv6Network(network_str, strict=False)

    # Validate prefix length
    _check_network_prefix_len(network, prefixlen)

    # Network is allowed
    if not _network_in_networks(network, ALLOWED_NETWORKS):
        err = 'Unauthorized network, should be in {!r}'
        raise ValueError(err.format(ALLOWED_NETWORKS))

    # Detect if route is already used
    overlapping = _overlapping_routes(network, _used_routes())
    if overlapping:
        err = 'Network overlapping with routes:{0}'
        routes_str = '.'.join(['\n\t{0}'.format(r) for r in overlapping])
        raise ValueError(err.format(routes_str))


def _overlapping_routes(network, routes):
    """Routes inside `network` or equal to it: the route of another user,
    a network of the host, an address of the host.

    A wider route (default route, route of an aggregate) contains the
    networks of the users: the more specific route of a user takes
    precedence, it is not an overlap.

    (`network in route` is always False for two networks.)

    >>> net = ipaddress.IPv6Network('2001:db8:0:1::/64')
    >>> routes = [ipaddress.IPv6Network(r) for r in (
    ...     '2001:db8:0:1::/64', '2001:db8:0:1::42/128', '2001:db8:0:2::/64',
    ...     '2001:db8::/48', 'fe80::/64', 'ff00::/8')]
    >>> _overlapping_routes(net, routes)
    [IPv6Network('2001:db8:0:1::/64'), IPv6Network('2001:db8:0:1::42/128')]
    >>> _overlapping_routes(ipaddress.IPv6Network('2001:db8:0:3::/64'), routes)
    []
    """
    return [r for r in routes if r.subnet_of(network)]


def _check_network_prefix_len(network, prefixlen=64):
    if prefixlen is None:
        return network

    if network.prefixlen == prefixlen:
        return network

    err = 'Prefix length should be {0} != {1}'
    raise ValueError(err.format(prefixlen, network.prefixlen))


def _network_in_networks(network, networks):
    for _net in networks:
        if network.subnet_of(_net):
            return True
    return False


def _used_routes():
    """Return currently used routes.

    Reads routes from '/proc/net/ipv6_route' and remove empty ones.
    """
    routes_str = open('/proc/net/ipv6_route').readlines()
    routes = [ipv6network_from_route_entry(r) for r in routes_str]
    routes = [r for r in routes if r.prefixlen != 0]
    return routes


def ipv6network_from_route_entry(routes_proc_line):
    """Extract IPv6 address from '/proc/net/ipv6_route' formatted line.

    :param routes_proc_line: Format 'fe80000000000000868f69fffef12427 80 ...'

    >>> ipv6network_from_route_entry('20010db8000031bf0000000000000000 40 ...')
    IPv6Network('2001:db8:0:31bf::/64')

    >>> ipv6network_from_route_entry('20010db8000031bf0000000000000000 80 ...')
    IPv6Network('2001:db8:0:31bf::/128')

    >>> ipv6network_from_route_entry('acdc0000000000000000000000000000 40 ...')
    IPv6Network('acdc::/64')
    """
    address_str, netmask_str = routes_proc_line.split(' ')[:2]

    # IPv6Network requires address with ':'
    address = ipaddress.IPv6Address(int(address_str, 16)).compressed
    netmask = int(netmask_str, 16)

    return ipaddress.IPv6Network('{0}/{1}'.format(address, netmask))


def main():
    """Verify if given address can be used."""
    usage = 'Usage: %s <ipv6_address/prefix_len>\n' % sys.argv[0]

    try:
        network = sys.argv[1]
        check_network_is_free(network)
    except IndexError:
        print(usage, file=sys.stderr)
        sys.exit(1)
    except ValueError as err:
        print('Invalid prefix: {0}'.format(err), file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    sys.exit(main())
