from __future__ import annotations

import json
from importlib.metadata import entry_points
from pathlib import Path

import pytest
from fabricgym.workloads import Workload, WorkloadMetrics

from fabricgym_otg.ccl import _runner
from fabricgym_otg.ccl._metrics import TABLES
from fabricgym_otg.ccl._runner import NAMESPACE, CclRunner, workload_definition, workload_result
from fabricgym_otg.ccl._session import CclRunFailed, CclTimeout
from tests.ccl.fake_api import FakeApi, StateStep

MIB = 2**20
LOCATION = "{control_address};{port_id}"

SUCCESS: list[StateStep] = [("started", None, []), ("stopped", "success", [])]


def _metrics_tables() -> dict:
    summary = [
        {"data_size_bytes": MIB, "ideal_percentage": 90.0, "frames_retx": 0},
    ]
    iteration = [
        {
            "data_size_bytes": MIB,
            "iteration": i,
            "collective_completion_time_ms": 10.0 + i,
            "bus_bw_gbps": 45.0,
        }
        for i in range(2)
    ]
    return {
        "summary": summary,
        "iteration": iteration,
        "flows": [{"completion_time_ms": 9.0}],
        "qpairs": [{"source_rank": 0, "destination_rank": 1}],
        "ports": [{"name": "rank0-port", "location": "10.1.1.1;11"}],
    }


def _api(**kw) -> FakeApi:
    kw.setdefault("states", SUCCESS)
    kw.setdefault("metrics", _metrics_tables())
    return FakeApi(**kw)


def _workload(**plugin) -> Workload:
    plugin.setdefault("port_location", LOCATION)
    return Workload(kind="ccl", message_sizes_mb=[1.0], extra={NAMESPACE: plugin})


def _runner_for(api, tmp_path, **kw) -> CclRunner:
    return CclRunner(
        artifacts_dir=tmp_path,
        api_factory=lambda location, transport: api,
        poll_interval_s=0.001,
        **kw,
    )


def _sent(api: FakeApi) -> dict:
    sent: dict = json.loads(api.configs[0].serialize())
    return sent


