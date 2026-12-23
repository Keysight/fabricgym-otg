"""The otg.ccl_size_sweep methodology: plan, key read-back, slot, requires."""

import pytest
from fabricgym.methodologies import RegisteredWorkload, discover_methodologies
from pydantic import ValidationError

from fabricgym_otg.ccl._sizes import parse_sizes
from fabricgym_otg.ccl._sweep_key import ARTIFACT_FOR_FIELD
from fabricgym_otg.ccl._validation import DEFAULT_PORT_LOCATION
from fabricgym_otg.ccl.methodology import (
    METHODOLOGY,
    PRESETS,
    SLOT_ID,
    STEP_TAG,
    SizeSweepParams,
    key,
    label,
    plan,
    requires,
    run_key,
    slot,
    step_args,
)
from tests.ccl.conftest import make_host, make_topology, routed_two_hosts_topology

pytestmark = pytest.mark.unit

DEMO = next(p for p in PRESETS if p.name == "size-sweep-400g-pam4-53-kp4-p3")
SERVER_DEFAULTS = next(p for p in PRESETS if p.name == "size-sweep")


def _manifest(params, *, tags=None, overrides=None):
    """What a ccl run records for these params (snappi fills Layer1/data defaults)."""
    layer1 = any((params.speed, params.fec_mode, params.signaling))
    data = params.dscp is not None or params.ecn is not None
    values = {
        "collective_algorithm": params.collective,
        "sizes_bytes": ",".join(str(n) for n in sorted(parse_sizes(params.sizes))),
        "iterations": str(params.iteration),
        "ethernet_mtu": "" if params.ethernet_mtu is None else str(params.ethernet_mtu),
        "layer1_speed": (params.speed or "") if layer1 else "",
        "layer1_fec_mode": (params.fec_mode or "default") if layer1 else "",
        "layer1_signaling": (params.signaling or "auto") if layer1 else "",
        "data_dscp": ("24" if params.dscp is None else str(params.dscp)) if data else "",
        "data_ecn": (params.ecn or "ect_1") if data else "",
    }
    values.update(overrides or {})
    return {
        "tags": tags or {"workload": "ccl", STEP_TAG: SLOT_ID},
        "plugin_artifacts": {f"otg.ccl.{k}": {"value": v} for k, v in values.items()},
    }


def _params(preset):
    return SizeSweepParams(**preset.params)


def test_plan_is_one_step_with_only_set_flags():
    params = _params(DEMO)
    assert step_args(params) == (
        "--sizes", "32MB..512MB:2", "--iteration", "6", "--collective", "all_to_all_parallel",
        "--ethernet-mtu", "9000", "--speed", "speed_400_gbps", "--fec-mode", "rs_fec_kp4",
        "--signaling", "pam4_53_gbps", "--dscp", "3", "--ecn", "ect_0", "--timeout-s", "1800",
    )  # fmt: skip
    nxt = plan(params, None, None)
    (step,) = nxt.steps
    assert nxt.complete is True
    assert step.name == SLOT_ID
    assert step.tags == {STEP_TAG: "sweep"}
    assert step.run == RegisteredWorkload("ccl", step_args(params))


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.name)
def test_key_reads_back_for_each_preset(preset):
    params = _params(preset)
    assert run_key(_manifest(params)) == key(params, None)


def test_server_defaults_preset_sets_no_layer1_mtu_or_data_traffic():
    assert dict(SERVER_DEFAULTS.params) == {}
    assert step_args(_params(SERVER_DEFAULTS)) == (
        "--sizes", "32MB..512MB:2", "--iteration", "6",
        "--collective", "all_to_all_parallel", "--timeout-s", "1800",
    )  # fmt: skip


def test_partial_layer1_experiment_reads_back():
    params = SizeSweepParams(speed="speed_400_gbps")
    manifest = _manifest(params)
    artifacts = manifest["plugin_artifacts"]
    assert artifacts["otg.ccl.layer1_fec_mode"]["value"] == "default"
    assert artifacts["otg.ccl.layer1_signaling"]["value"] == "auto"
    assert run_key(manifest) == key(params, None)


def test_ecn_without_dscp_reads_back():
    params = SizeSweepParams(ecn="ect_0")
    assert run_key(_manifest(params)) == key(params, None)


def test_different_values_give_different_keys():
    a, b = _params(DEMO), SizeSweepParams(**{**DEMO.params, "dscp": 4})
    assert key(a, None) != key(b, None)
    assert run_key(_manifest(a)) != key(b, None)


def test_port_location_and_timeout_are_not_in_the_key():
    base = _params(DEMO)
    other = base.model_copy(update={"port_location": "{control_address};1", "timeout_s": 60})
    assert key(base, None) == key(other, None)


def test_a_missing_artifact_reads_as_unset():
    manifest = _manifest(SizeSweepParams())
    del manifest["plugin_artifacts"][ARTIFACT_FOR_FIELD["speed"]]
    assert run_key(manifest) == key(SizeSweepParams(), None)


def test_run_key_ignores_foreign_runs():
    params = _params(DEMO)
    assert run_key(_manifest(params, tags={"workload": "ccl"})) is None
    assert run_key(_manifest(params, tags={"workload": "other", STEP_TAG: SLOT_ID})) is None
    assert run_key({"tags": {}}) is None


