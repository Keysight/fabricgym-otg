"""The ccl runner reads the OTG server from the site block only; run settings are flags."""

from __future__ import annotations

import json

import pytest
from fabricgym.workloads import Workload

from fabricgym_otg.ccl._namespace import NAMESPACE
from fabricgym_otg.ccl._runner import CclRunner, workload_definition
from fabricgym_otg.ccl._site import OtgSiteError
from fabricgym_otg.ccl._validation import DEFAULT_PORT_LOCATION
from tests.ccl.conftest import routed_two_hosts_topology
from tests.ccl.fake_api import FakeApi
from tests.ccl.test_runner import SUCCESS, _metrics_tables


def _wl(**flags) -> Workload:
    return Workload(kind="ccl", message_sizes_mb=[1.0], extra={NAMESPACE: flags})


def _run(tmp_path, workload, block, plugin_dir=None):
    seen: list[tuple[str, str]] = []
    api = FakeApi(states=SUCCESS, metrics=_metrics_tables())

    def factory(location, transport):
        seen.append((location, transport))
        return api

    _, topo = routed_two_hosts_topology()
    topo = topo.model_copy(update={"plugins": {"otg": block} if block is not None else {}})
    CclRunner(
        artifacts_dir=tmp_path, plugin_dir=plugin_dir, api_factory=factory, poll_interval_s=0.001
    ).run(workload, topo)
    return seen, api


def test_location_comes_only_from_the_site(tmp_path):
    seen, _ = _run(tmp_path, _wl(), {"location": "blk.example:50051"})
    assert seen == [("blk.example:50051", "grpc")]


def test_transport_comes_from_the_site(tmp_path):
    seen, _ = _run(tmp_path, _wl(), {"location": "https://h:1", "transport": "http"})
    assert seen == [("https://h:1", "http")]


def test_no_location_flag_exists():
    names = {p.name for p in workload_definition.params}
    assert not names & {"location", "transport"}


def test_port_location_defaults_to_the_template(tmp_path):
    _, api = _run(tmp_path, _wl(), {"location": "x:1"})
    sent = json.loads(api.configs[0].serialize())
    assert DEFAULT_PORT_LOCATION == "{control_address};{port_id}"
    assert [p["location"] for p in sent["ports"]] == ["10.1.1.1;11", "10.1.1.2;12"]


def test_port_location_flag_overrides_the_default(tmp_path):
    _, api = _run(tmp_path, _wl(port_location="{name};{port_id}"), {"location": "x:1"})
    sent = json.loads(api.configs[0].serialize())
    assert [p["location"] for p in sent["ports"]] == ["host1;11", "host2;12"]


def test_run_without_a_block_fails_before_sending(tmp_path):
    api = FakeApi(states=SUCCESS, metrics=_metrics_tables())
    _, topo = routed_two_hosts_topology()
    topo = topo.model_copy(update={"plugins": {}})
    runner = CclRunner(artifacts_dir=tmp_path, api_factory=lambda *_: api, poll_interval_s=0.001)
    with pytest.raises(OtgSiteError, match=r"plugins\.otg\.location"):
        runner.run(_wl(), topo)
    assert api.configs == []


def test_ethernet_mtu_flag_reaches_the_config(tmp_path):
    _, api = _run(tmp_path, _wl(ethernet_mtu=9000), {"location": "x:1"})
    sent = json.loads(api.configs[0].serialize())
    assert {e["mtu"] for d in sent["devices"] for e in d["ethernets"]} == {9000}


def test_site_location_is_recorded_in_provenance(tmp_path):
    _, topo = routed_two_hosts_topology()
    topo = topo.model_copy(update={"plugins": {"otg": {"location": "blk.example:50051"}}})
    api = FakeApi(states=SUCCESS, metrics=_metrics_tables())
    runner = CclRunner(artifacts_dir=tmp_path, api_factory=lambda *_: api, poll_interval_s=0.001)
    artifacts = runner.run(_wl(), topo).metrics.artifacts
    assert artifacts["otg_location"] == "blk.example:50051"
    assert artifacts["otg_transport"] == "grpc"


def test_run_level_site_keys_are_rejected(tmp_path):
    with pytest.raises(OtgSiteError, match="--speed"):
        _run(tmp_path, _wl(), {"location": "x:1", "speed": "speed_400_gbps"})
