"""Port addressing: what IP, prefix and gateway each endpoint port carries."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fabricgym.fabric import DeclaredLinkAddress, DeclaredSvi, DeployedTopology
    from fabricgym.workloads import WorkloadEndpoint


@dataclass(frozen=True)
class PortAddress:
    """The IPv4 identity of one traffic port."""

    ip: str
    prefix_len: int
    gateway: str


def resolve_address(ep: WorkloadEndpoint, topology: DeployedTopology) -> PortAddress | None:
    """Address for an endpoint port, or None when the fabric gives none.

    A declared link address wins (its gateway is read from the declaration);
    otherwise the endpoint's ``fabric_ip``/``peer_ip`` pair, with the prefix
    inferred as the smallest subnet containing both. Nothing is synthesized.
    """
    addressing = topology.addressing
    declared = addressing.link_for(ep.name, ep.port_id) if addressing is not None else None
    if declared is not None:
        gateway = _declared_gateway(ep, declared, topology) or ""
        return PortAddress(declared.ip, declared.prefix_len, gateway)
    if ep.fabric_ip and ep.peer_ip:
        prefix = _shared_prefix(ep.fabric_ip, ep.peer_ip)
        if prefix is not None:
            return PortAddress(ep.fabric_ip, prefix, ep.peer_ip)
    return None


def _shared_prefix(a: str, b: str) -> int | None:
    ip_a, ip_b = ipaddress.ip_address(a), ipaddress.ip_address(b)
    for prefix in range(31, 7, -1):
        net = ipaddress.ip_network(f"{a}/{prefix}", strict=False)
        if ip_b in net and ip_a in net:
            return prefix
    return None


def _declared_gateway(
    ep: WorkloadEndpoint, declared: DeclaredLinkAddress, topology: DeployedTopology
) -> str | None:
    """The peer switch port's declared address when it shares the host's
    subnet (per-port routed link), else the declared SVI containing the host."""
    assert topology.addressing is not None
    subnet = ipaddress.ip_interface(f"{declared.ip}/{declared.prefix_len}").network
    node = next((n for n in topology.nodes if n.name == ep.name), None)
    iface = (
        next((f for f in node.interfaces if f.name == ep.port_id), None)
        if node is not None
        else None
    )
    if iface is not None and iface.peer is not None and iface.peer_port is not None:
        peer = topology.addressing.link_for(iface.peer, iface.peer_port)
        if peer is not None and ipaddress.ip_address(peer.ip) in subnet:
            return peer.ip
    svi = _svi_containing(topology.addressing.svis, declared.ip)
    return svi.ip if svi is not None else None


def _svi_containing(svis: list[DeclaredSvi], ip: str) -> DeclaredSvi | None:
    addr = ipaddress.ip_address(ip)
    return next(
        (s for s in svis if addr in ipaddress.ip_interface(f"{s.ip}/{s.prefix_len}").network),
        None,
    )
