from fabricgym.workloads import endpoints

from fabricgym_otg.ccl._addressing import PortAddress, resolve_address

from .conftest import make_host, make_topology


def test_declared_link_uses_peer_port_as_gateway(routed_two_hosts):
    eps, topo = routed_two_hosts
    assert resolve_address(eps[0], topo) == PortAddress("10.21.1.2", 30, "10.21.1.1")
    assert resolve_address(eps[1], topo) == PortAddress("10.22.1.2", 30, "10.22.1.1")


def test_svi_gateway_for_flat_l2(l2_svi_one_host):
    eps, topo = l2_svi_one_host
    assert [resolve_address(e, topo) for e in eps] == [
        PortAddress("10.30.0.11", 24, "10.30.0.1"),
        PortAddress("10.30.0.12", 24, "10.30.0.1"),
    ]


def test_fabric_ip_fallback_infers_prefix(fabric_ip_only_hosts):
    eps, topo = fabric_ip_only_hosts
    assert resolve_address(eps[0], topo) == PortAddress("10.0.0.2", 30, "10.0.0.1")


def test_fabric_ip_fallback_widens_prefix_until_both_fit():
    topo = make_topology(
        [make_host("h", ["1"], control="10.1.1.9", fabric_ip="10.0.0.9", peer_ip="10.0.0.1")]
    )
    assert resolve_address(endpoints(topo)[0], topo) == PortAddress("10.0.0.9", 28, "10.0.0.1")


def test_missing_address_is_none():
    topo = make_topology([make_host("h", ["1"], control="10.1.1.9")])
    assert resolve_address(endpoints(topo)[0], topo) is None
