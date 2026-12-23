"""What the run records about the config it actually sent."""

from __future__ import annotations

import json

from fabricgym_otg.ccl._config import build_config
from fabricgym_otg.ccl._runner import _coerce, _provenance

LOCATION = "{control_address};{port_id}"


def _recorded(eps, topo, flags: dict, module: str | None = None) -> dict[str, str]:
    plugin = {"port_location": LOCATION, **flags}
    if module is not None:
        plugin["params_module"] = module
    params, inputs = _coerce(plugin, eps, topo)
    config = build_config(eps, topo, inputs, params)
    return _provenance(json.loads(config.serialize()), [], location="x", transport="grpc")


def test_sizes_and_iterations_recorded(routed_two_hosts):
    eps, topo = routed_two_hosts
    got = _recorded(eps, topo, {"sizes": "32MB..128MB:2", "iteration": 6})
    assert got["sizes_bytes"] == "33554432,67108864,134217728"
    assert got["iterations"] == "6"


def test_layer1_recorded_with_schema_defaults(routed_two_hosts):
    eps, topo = routed_two_hosts
    got = _recorded(eps, topo, {"speed": "speed_400_gbps"})
    assert got["layer1_speed"] == "speed_400_gbps"
    assert got["layer1_fec_mode"] == "default"
    assert got["layer1_signaling"] == "auto"


def test_no_layer1_records_empty(routed_two_hosts):
    eps, topo = routed_two_hosts
    got = _recorded(eps, topo, {})
    assert (got["layer1_speed"], got["layer1_fec_mode"], got["layer1_signaling"]) == ("", "", "")
    assert (got["data_dscp"], got["data_ecn"]) == ("", "")


def test_ecn_only_records_default_dscp(routed_two_hosts):
    eps, topo = routed_two_hosts
    got = _recorded(eps, topo, {"ecn": "ect_0"})
    assert got["data_ecn"] == "ect_0"
    assert got["data_dscp"] == "24"


def test_differing_port_dscp_recorded_in_rank_order(routed_two_hosts, tmp_path):
    eps, topo = routed_two_hosts
    module = tmp_path / "mod.py"
    # Listed rank1 first: the record must still follow rank order.
    module.write_text(
        "def params(n_ranks):\n"
        "    return {'config': {'options': {'per_port_options': [\n"
        "        {'port_name': p, 'protocols': [{'choice': 'rocev2', 'rocev2': {\n"
        "            'data_traffic': {'choice': 'ip_dscp', 'ip_dscp': {'value': v},\n"
        "                             'ecn_value': 'ect_1'}}}]}\n"
        "        for p, v in (('rank1-port', 10), ('rank0-port', 3))]}}}\n"
    )
    got = _recorded(eps, topo, {}, module=str(module))
    assert got["data_dscp"] == "3,10"
    assert got["data_ecn"] == "ect_1"


def test_data_traffic_read_from_the_rocev2_protocol_not_the_first():
    from fabricgym_otg.ccl._runner import _sent_data_traffic

    sent = {
        "options": {
            "per_port_options": [
                {
                    "port_name": "rank0-port",
                    "protocols": [
                        {"choice": "macsec", "macsec": {}},
                        {
                            "choice": "rocev2",
                            "rocev2": {
                                "data_traffic": {
                                    "choice": "ip_dscp",
                                    "ip_dscp": {"value": 7},
                                    "ecn_value": "ect_0",
                                }
                            },
                        },
                    ],
                }
            ]
        }
    }
    assert _sent_data_traffic(sent) == ("7", "ect_0")