def test_slot_and_label_read_from_the_run():
    manifest = _manifest(SizeSweepParams())
    found = slot(manifest)
    assert (found.id, found.label, found.policy) == (
        SLOT_ID,
        "32 MB to 512 MB, 6 iterations",
        "pick",
    )
    assert label(manifest) == "Size sweep, all_to_all_parallel, 32 MB to 512 MB"
    assert slot(_manifest(SizeSweepParams(), tags={"workload": "ccl"})) is None


def test_slot_label_in_planned_step_matches_the_run():
    params = SizeSweepParams()
    (step,) = plan(params, None, None).steps
    assert step.slot == slot(_manifest(params))


def test_requires_accepts_a_good_topology():
    _, topo = routed_two_hosts_topology()
    assert requires(SizeSweepParams(), topo) == []


def test_requires_refuses_a_topology_without_the_block():
    topo = make_topology(
        [make_host("h1", ["1"], control="10.1.1.1"), make_host("h2", ["2"], control="10.1.1.2")]
    )
    (problem,) = requires(SizeSweepParams(), topo)
    assert "plugins.otg.location" in problem


def test_requires_refuses_fewer_than_two_endpoints():
    topo = make_topology([make_host("h1", ["1"], control="10.1.1.1")])
    topo = topo.model_copy(update={"plugins": {"otg": {"location": "x:1"}}})
    assert requires(SizeSweepParams(), topo) == [
        "t has 1 endpoints a traffic generator drives; the sweep needs at least 2"
    ]


def test_sizes_must_parse():
    with pytest.raises(ValidationError):
        SizeSweepParams(sizes="lots")
    with pytest.raises(ValidationError):
        SizeSweepParams(bogus=1)
    with pytest.raises(ValidationError):
        SizeSweepParams(dscp=64)


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.name)
def test_presets_validate(preset):
    SizeSweepParams(**preset.params)


def test_registry_lists_it_from_the_entry_point():
    registry = discover_methodologies()
    assert "otg.ccl_size_sweep" in registry.names()
    found = registry.get("otg.ccl_size_sweep")
    assert found.id == METHODOLOGY.id
    assert [p.name for p in found.presets] == [p.name for p in PRESETS]


def test_slot_and_label_survive_a_run_without_sizes():
    manifest = _manifest(SizeSweepParams(), overrides={"sizes_bytes": ""})
    assert slot(manifest) is None
    assert label(manifest) == "Size sweep, all_to_all_parallel"
    del manifest["plugin_artifacts"]["otg.ccl.sizes_bytes"]
    assert slot(manifest) is None
    assert label(manifest) == "Size sweep, all_to_all_parallel"


def _real_manifest(params, routed):
    """A manifest from the config the runner really builds and records."""
    import json

    from fabricgym_otg.ccl._config import build_config
    from fabricgym_otg.ccl._runner import _coerce, _provenance

    eps, topo = routed
    flags = {**params.model_dump(exclude_none=True), "port_location": DEFAULT_PORT_LOCATION}
    cfg, inputs = _coerce(flags, eps, topo)
    sent = json.loads(build_config(eps, topo, inputs, cfg).serialize())
    recorded = _provenance(sent, [], location="x", transport="grpc")
    return {
        "tags": {"workload": "ccl", STEP_TAG: SLOT_ID},
        "plugin_artifacts": {f"otg.ccl.{k}": {"value": v} for k, v in recorded.items()},
    }


@pytest.mark.parametrize(
    "params",
    [_params(p) for p in PRESETS]
    + [SizeSweepParams(speed="speed_400_gbps"), SizeSweepParams(ecn="ect_0")],
    ids=["size-sweep", "demo", "speed-only", "ecn-only"],
)
def test_key_reads_back_from_the_config_the_runner_builds(params, routed_two_hosts):
    assert run_key(_real_manifest(params, routed_two_hosts)) == key(params, None)


_CHOICE_FIELDS = ("collective", "speed", "fec_mode", "signaling", "ecn")


def _string_branch(prop):
    """The string schema of a field, whether it is required or may be left unset."""
    return next(b for b in prop.get("anyOf", [prop]) if b.get("type") == "string")


def test_choose_one_params_offer_the_installed_snappis_values():
    # Studio's record editor completes from this schema (core record_schema).
    from fabricgym_otg.ccl import helpers

    values = helpers.enum_values()
    props = SizeSweepParams.model_json_schema()["properties"]
    for field in _CHOICE_FIELDS:
        assert _string_branch(props[field])["enum"] == values[field], field
    assert "pam4_53_gbps" in values["signaling"] and "ect_0" in values["ecn"]
    assert "all_to_all_parallel" in values["collective"]
    # Unset stays allowed for the optional ones.
    assert {"type": "null"} in props["signaling"]["anyOf"]


def test_the_record_schema_studio_edits_with_carries_the_choices():
    from fabricgym.methodologies import record_schema

    params = record_schema(METHODOLOGY)["properties"]["params"]["properties"]
    assert "rs_fec_kp4" in _string_branch(params["fec_mode"])["enum"]
