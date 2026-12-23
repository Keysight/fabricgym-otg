from fabricgym_otg.ccl import _helpers as helpers
from fabricgym_otg.ccl._merge import merge_config


def _cfg(fragment):
    import snappi

    cfg = snappi.api().config()
    cfg.deserialize(fragment)
    return cfg


def _sc(fragment):
    return _cfg(fragment).collective_communications.workload.single_collective


def test_algorithm_round_trip():
    frag = helpers.algorithm("all_to_all_parallel")
    assert _sc(frag).collective_algorithm.algorithm_type == "all_to_all_parallel"


def test_data_sizes_round_trip():
    sc = _sc(helpers.data_sizes([1 << 27, 1 << 30]))
    assert list(sc.datasizes.list.size_bytes) == [1 << 27, 1 << 30]


def test_iterations_round_trip():
    assert _sc(helpers.iterations(5)).iterations == 5


def test_algorithm_choices_from_snappi():
    choices = helpers.algorithm_choices()
    assert "all_reduce_vector_halving_doubling" in choices
    assert all(c == c.lower() for c in choices)
    assert len(choices) >= 10


def test_rocev2_round_trip():
    r = _sc(
        helpers.rocev2(rdma_message_size=1 << 17, verb="write", qps_per_rankpair=1)
    ).transport.rocev2
    assert (r.rdma_message_size, r.verb, r.qps_per_rankpair) == (1 << 17, "write", 1)


def test_rocev2_reuse_qps_and_omits_none():
    frag = helpers.rocev2(reuse_qps=False)
    assert frag["collective_communications"]["workload"]["single_collective"]["transport"][
        "rocev2"
    ] == {"reuse_qps": False}
    assert _sc(frag).transport.rocev2.reuse_qps is False


def test_there_is_no_platform_helper():
    # The finalized OTG model has no collective platforms: the port location
    # alone tells the implementation what drives each port.
    assert not hasattr(helpers, "platform")


def test_fragments_compose_via_merge():
    merged = merge_config(helpers.algorithm("all_to_all_parallel"), helpers.iterations(3))
    sc = _sc(merged)
    assert sc.iterations == 3
    assert sc.collective_algorithm.algorithm_type == "all_to_all_parallel"


def test_algorithm_choices_are_the_schema_enum_in_order():
    import snappi

    algo = snappi.api().config().collective_communications.workload.single_collective
    enum = type(algo.collective_algorithm)._TYPES["algorithm_type"]["enum"]
    assert helpers.algorithm_choices() == list(enum)


def test_merge_is_public_and_deep():
    # A plain dict union would keep only the second fragment's workload.
    merged = helpers.merge(
        helpers.algorithm("all_to_all_parallel"), helpers.rocev2(qps_per_rankpair=4)
    )
    sc = _sc(merged)
    assert sc.collective_algorithm.algorithm_type == "all_to_all_parallel"
    assert sc.transport.rocev2.qps_per_rankpair == 4
    assert helpers.merge is merge_config


def test_layer1_names_the_ports_and_sets_only_given_fields():
    assert helpers.layer1(["rank0-port", "rank1-port"], signaling="pam4_53_gbps") == {
        "layer1": [
            {
                "name": "all-ports-l1",
                "port_names": ["rank0-port", "rank1-port"],
                "signaling": "pam4_53_gbps",
            }
        ]
    }


def test_layer1_with_nothing_set_is_empty():
    assert helpers.layer1(["rank0-port"]) == {}


def test_data_traffic_one_entry_per_port():
    frag = helpers.data_traffic(["a", "b"], dscp=3, ecn="ect_0")
    entries = frag["options"]["per_port_options"]
    assert [e["port_name"] for e in entries] == ["a", "b"]
    for e in entries:
        assert e["protocols"][0]["choice"] == "rocev2"
        assert e["protocols"][0]["rocev2"]["data_traffic"] == {
            "choice": "ip_dscp",
            "ip_dscp": {"value": 3},
            "ecn_value": "ect_0",
        }


def test_data_traffic_ecn_only_omits_dscp():
    frag = helpers.data_traffic(["a"], ecn="ect_0")
    traffic = frag["options"]["per_port_options"][0]["protocols"][0]["rocev2"]["data_traffic"]
    assert traffic == {"ecn_value": "ect_0"}


def test_data_traffic_with_nothing_set_is_empty():
    assert helpers.data_traffic(["a"]) == {}


def test_fragments_deserialize_in_snappi(routed_two_hosts):
    import json

    import snappi

    from fabricgym_otg.ccl._config import _dropped_keys, derive_config
    from tests.ccl.test_config import INPUTS

    eps, topo = routed_two_hosts
    base = derive_config(eps, topo, INPUTS)
    names = [p["name"] for p in base["ports"]]
    merged = merge_config(
        base,
        merge_config(
            helpers.layer1(names, speed="speed_400_gbps", signaling="pam4_53_gbps"),
            helpers.data_traffic(names, dscp=3, ecn="ect_0"),
        ),
    )
    cfg = snappi.api().config()
    cfg.deserialize(json.dumps(merged))
    got = json.loads(cfg.serialize())
    assert _dropped_keys(merged, got) == []
    value = got["options"]["per_port_options"][0]["protocols"][0]["rocev2"]["data_traffic"]
    assert value["ip_dscp"]["value"] == 3
