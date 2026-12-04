"""Tests of the network check of the sudo wrappers (ethos_uhcpd.py,
tunslip6.py), the routes of the host mocked.

    python3 -m pytest --doctest-modules tools/iotlabsudo
"""

import ipaddress

import pytest

from iotlabsudo import ipv6

ROUTES = [
    # another user (tap of ethos_uhcpd.py)
    '2001:db8:0:1::/64',
    # network and address of the host
    '2001:db8:0:a::/64',
    '2001:db8:0:a::1/128',
    # wider routes
    '2001:db8::/48',
    'fe80::/64',
    'ff00::/8',
]


@pytest.fixture(autouse=True)
def fixture_routes(monkeypatch):
    monkeypatch.setattr(
        ipv6, '_used_routes',
        lambda: [ipaddress.IPv6Network(r) for r in ROUTES])


@pytest.mark.parametrize('network', [
    '2001:db8:0:1::/64',
    '2001:db8:0:a::/64',
])
def test_network_in_use(network):
    with pytest.raises(ValueError, match='overlapping'):
        ipv6.check_network_is_free(network)


def test_network_free():
    # inside the wider 2001:db8::/48
    ipv6.check_network_is_free('2001:db8:0:2::/64')
    ipv6.check_network_is_free('fd00:0:0:1::/64')


@pytest.mark.parametrize('network, message', [
    ('2001:db8:0:2::/48', 'Prefix length'),
    ('fe80::/64', 'Unauthorized'),
])
def test_network_invalid(network, message):
    with pytest.raises(ValueError, match=message):
        ipv6.check_network_is_free(network)


def test_used_routes_of_host(monkeypatch):
    """The routes of the host are read without error."""
    monkeypatch.undo()
    assert all(r.prefixlen > 0 for r in ipv6._used_routes())
