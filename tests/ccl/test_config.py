"""The topology -> OTG config builder; the golden files are its contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import snappi

from fabricgym_otg.ccl import _helpers as helpers
from fabricgym_otg.ccl._config import (
    ConfigInputs,
    build_config,
    derive_config,
)
from fabricgym_otg.ccl._merge import merge_config
from fabricgym_otg.ccl._params import CclParams
from fabricgym_otg.ccl._validation import CclValidationError

GOLDEN_DIR = Path(__file__).parent / "golden"
INPUTS = ConfigInputs(port_location="{control_address};{port_id}", mtu=9000)


def golden(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((GOLDEN_DIR / name).read_text())
    return data


def test_golden_routed_two_hosts(routed_two_hosts):
    eps, topo = routed_two_hosts
    assert derive_config(eps, topo, INPUTS) == golden("routed_two_hosts.json")


def test_golden_l2_one_host_two_ports(l2_svi_one_host):
    eps, topo = l2_svi_one_host
    assert derive_config(eps, topo, INPUTS) == golden("l2_one_host_two_ports.json")


def test_two_ports_on_one_host_share_a_device(l2_svi_one_host):
    eps, topo = l2_svi_one_host
    cfg = derive_config(eps, topo, INPUTS)
    assert len(cfg["devices"]) == 1
    device = cfg["devices"][0]
    assert len(device["ethernets"]) == 2
    assert [i["ipv4_name"] for i in device["rocev2"]["ipv4_interfaces"]] == [
        "rank0-ipv4",
        "rank1-ipv4",
    ]


def test_rank_order_is_device_then_ethernet_order(routed_two_hosts, l2_svi_one_host):
    # simple_implicit infrastructure assigns rank r to the r-th ethernet,
    # walking devices then their ethernets in declaration order.
    for eps, topo in (routed_two_hosts, l2_svi_one_host):
        cfg = derive_config(eps, topo, INPUTS)
        ethernets = [e["name"] for d in cfg["devices"] for e in d["ethernets"]]
        assert ethernets == [f"rank{r}-eth" for r in range(len(eps))]


def test_infrastructure_is_simple_implicit_without_bindings(routed_two_hosts):
    eps, topo = routed_two_hosts
    built = build_config(eps, topo, INPUTS, CclParams())
    comm = json.loads(built.serialize())["collective_communications"]
    assert comm["infrastructure"]["choice"] == "simple_implicit"
    assert "bindings" not in comm and "platforms" not in comm


def test_base_config_always_sends_rocev2_transport(routed_two_hosts):
    # The server rejects a single collective without a transport.
    eps, topo = routed_two_hosts
    cfg = derive_config(eps, topo, INPUTS)
    block = cfg["collective_communications"]["workload"]
    assert block["choice"] == "single_collective"
    assert block["single_collective"]["transport"] == {"choice": "rocev2"}


def test_rdma_flags_merge_into_the_base_transport(routed_two_hosts):
    eps, topo = routed_two_hosts
    merged = merge_config(derive_config(eps, topo, INPUTS), helpers.rocev2(rdma_message_size=65536))
    transport = merged["collective_communications"]["workload"]["single_collective"]["transport"]
    assert transport["choice"] == "rocev2"
    assert transport["rocev2"]["rdma_message_size"] == 65536


def test_xpu_interconnect_is_off_when_no_host_has_two_ranks(routed_two_hosts):
    # The schema default (1600 Gbit/s) enables XPU interconnect, which the
    # server refuses unless some host has two or more XPUs.
    eps, topo = routed_two_hosts
    built = build_config(eps, topo, INPUTS, CclParams())
    infra = json.loads(built.serialize())["collective_communications"]["infrastructure"]
    assert infra["simple_implicit"]["xpu_interconnect_bandwidth_gbps"] == 0


def test_xpu_interconnect_keeps_the_default_on_a_multi_rank_host(l2_svi_one_host):
    eps, topo = l2_svi_one_host
    infra = derive_config(eps, topo, INPUTS)["collective_communications"]["infrastructure"]
    assert infra == {"choice": "simple_implicit"}


def test_params_can_set_xpu_interconnect(routed_two_hosts):
    eps, topo = routed_two_hosts
    fragment = {
        "collective_communications": {
            "infrastructure": {"simple_implicit": {"xpu_interconnect_bandwidth_gbps": 400}}
        }
    }
    built = build_config(eps, topo, INPUTS, CclParams(config=fragment))
    infra = json.loads(built.serialize())["collective_communications"]["infrastructure"]
    assert infra["simple_implicit"]["xpu_interconnect_bandwidth_gbps"] == 400


def test_no_layer1_unless_asked(routed_two_hosts):
    eps, topo = routed_two_hosts
    assert "layer1" not in derive_config(eps, topo, INPUTS)


def test_build_config_returns_valid_snappi_config(routed_two_hosts):
    eps, topo = routed_two_hosts
    built = build_config(eps, topo, INPUTS, CclParams())
    assert isinstance(built, snappi.Config)
    text = built.serialize()
    again = snappi.api().config()
    again.deserialize(text)
    assert json.loads(again.serialize()) == json.loads(text)
    assert json.loads(text)["ports"][0]["name"] == "rank0-port"


def test_build_config_rejects_invalid_shape(routed_two_hosts):
    eps, topo = routed_two_hosts
    params = CclParams(config={"layer1": [{"name": "all-ports-l1", "speed": "warp_9"}]})
    with pytest.raises(TypeError, match="speed shall be one of"):
        build_config(eps, topo, INPUTS, params)


def test_build_config_rejects_unknown_keys_at_every_depth(routed_two_hosts):
    eps, topo = routed_two_hosts
    typos = {
        "bogus": 1,
        "ports": [None, {"locaton": "x"}],
        "collective_communications": {
            "workload": {
                "choice": "single_collective",
                "single_collective": {
                    "transport": {"choice": "rocev2", "rocev2": {"rdma_mesage_size": 4096}}
                },
            }
        },
    }
    with pytest.raises(ValueError) as exc:
        build_config(eps, topo, INPUTS, CclParams(config=typos))
    msg = str(exc.value)
    assert "bogus" in msg
    assert "ports[1].locaton" in msg
    assert (
        "collective_communications.workload.single_collective.transport.rocev2.rdma_mesage_size"
        in msg
    )


def test_legitimate_params_are_not_flagged(routed_two_hosts):
    eps, topo = routed_two_hosts
    fragments = [
        helpers.algorithm(helpers.algorithm_choices()[0]),
        helpers.data_sizes([1024, 2048]),
        helpers.iterations(3),
        helpers.rocev2(rdma_message_size=4096, qps_per_rankpair=2, reuse_qps=True),
    ]
    config: dict[str, Any] = {}
    for fragment in fragments:
        config = merge_config(config, fragment)
    built = build_config(eps, topo, INPUTS, CclParams(config=config))
    assert built.collective_communications.workload.single_collective.iterations == 3


def test_validation_error_propagates(routed_two_hosts):
    eps, topo = routed_two_hosts
    with pytest.raises(CclValidationError, match="at least 2 endpoints"):
        derive_config(eps[:1], topo, INPUTS)


def test_port_location_defaults_to_the_template(routed_two_hosts):
    eps, topo = routed_two_hosts
    config = derive_config(eps, topo, ConfigInputs())
    assert [p["location"] for p in config["ports"]] == ["10.1.1.1;11", "10.1.1.2;12"]


@pytest.mark.parametrize(
    ("fragment", "field"),
    [
        (helpers.layer1(["rank0-port", "rank1-port"], speed="speed_7_gbps"), "speed"),
        (helpers.layer1(["rank0-port", "rank1-port"], fec_mode="bogus"), "fec_mode"),
        (helpers.algorithm("all_to_al"), "algorithm_type"),
    ],
    ids=["speed", "fec_mode", "collective"],
)
def test_snappi_rejects_a_bad_enum_value_naming_the_valid_ones(routed_two_hosts, fragment, field):
    # The definition offers no choice lists (they belong to the installed
    # snappi), so snappi's own schema is what rejects a bad value.
    eps, topo = routed_two_hosts
    with pytest.raises(TypeError, match=f"property {field} shall be one of these"):
        build_config(eps, topo, INPUTS, CclParams(config=fragment))


# --- RoCEv2 IB MTU follows the Ethernet MTU each interface gets -------------------


def _ib_mtus(config: snappi.Config) -> list[int]:
    sent = json.loads(config.serialize())
    return [i["ib_mtu"] for d in sent["devices"] for i in d["rocev2"]["ipv4_interfaces"]]


@pytest.mark.parametrize(
    ("ethernet_mtu", "ib_mtu"), [(9000, 4096), (4500, 4096), (4158, 2048), (1500, 1024)]
)
def test_ib_mtu_is_the_largest_the_ethernet_mtu_allows(routed_two_hosts, ethernet_mtu, ib_mtu):
    # The OTG schema default is 1024 whatever the Ethernet MTU, which ran a
    # 9000-byte live link at 1 KB RoCE frames and 83% of ideal.
    eps, topo = routed_two_hosts
    inputs = ConfigInputs(port_location=INPUTS.port_location, mtu=ethernet_mtu)
    assert _ib_mtus(build_config(eps, topo, inputs, CclParams())) == [ib_mtu, ib_mtu]


def test_ib_mtu_follows_an_ethernet_mtu_set_by_params(routed_two_hosts):
    eps, topo = routed_two_hosts
    inputs = ConfigInputs(port_location=INPUTS.port_location)
    params = CclParams(config={"devices": [{"ethernets": [{"mtu": 9000}]}, None]})
    assert _ib_mtus(build_config(eps, topo, inputs, params)) == [4096, 1024]


def test_ib_mtu_set_by_params_is_kept(routed_two_hosts):
    eps, topo = routed_two_hosts
    params = CclParams(config={"devices": [{"rocev2": {"ipv4_interfaces": [{"ib_mtu": 2048}]}}]})
    assert _ib_mtus(build_config(eps, topo, INPUTS, params)) == [2048, 4096]


def test_no_ethernet_mtu_gets_the_ib_mtu_of_the_schema_default(routed_two_hosts):
    eps, topo = routed_two_hosts
    inputs = ConfigInputs(port_location=INPUTS.port_location)
    assert _ib_mtus(build_config(eps, topo, inputs, CclParams())) == [1024, 1024]
