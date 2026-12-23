"""Small DeployedTopology fixtures for addressing and validation tests."""

from __future__ import annotations

import pytest
from fabricgym.fabric import (
    DeclaredAddressing,
    DeclaredLinkAddress,
    DeclaredSvi,
    DeployedInterface,
    DeployedNode,
    DeployedTopology,
    DeploymentState,
    ExecutorConfig,
    NodeRole,
)
from fabricgym.workloads import WorkloadEndpoint, endpoints


def make_host(name, port_ids, *, control, fabric_ip=None, peer_ip=None, peer_port="Ethernet0"):
    """A host node with one interface per entry of ``port_ids``."""
    return DeployedNode(
        name=name,
        role=NodeRole.HOST,
        tier=-1,
        profile="generic-host",
        kind="linux",
        nos_version="latest",
        fabric_ip=fabric_ip,
        control_address=control,
        interfaces=[
            DeployedInterface(
                name=pid,
                ip=fabric_ip,
                prefix_len=31,
                peer="switch1",
                peer_port=f"{peer_port}{i}" if len(port_ids) > 1 else peer_port,
                peer_ip=peer_ip,
            )
            for i, pid in enumerate(port_ids)
        ],
        executor=ExecutorConfig(type="ssh", host=control),
    )


def make_topology(nodes, addressing=None):
    topo = DeployedTopology(
        name="t",
        state=DeploymentState.DEPLOYED,
        platform="generic",
        nodes=list(nodes),
        links=[],
    )
    if addressing is not None:
        topo = topo.model_copy(update={"addressing": addressing})
    return topo


def routed_two_hosts_topology():
    """Two hosts, each port its own routed /30 with a declared switch-side peer."""
    topo = make_topology(
        [
            make_host("host1", ["11"], control="10.1.1.1", peer_port="Ethernet224"),
            make_host("host2", ["12"], control="10.1.1.2", peer_port="Ethernet232"),
        ],
        DeclaredAddressing(
            links=[
                DeclaredLinkAddress(node="host1", interface="11", ip="10.21.1.2", prefix_len=30),
                DeclaredLinkAddress(
                    node="switch1", interface="Ethernet224", ip="10.21.1.1", prefix_len=30
                ),
                DeclaredLinkAddress(node="host2", interface="12", ip="10.22.1.2", prefix_len=30),
                DeclaredLinkAddress(
                    node="switch1", interface="Ethernet232", ip="10.22.1.1", prefix_len=30
                ),
            ]
        ),
    )
    topo = topo.model_copy(update={"plugins": {"otg": {"location": "otg.example:8443"}}})
    return endpoints(topo), topo


@pytest.fixture
def routed_two_hosts():
    return routed_two_hosts_topology()


def l2_svi_one_host_topology():
    """One host, two ports, both in a flat L2 subnet served by an SVI."""
    topo = make_topology(
        [make_host("host1", ["21", "22"], control="10.1.1.3")],
        DeclaredAddressing(
            links=[
                DeclaredLinkAddress(node="host1", interface="21", ip="10.30.0.11", prefix_len=24),
                DeclaredLinkAddress(node="host1", interface="22", ip="10.30.0.12", prefix_len=24),
            ],
            svis=[
                DeclaredSvi(node="switch1", vlan=30, ip="10.30.0.1", prefix_len=24, tagged=False)
            ],
        ),
    )
    node = topo.nodes[0]
    eps = [
        WorkloadEndpoint(
            name=node.name,
            kind=node.kind,
            control_address=node.control_address,
            fabric_ip=None,
            peer_ip=None,
            port_id=iface.name,
            l1_speed_mode=None,
        )
        for iface in node.interfaces
    ]
    return eps, topo


@pytest.fixture
def l2_svi_one_host():
    return l2_svi_one_host_topology()


@pytest.fixture
def fabric_ip_only_hosts():
    """No declared addressing; endpoints carry only fabric_ip / peer_ip."""
    topo = make_topology(
        [
            make_host("host1", ["1"], control="10.1.1.4", fabric_ip="10.0.0.2", peer_ip="10.0.0.1"),
            make_host("host2", ["2"], control="10.1.1.5", fabric_ip="10.0.1.2", peer_ip="10.0.1.1"),
        ]
    )
    return endpoints(topo), topo
