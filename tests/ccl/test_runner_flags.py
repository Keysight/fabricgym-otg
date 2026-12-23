"""The config flags are the API helpers' fragments: one code path for CLI and API."""

from __future__ import annotations

import json

import pytest
import snappi

from fabricgym_otg.ccl import _helpers as helpers
from fabricgym_otg.ccl._config import ConfigInputs, build_config, derive_config
from fabricgym_otg.ccl._merge import merge_config
from fabricgym_otg.ccl._params import CclParams
from fabricgym_otg.ccl._runner import _coerce, workload_definition

LOCATION = "{control_address};{port_id}"
PORTS = ["rank0-port", "rank1-port"]


def _sent(eps, topo, flags: dict, module: str | None = None) -> dict:
    plugin = {"port_location": LOCATION, **flags}
    if module is not None:
        plugin["params_module"] = module
    params, inputs = _coerce(plugin, eps, topo)
    return json.loads(build_config(eps, topo, inputs, params).serialize())


@pytest.mark.parametrize(
    ("flags", "fragment"),
    [
        ({"speed": "speed_400_gbps"}, helpers.layer1(PORTS, speed="speed_400_gbps")),
        ({"fec_mode": "rs_fec"}, helpers.layer1(PORTS, fec_mode="rs_fec")),
        ({"signaling": "pam4_53_gbps"}, helpers.layer1(PORTS, signaling="pam4_53_gbps")),
        (
            {"speed": "speed_400_gbps", "fec_mode": "rs_fec", "signaling": "pam4_53_gbps"},
            helpers.layer1(
                PORTS, speed="speed_400_gbps", fec_mode="rs_fec", signaling="pam4_53_gbps"
            ),
        ),
        ({"dscp": 3}, helpers.data_traffic(PORTS, dscp=3)),
        ({"ecn": "ect_0"}, helpers.data_traffic(PORTS, ecn="ect_0")),
        ({"dscp": 3, "ecn": "ect_0"}, helpers.data_traffic(PORTS, dscp=3, ecn="ect_0")),
        ({"sizes": "32MB"}, helpers.data_sizes([32 * 2**20])),
        ({"iteration": 6}, helpers.iterations(6)),
        ({"collective": "all_to_all_parallel"}, helpers.algorithm("all_to_all_parallel")),
    ],
    ids=[
        "speed",
        "fec_mode",
        "signaling",
        "layer1_all",
        "dscp",
        "ecn",
        "dscp_ecn",
        "sizes",
        "iteration",
        "collective",
    ],
)
def test_flag_equals_base_plus_helper(routed_two_hosts, flags, fragment):
    eps, topo = routed_two_hosts
    base = derive_config(eps, topo, ConfigInputs(port_location=LOCATION))
    expected = snappi.api().config()
    expected.deserialize(merge_config(base, fragment))
    assert _sent(eps, topo, flags) == json.loads(expected.serialize())


def test_flags_beat_a_params_module_for_signaling_dscp_ecn(routed_two_hosts, tmp_path):
    eps, topo = routed_two_hosts
    module = tmp_path / "mod.py"
    module.write_text(
        "def params(n_ranks):\n"
        "    return {'config': {\n"
        "        'layer1': [{'name': 'all-ports-l1', 'port_names': ['rank0-port', 'rank1-port'],\n"
        "                    'speed': 'speed_100_gbps', 'signaling': 'nrz'}],\n"
        "        'options': {'per_port_options': [\n"
        "            {'port_name': p, 'protocols': [{'choice': 'rocev2', 'rocev2': {\n"
        "                'data_traffic': {'choice': 'ip_dscp', 'ip_dscp': {'value': 10},\n"
        "                                 'ecn_value': 'ect_1'}}}]}\n"
        "            for p in ('rank0-port', 'rank1-port')]},\n"
        "    }}\n"
    )
    flags = {"signaling": "pam4_53_gbps", "dscp": 3, "ecn": "ect_0", "speed": "speed_400_gbps"}
    sent = _sent(eps, topo, flags, module=str(module))
    (layer1,) = sent["layer1"]
    assert (layer1["signaling"], layer1["speed"]) == ("pam4_53_gbps", "speed_400_gbps")
    for port in sent["options"]["per_port_options"]:
        traffic = port["protocols"][0]["rocev2"]["data_traffic"]
        assert traffic["ip_dscp"]["value"] == 3
        assert traffic["ecn_value"] == "ect_0"


def test_invalid_signaling_fails_at_config_build(routed_two_hosts):
    eps, topo = routed_two_hosts
    plugin = {"port_location": LOCATION, "signaling": "pam4_212_gbps"}
    params, inputs = _coerce(plugin, eps, topo)
    with pytest.raises(TypeError, match="pam4_212_gbps"):
        build_config(eps, topo, inputs, params)


def test_new_flags_need_no_snappi_at_definition_load():
    by_name = {p.name: p for p in workload_definition.params}
    for name, kind in (("signaling", str), ("dscp", int), ("ecn", str)):
        assert by_name[name].type is kind
        assert by_name[name].default is None
        assert not by_name[name].choices


def test_derive_config_alone_has_no_layer1_or_options(routed_two_hosts):
    eps, topo = routed_two_hosts
    base = derive_config(eps, topo, ConfigInputs(port_location=LOCATION))
    assert "layer1" not in base and "options" not in base
    assert CclParams().config == {}
