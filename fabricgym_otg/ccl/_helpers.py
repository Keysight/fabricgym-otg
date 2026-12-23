"""Fragment helpers: each returns a snappi-config-shaped dict to merge over params.

``None`` arguments are omitted so a fragment only touches what the caller named.
Combine fragments with ``merge`` (a deep merge); a plain ``a | b`` dict union
keeps only ``b``'s copy of any shared top-level key.
"""

from collections.abc import Sequence
from typing import Any

from fabricgym_otg.ccl._merge import merge_config

merge = merge_config

_SC = "single_collective"
LAYER1_NAME = "all-ports-l1"


def _single_collective(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "collective_communications": {
            "workload": {"choice": _SC, _SC: body},
        }
    }


def algorithm(name: str) -> dict[str, Any]:
    return _single_collective({"collective_algorithm": {"algorithm_type": name}})


def data_sizes(sizes_bytes: Sequence[int]) -> dict[str, Any]:
    return _single_collective(
        {"datasizes": {"choice": "list", "list": {"size_bytes": list(sizes_bytes)}}}
    )


def iterations(n: int) -> dict[str, Any]:
    return _single_collective({"iterations": n})


def rocev2(
    *,
    rdma_message_size: int | None = None,
    verb: str | None = None,
    reuse_qps: bool | None = None,
    qps_per_rankpair: int | None = None,
) -> dict[str, Any]:
    fields = {
        "rdma_message_size": rdma_message_size,
        "verb": verb,
        "reuse_qps": reuse_qps,
        "qps_per_rankpair": qps_per_rankpair,
    }
    body = {k: v for k, v in fields.items() if v is not None}
    return _single_collective({"transport": {"choice": "rocev2", "rocev2": body}})


def layer1(
    port_names: Sequence[str],
    *,
    speed: str | None = None,
    fec_mode: str | None = None,
    signaling: str | None = None,
    name: str = LAYER1_NAME,
) -> dict[str, Any]:
    fields = {"speed": speed, "fec_mode": fec_mode, "signaling": signaling}
    body = {k: v for k, v in fields.items() if v is not None}
    if not body:
        return {}
    return {"layer1": [{"name": name, "port_names": list(port_names), **body}]}


def data_traffic(
    port_names: Sequence[str],
    *,
    dscp: int | None = None,
    ecn: str | None = None,
) -> dict[str, Any]:
    traffic: dict[str, Any] = {}
    if dscp is not None:
        traffic["choice"] = "ip_dscp"
        traffic["ip_dscp"] = {"value": dscp}
    if ecn is not None:
        traffic["ecn_value"] = ecn
    if not traffic:
        return {}
    return {
        "options": {
            "per_port_options": [
                {
                    "port_name": port,
                    "protocols": [{"choice": "rocev2", "rocev2": {"data_traffic": dict(traffic)}}],
                }
                for port in port_names
            ]
        }
    }


def enum_values() -> dict[str, list[str]]:
    """The valid values of each choose-one run setting, by parameter name, read from the
    installed snappi (imported here, never at load): ``collective``, ``speed``,
    ``fec_mode``, ``signaling`` and ``ecn``."""
    import snappi

    config = snappi.api().config()
    layer1 = config.layer1.add()
    data_traffic = config.options.per_port_options.add().protocols.add().rocev2.data_traffic
    return {
        "collective": algorithm_choices(),
        "speed": list(layer1._TYPES["speed"]["enum"]),
        "fec_mode": list(layer1._TYPES["fec_mode"]["enum"]),
        "signaling": list(layer1._TYPES["signaling"]["enum"]),
        "ecn": list(data_traffic._TYPES["ecn_value"]["enum"]),
    }


def algorithm_choices() -> list[str]:
    """The ``algorithm_type`` enum values, in schema order, read from the snappi class."""
    import snappi

    algo = snappi.api().config().collective_communications.workload.single_collective
    values: list[str] = algo.collective_algorithm._TYPES["algorithm_type"]["enum"]
    return list(values)
