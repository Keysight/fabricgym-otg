"""Pre-flight validation: every problem reported at once, before any run."""

from __future__ import annotations

import ipaddress
import string
from typing import TYPE_CHECKING

from fabricgym_otg.ccl._addressing import PortAddress, resolve_address

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fabricgym.fabric import DeployedTopology
    from fabricgym.workloads import WorkloadEndpoint

_FIELDS = ("name", "kind", "control_address", "port_id", "fabric_ip", "peer_ip")

# The port-location template used when a run gives no --port-location.
DEFAULT_PORT_LOCATION = "{control_address};{port_id}"


class CclValidationError(ValueError):
    """Pre-flight failed; ``problems`` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("\n".join(problems))


def render_location(template: str, ep: WorkloadEndpoint) -> str:
    """Expand a port-location template over the endpoint's fields."""
    return template.format_map({f: getattr(ep, f) for f in _FIELDS})


def _unknown_fields(template: str) -> list[str]:
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError as exc:
        return [f"--port-location {template!r} is not a valid template: {exc}"]
    bad = [name for _, name, _, _ in parsed if name is not None and name not in _FIELDS]
    return [
        f"--port-location references unknown field {{{name}}}; "
        f"available: {', '.join('{' + f + '}' for f in _FIELDS)}"
        for name in dict.fromkeys(bad)
    ]


def validate(
    eps: Sequence[WorkloadEndpoint],
    topology: DeployedTopology,
    *,
    port_location: str,
) -> list[PortAddress]:
    """Check the plan; return one PortAddress per endpoint, in ``eps`` order."""
    problems: list[str] = []
    if len(eps) < 2:
        problems.append(f"a collective needs at least 2 endpoints, got {len(eps)}")

    template_problems = _unknown_fields(port_location)
    problems.extend(template_problems)
    if not template_problems:
        seen: dict[str, WorkloadEndpoint] = {}
        for ep in eps:
            loc = render_location(port_location, ep)
            if loc in seen:
                first = seen[loc]
                problems.append(
                    f"{first.name}/{first.port_id} and {ep.name}/{ep.port_id} "
                    f"both render port location {loc!r}"
                )
            else:
                seen[loc] = ep

    # OTG numbers ranks by device, then ethernet, in declaration order, and
    # each host is one device: a host whose ranks are split by another's
    # cannot keep the endpoints' rank order.
    last_rank: dict[str, int] = {}
    for rank, ep in enumerate(eps):
        previous = last_rank.get(ep.name)
        if previous is not None and previous != rank - 1:
            problems.append(
                f"{ep.name}: rank {rank} is not consecutive with its rank {previous}; "
                "OTG numbers ranks host by host, so each host's endpoints must be "
                "consecutive"
            )
        last_rank[ep.name] = rank

    addresses: list[PortAddress] = []
    for ep in eps:
        addr = resolve_address(ep, topology)
        if addr is None:
            problems.append(
                f"{ep.name}/{ep.port_id}: no IPv4 address — declare it in the fabric's "
                "addressing.links or give the endpoint fabric_ip and peer_ip"
            )
            continue
        subnet = ipaddress.ip_interface(f"{addr.ip}/{addr.prefix_len}").network
        if not addr.gateway or ipaddress.ip_address(addr.gateway) not in subnet:
            problems.append(
                f"{ep.name}/{ep.port_id}: gateway {addr.gateway or '(none declared)'} "
                f"is outside the port's subnet {subnet} — declare the peer switch "
                "port's address (addressing.links) or an SVI covering this subnet"
            )
        addresses.append(addr)

    if problems:
        raise CclValidationError(problems)
    return addresses
