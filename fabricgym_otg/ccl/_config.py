"""Topology -> OTG ``Config``: ports, devices and the implicit infrastructure.

Everything here is derived from the deployed topology; the workload section
(algorithm, sizes, transport) is supplied by fragment helpers and params.

The OTG ``simple_implicit`` infrastructure has no bindings: each device is a
host, each of its ethernets one XPU with its NIC, and ranks are numbered by
walking devices, then their ethernets, in declaration order. ``validate``
guarantees each host's endpoints are consecutive, so declaring them in
endpoint order makes rank ``r`` the endpoint ``eps[r]``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fabricgym_otg.ccl._merge import merge_config
from fabricgym_otg.ccl._validation import DEFAULT_PORT_LOCATION, render_location, validate

if TYPE_CHECKING:
    from collections.abc import Sequence

    import snappi
    from fabricgym.fabric import DeployedTopology
    from fabricgym.workloads import WorkloadEndpoint

    from fabricgym_otg.ccl._params import CclParams


def port_name(rank: int) -> str:
    """The OTG port name of rank ``rank``; fragments that target ports use it too."""
    return f"rank{rank}-port"


@dataclass(frozen=True)
class ConfigInputs:
    """Per-trial inputs that are not part of the topology."""

    port_location: str = DEFAULT_PORT_LOCATION
    mtu: int | None = None


def derive_config(
    eps: Sequence[WorkloadEndpoint], topology: DeployedTopology, inputs: ConfigInputs
) -> dict[str, Any]:
    """The snappi-config-shaped dict for ``eps``; rank ``r`` is ``eps[r]``.

    Raises ``CclValidationError`` listing every problem when the plan is not runnable.
    """
    addresses = validate(eps, topology, port_location=inputs.port_location)

    ports: list[dict[str, Any]] = []
    devices: dict[str, dict[str, Any]] = {}

    for rank, (ep, addr) in enumerate(zip(eps, addresses, strict=True)):
        port = port_name(rank)
        eth_name = f"rank{rank}-eth"
        ipv4_name = f"rank{rank}-ipv4"
        ports.append({"name": port, "location": render_location(inputs.port_location, ep)})

        if ep.name not in devices:
            devices[ep.name] = {
                "name": f"{ep.name}-device",
                "ethernets": [],
                "rocev2": {"ipv4_interfaces": []},
            }
        device = devices[ep.name]

        ethernet: dict[str, Any] = {
            "name": eth_name,
            "connection": {"choice": "port_name", "port_name": port},
        }
        if inputs.mtu is not None:
            ethernet["mtu"] = inputs.mtu
        ethernet["ipv4_addresses"] = [
            {
                "name": ipv4_name,
                "address": addr.ip,
                "prefix": addr.prefix_len,
                "gateway": addr.gateway,
            }
        ]
        device["ethernets"].append(ethernet)
        device["rocev2"]["ipv4_interfaces"].append({"ipv4_name": ipv4_name})

    config: dict[str, Any] = {
        "ports": ports,
        "devices": list(devices.values()),
        # The schema default, stated so the rank mapping above is explicit.
        "collective_communications": {
            "infrastructure": {"choice": "simple_implicit"},
            # The server rejects a single collective without a transport although
            # the schema defaults it to rocev2; this can go once servers apply
            # the default.
            "workload": {
                "choice": "single_collective",
                "single_collective": {"transport": {"choice": "rocev2"}},
            },
        },
    }
    if all(len(device["ethernets"]) == 1 for device in devices.values()):
        # XPU interconnect links XPUs of one host; the schema default (1600
        # Gbit/s) turns it on, and the server refuses it when no host has two.
        config["collective_communications"]["infrastructure"]["simple_implicit"] = {
            "xpu_interconnect_bandwidth_gbps": 0
        }
    return config


def build_config(
    eps: Sequence[WorkloadEndpoint],
    topology: DeployedTopology,
    inputs: ConfigInputs,
    params: CclParams,
) -> snappi.Config:
    """The derived config with ``params.config`` merged over it, as a snappi ``Config``.

    Raises snappi's own error when the merged shape is not a valid OTG config.
    """
    import snappi

    merged = _with_ib_mtu(merge_config(derive_config(eps, topology, inputs), params.config))
    config = snappi.api().config()
    config.deserialize(merged)
    dropped = _dropped_keys(merged, json.loads(config.serialize()))
    if dropped:
        raise ValueError(
            "unknown keys in the OTG config (snappi would silently ignore them): "
            + ", ".join(dropped)
        )
    return config


_SCHEMA_ETHERNET_MTU = 1500
"""``Device.Ethernet.mtu``'s OTG schema default: what a server applies when unset."""


def _with_ib_mtu(config: dict[str, Any]) -> dict[str, Any]:
    """Give each RoCEv2 interface without an ``ib_mtu`` the one its Ethernet MTU allows.

    OTG's ``ib_mtu`` defaults to 1024 whatever the Ethernet MTU, so a jumbo
    link would otherwise carry 1 KB RoCE frames. Each interface gets the
    largest IB path MTU that fits the final MTU of the Ethernet carrying its
    IPv4 address (set by flag or params, else the schema default), the value
    a RoCEv2 NIC negotiates. An ``ib_mtu`` the params set is kept.
    """
    from fabricgym.analysis import rocev2_ib_mtu

    for device in config.get("devices") or []:
        mtu_by_ipv4 = {
            address.get("name"): ethernet.get("mtu", _SCHEMA_ETHERNET_MTU)
            for ethernet in device.get("ethernets") or []
            for address in ethernet.get("ipv4_addresses") or []
        }
        for interface in (device.get("rocev2") or {}).get("ipv4_interfaces") or []:
            if "ib_mtu" not in interface:
                ethernet_mtu = mtu_by_ipv4.get(interface.get("ipv4_name"), _SCHEMA_ETHERNET_MTU)
                interface["ib_mtu"] = rocev2_ib_mtu(int(ethernet_mtu))
    return config


def _dropped_keys(sent: Any, got: Any, path: str = "") -> list[str]:
    """Dotted paths (with list indices) of non-empty keys in ``sent`` missing from ``got``."""
    dropped: list[str] = []
    if isinstance(sent, dict) and isinstance(got, dict):
        for key, value in sent.items():
            if value in (None, "", {}, []):
                continue
            here = f"{path}.{key}" if path else str(key)
            if key not in got:
                dropped.append(here)
            else:
                dropped.extend(_dropped_keys(value, got[key], here))
    elif isinstance(sent, list) and isinstance(got, list):
        for i, value in enumerate(sent):
            here = f"{path}[{i}]"
            if i >= len(got):
                if value not in (None, "", {}, []):
                    dropped.append(here)
            else:
                dropped.extend(_dropped_keys(value, got[i], here))
    return dropped