def _module(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(body)
    return path


def test_end_to_end_writes_csvs_and_manifest_block(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api()
    result = _runner_for(api, tmp_path).run(_workload(collective="all_to_all_parallel"), topology)

    for table in TABLES:
        assert (tmp_path / f"single_{table}.csv").is_file()
    block = result.manifest_artifacts["plugins"]["otg.ccl"]
    assert block["schema_version"] == "1.0.0"
    (trial,) = block["trials"]
    assert trial["tag"] == "single"
    assert trial["files"] == {t: f"artifacts/single_{t}.csv" for t in TABLES}
    assert result.metrics.sweep_results
    assert result.metrics.throughput_gbps == pytest.approx(360.0)
    assert api.execution_states == ["start"]
    assert api.closed


def test_provenance_lands_in_metrics_artifacts(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    result = _runner_for(_api(), tmp_path).run(
        _workload(collective="all_to_all_parallel", ethernet_mtu=4500),
        topology,
    )
    artifacts = result.metrics.artifacts
    assert set(artifacts) >= {
        "snappi_version",
        "collective_algorithm",
        "ethernet_mtu",
        "ib_mtu",
    }
    assert "platform_type" not in artifacts
    assert artifacts["collective_algorithm"] == "all_to_all_parallel"
    assert artifacts["ethernet_mtu"] == "4500"
    assert artifacts["ib_mtu"] == "4096"
    slugs = {a.slug for a in workload_definition.artifacts}
    assert slugs == {
        "snappi_version",
        "otg_location",
        "otg_transport",
        "collective_algorithm",
        "ethernet_mtu",
        "ib_mtu",
        "iterations",
        "sizes_bytes",
        "layer1_speed",
        "layer1_fec_mode",
        "layer1_signaling",
        "data_dscp",
        "data_ecn",
        "server_warnings",
    }


def test_unset_mtu_is_recorded_as_the_schema_default(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    result = _runner_for(_api(), tmp_path).run(_workload(), topology)
    assert result.metrics.artifacts["ethernet_mtu"] == "1500"
    assert result.metrics.artifacts["ib_mtu"] == "1024"


def test_an_ib_mtu_set_by_params_is_the_one_recorded(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    module = _module(
        tmp_path,
        "mod",
        "def params(n_ranks):\n"
        "    return {'config': {'devices': [{'rocev2': {'ipv4_interfaces': [{'ib_mtu': 2048}]}}]}}\n",
    )
    api = _api()
    result = _runner_for(api, tmp_path).run(
        _workload(params_module=str(module), ethernet_mtu=9000), topology
    )
    sent = [i["ib_mtu"] for d in _sent(api)["devices"] for i in d["rocev2"]["ipv4_interfaces"]]
    assert sent == [2048, 4096]
    assert result.metrics.artifacts["ib_mtu"] == "2048,4096"


def test_unset_collective_is_recorded_as_the_schema_default(routed_two_hosts, tmp_path):
    import snappi

    _, topology = routed_two_hosts
    api = _api()
    result = _runner_for(api, tmp_path).run(_workload(sizes="1MB"), topology)
    algo = snappi.api().config().collective_communications.workload.single_collective
    default = algo.collective_algorithm._DEFAULTS["algorithm_type"]
    assert result.metrics.artifacts["collective_algorithm"] == default
    # Recording it must not change what reaches the server.
    sent_sc = _sent(api)["collective_communications"]["workload"]["single_collective"]
    assert "collective_algorithm" not in sent_sc


def test_no_workload_flags_still_records_the_schema_default(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api()
    result = _runner_for(api, tmp_path).run(_workload(), topology)
    assert result.metrics.artifacts["collective_algorithm"] == "all_to_all_parallel"
    sent_sc = _sent(api)["collective_communications"]["workload"]["single_collective"]
    assert "collective_algorithm" not in sent_sc
    assert sent_sc["transport"] == {"choice": "rocev2"}


def test_csvs_are_written_even_when_mapping_fails(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    tables = _metrics_tables()
    for row in tables["summary"]:
        del row["ideal_percentage"]
    with pytest.raises(ValueError, match="summary table has no 'ideal_percentage' column"):
        _runner_for(_api(metrics=tables), tmp_path).run(_workload(), topology)
    for table in TABLES:
        assert (tmp_path / f"single_{table}.csv").is_file()


def test_server_warnings_are_logged_and_recorded(routed_two_hosts, tmp_path):
    from structlog.testing import capture_logs

    _, topology = routed_two_hosts
    api = _api(
        states=[("started", None, []), ("stopped", "success", ["slow link", "late qp"])],
        config_warnings=["mtu clamped"],
    )
    with capture_logs() as logs:
        result = _runner_for(api, tmp_path).run(_workload(), topology)
    warned = [
        (e["source"], e["warning"])
        for e in logs
        if e["event"] == "otg_ccl_server_warning" and e["log_level"] == "warning"
    ]
    assert warned == [("set_config", "mtu clamped"), ("run", "slow link"), ("run", "late qp")]
    assert result.metrics.artifacts["server_warnings"] == (
        "set_config: mtu clamped; run: slow link; run: late qp"
    )


def test_no_server_warnings_records_empty_text(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    result = _runner_for(_api(), tmp_path).run(_workload(), topology)
    assert result.metrics.artifacts["server_warnings"] == ""


def test_help_states_what_is_always_sent_and_required():
    by_name = {p.name: p for p in workload_definition.params}
    assert "unless" not in by_name["port_location"].help
    assert "{control_address};{port_id}" in by_name["port_location"].help
    assert "server's default" not in by_name["iteration"].help
    assert "1" in by_name["iteration"].help
    assert "server's default" not in by_name["ethernet_mtu"].help
    assert "1500" in by_name["ethernet_mtu"].help


def test_workload_result_merges_provenance(tmp_path):
    import pandas as pd

    metrics = WorkloadMetrics(
        jct_seconds=1.0, throughput_gbps=1.0, fct_samples=[1.0], artifacts={"keep": "me"}
    )
    tables = {t: pd.DataFrame({"x": [1]}) for t in TABLES}
    result = workload_result(tables, metrics, tmp_path, label="t1", provenance={"a": "b"})
    assert result.metrics.artifacts == {"keep": "me", "a": "b"}
    assert (tmp_path / "t1_summary.csv").is_file()


def test_flag_beats_params_module(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    module = _module(
        tmp_path,
        "mod",
        "from fabricgym_otg.ccl import helpers\n"
        "def params(n_ranks):\n"
        "    return {'config': helpers.algorithm('all_reduce_bidirectional_ring')}\n",
    )
    api = _api()
    _runner_for(api, tmp_path).run(
        _workload(params_module=str(module), collective="all_to_all_parallel"), topology
    )
    algo = _sent(api)["collective_communications"]["workload"]["single_collective"]
    assert algo["collective_algorithm"]["algorithm_type"] == "all_to_all_parallel"


def test_module_applies_when_no_flag(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    module = _module(
        tmp_path,
        "mod",
        "from fabricgym_otg.ccl import helpers\n"
        "def params(n_ranks):\n"
        "    return {'config': helpers.algorithm('all_reduce_bidirectional_ring')}\n",
    )
    api = _api()
    _runner_for(api, tmp_path).run(_workload(params_module=str(module)), topology)
    algo = _sent(api)["collective_communications"]["workload"]["single_collective"]
    assert algo["collective_algorithm"]["algorithm_type"] == "all_reduce_bidirectional_ring"


def test_mtu_flag_beats_params_module(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    module = _module(
        tmp_path,
        "mod",
        "def params(n_ranks):\n"
        "    return {'config': {'devices': [{'ethernets': [{'mtu': 1500}]}]}}\n",
    )
    api = _api()
    _runner_for(api, tmp_path).run(
        _workload(params_module=str(module), ethernet_mtu=4500), topology
    )
    mtus = [e["mtu"] for d in _sent(api)["devices"] for e in d["ethernets"]]
    assert mtus == [4500, 4500]


def test_modules_merge_in_order(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    first = _module(
        tmp_path,
        "first",
        "from fabricgym_otg.ccl import helpers\n"
        "def params(n_ranks):\n"
        "    return {'config': helpers.algorithm('all_reduce_bidirectional_ring')}\n",
    )
    second = _module(
        tmp_path,
        "second",
        "from fabricgym_otg.ccl import helpers\n"
        "def params(n_ranks):\n"
        "    return {'config': helpers.algorithm('all_to_all_parallel')}\n",
    )
    api = _api()
    _runner_for(api, tmp_path).run(_workload(params_module=f"{first},{second}"), topology)
    algo = _sent(api)["collective_communications"]["workload"]["single_collective"]
    assert algo["collective_algorithm"]["algorithm_type"] == "all_to_all_parallel"


def test_module_errors_are_clear(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    with pytest.raises(ValueError, match="is not a file"):
        _runner_for(_api(), tmp_path).run(
            _workload(params_module=str(tmp_path / "missing.py")), topology
        )
    bad = _module(tmp_path, "bad", "def params(n_ranks):\n    return {'trial': {}}\n")
    with pytest.raises(ValueError, match="unknown top-level keys"):
        _runner_for(_api(), tmp_path).run(_workload(params_module=str(bad)), topology)


def test_flags_reach_the_config(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api()
    _runner_for(api, tmp_path).run(
        _workload(
            collective="all_to_all_parallel",
            sizes="1MB,2MB",
            iteration=3,
            rdma_message_size=4096,
            qps_per_rankpair=2,
        ),
        topology,
    )
    sc = _sent(api)["collective_communications"]["workload"]["single_collective"]
    assert sc["datasizes"]["list"]["size_bytes"] == [str(MIB), str(2 * MIB)]
    assert int(sc["iterations"]) == 3
    assert int(sc["transport"]["rocev2"]["rdma_message_size"]) == 4096
    assert int(sc["transport"]["rocev2"]["qps_per_rankpair"]) == 2


def test_unknown_plugin_param_is_rejected(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    with pytest.raises(ValueError, match="unknown workload params"):
        _runner_for(_api(), tmp_path).run(_workload(colective="x"), topology)


def test_keyboard_interrupt_sends_stop(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(states=[("started", None, [])], interrupt_on_get_states=2)
    with pytest.raises(KeyboardInterrupt):
        _runner_for(api, tmp_path).run(_workload(), topology)
    assert api.execution_states == ["start", "stop"]
    assert api.closed


def test_timeout_sends_stop(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(states=[("started", None, [])])
    with pytest.raises(CclTimeout, match="started"):
        _runner_for(api, tmp_path).run(_workload(timeout_s=0.05), topology)
    assert api.execution_states == ["start", "stop"]
    assert api.closed


def test_stop_failure_does_not_mask_the_interrupt(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(states=[("started", None, [])], interrupt_on_get_states=2)

    def failing(control_state):
        api.execution_states.append(control_state.collective_communications.execution.state)
        if len(api.execution_states) > 1:
            raise RuntimeError("server gone")

    api.set_control_state = failing  # type: ignore[method-assign]
    with pytest.raises(KeyboardInterrupt):
        _runner_for(api, tmp_path).run(_workload(), topology)
    assert api.execution_states == ["start", "stop"]


def test_terminal_failure_does_not_send_stop(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(states=[("stopped", "failure", ["bad qp"])])
    with pytest.raises(CclRunFailed):
        _runner_for(api, tmp_path).run(_workload(), topology)
    assert api.execution_states == ["start"]


def test_run_failure_propagates_server_errors(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(states=[("stopped", "failure", ["bad qp", "no route"])])
    with pytest.raises(CclRunFailed, match="bad qp; no route"):
        _runner_for(api, tmp_path).run(_workload(), topology)
    assert api.closed


def test_config_rejection_propagates(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(set_config_error=RuntimeError("port 3 not found"))
    with pytest.raises(CclRunFailed, match="port 3 not found"):
        _runner_for(api, tmp_path).run(_workload(), topology)


def test_artifacts_dir_is_required(routed_two_hosts):
    _, topology = routed_two_hosts
    runner = CclRunner(artifacts_dir=None, api_factory=lambda *_: _api())
    with pytest.raises(RuntimeError, match="requires RuntimeContext.artifacts_dir"):
        runner.run(_workload(), topology)


def test_request_dump_written_when_plugin_dir_set(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    plugin_dir = tmp_path / "plugin"
    plugin_dir.mkdir()
    _runner_for(_api(), tmp_path, plugin_dir=plugin_dir).run(_workload(), topology)
    dumped = json.loads((plugin_dir / "otg_config.json").read_text())
    assert [p["name"] for p in dumped["ports"]] == ["rank0-port", "rank1-port"]


def test_location_and_transport_reach_the_api_factory(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    block = {"location": "otg.example:8443", "transport": "http"}
    topology = topology.model_copy(update={"plugins": {"otg": block}})
    seen: list[tuple[str, str]] = []

    def factory(location: str, transport: str):
        seen.append((location, transport))
        return _api()

    CclRunner(artifacts_dir=tmp_path, api_factory=factory, poll_interval_s=0.001).run(
        _workload(), topology
    )
    assert seen == [("otg.example:8443", "http")]


def test_custom_tag_labels_the_artifacts(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    result = _runner_for(_api(), tmp_path).run(_workload(tag="smoke"), topology)
    assert (tmp_path / "smoke_summary.csv").is_file()
    assert result.manifest_artifacts["plugins"]["otg.ccl"]["trials"][0]["tag"] == "smoke"


def test_measured_bandwidth_feeds_utilization(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    topology = topology.model_copy(update={"measured_bandwidth_gbps": 720.0})
    result = _runner_for(_api(), tmp_path).run(_workload(), topology)
    assert result.metrics.sweep_results[0]["bandwidth_utilization_pct"] == pytest.approx(50.0)


def test_definition_shape():
    d = workload_definition
    assert (d.vendor, d.name) == ("otg", "ccl")
    assert d.requires_topology and d.min_endpoints == 2
    assert d.is_lossless
    # The plugin validates its own per-port addresses; core's all-interface L3
    # gate would refuse fabrics with un-addressed switch or host ports.
    assert not d.requires_l3_addressing
    assert d.shared_overrides["message_sizes"].hidden
    names = {p.name for p in d.params}
    assert names == {
        "port_location",
        "collective",
        "sizes",
        "iteration",
        "ethernet_mtu",
        "speed",
        "fec_mode",
        "signaling",
        "dscp",
        "ecn",
        "rdma_message_size",
        "qps_per_rankpair",
        "timeout_s",
        "params_module",
        "tag",
    }
    by_name = {p.name: p for p in d.params}
    assert by_name["timeout_s"].default is None
    assert by_name["tag"].default is None


def test_entry_point_registers_otg_ccl():
    (ep,) = entry_points(group="fabricgym.workloads", name="ccl")
    definition = ep.load()
    assert definition.qualified_name == "otg.ccl"
    assert definition is _runner.workload_definition
