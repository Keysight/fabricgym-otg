"""The otg.ccl reporting sources, latency requirement and protocol overhead."""

from __future__ import annotations

from importlib.metadata import entry_points

import pandas as pd
import pytest
import structlog
from fabricgym.analysis import rocev2_protocol_overhead
from fabricgym.reporting import (
    CdfSpec,
    Chart,
    HeatmapSpec,
    Report,
    RunDataLoader,
    Section,
    StoredRun,
    generate,
)

from fabricgym_otg import _roles
from fabricgym_otg.ccl._reporting import (
    LATENCY_IS_PLAUSIBLE,
    SOURCES,
    build_protocol_overhead,
    build_qpairs,
)
from tests.ccl.run_fixtures import build_run, edit_manifest, read_manifest

pytestmark = pytest.mark.unit

EXPECTED = {
    "otg.ccl.summary": _roles.COLLECTIVE_SUMMARY,
    "otg.ccl.iteration": _roles.COLLECTIVE_ITERATIONS,
    "otg.ccl.flows": _roles.FLOW_METRICS,
    "otg.ccl.qpairs": _roles.QP_METRICS,
    "otg.ccl.ports": _roles.PORT_METRICS,
}


def _source(name):
    return next(s for s in SOURCES if s.name == name)


def test_sources_and_roles_are_wired():
    assert [s.name for s in SOURCES] == [*EXPECTED, "otg.ccl.protocol_overhead"]
    for name, role in EXPECTED.items():
        spec = _source(name)
        assert spec.grain == "run"
        assert [(b.role, b.adapt) for b in spec.provides] == [(role, None)]
    assert _source("otg.ccl.protocol_overhead").provides == []
    (ep,) = entry_points(group="fabricgym.sources", name="otg_ccl")
    assert ep.load() is SOURCES


def test_each_source_builds_its_table_for_every_size(run_two_sizes):
    loader = RunDataLoader(run_two_sizes)
    for name in EXPECTED:
        frame = _source(name).builder(loader)
        assert frame is not None and not frame.empty, name
        assert set(frame["fabric"]) == {"test-fabric"}
    summary = _source("otg.ccl.summary").builder(loader)
    assert sorted(summary["data_size_bytes"]) == [128 * 2**20, 256 * 2**20]


def test_qp_frame_keeps_extra_otg_columns(run_two_sizes):
    frame = build_qpairs(RunDataLoader(run_two_sizes))
    assert {"cnp_rx", "nack_rx", "source_qp_id"} <= set(frame.columns)


def test_trials_are_concatenated_and_unreadable_files_skipped(run_two_sizes):
    trials = read_manifest(run_two_sizes)["artifacts"]["plugins"]["otg.ccl"]["trials"]
    first = trials[0]
    second = {
        "tag": "again",
        "files": {k: v.replace("single", "again") for k, v in first["files"].items()},
    }
    for rel in second["files"].values():
        src = run_two_sizes / rel.replace("again", "single")
        (run_two_sizes / rel).write_text(src.read_text())
    gone = {"tag": "gone", "files": {"qpairs": "artifacts/gone_qpairs.csv"}}
    edit_manifest(
        run_two_sizes,
        lambda m: m["artifacts"]["plugins"]["otg.ccl"].update(trials=[first, second, gone]),
    )

    with structlog.testing.capture_logs() as logs:
        frame = build_qpairs(RunDataLoader(run_two_sizes))
    failed = [e for e in logs if e["event"] == "otg_ccl_artifact_read_failed"]
    assert [e["table"] for e in failed] == ["qpairs"]
    assert failed[0]["log_level"] == "warning"
    one = build_qpairs(RunDataLoader(build_run(run_two_sizes.parent.parent / "single_run")))
    assert len(frame) == 2 * len(one)


def test_numeric_looking_str_columns_stay_strings(run_two_sizes):
    """A chassis names its ports '11', '13'; the CSV round trip must not make them ints.

    Found on the live gate: pandas read ``port`` back as int64 and every
    ``otg.port_metrics`` chart was refused for a schema violation.
    """
    manifest = read_manifest(run_two_sizes)
    (trial,) = manifest["artifacts"]["plugins"]["otg.ccl"]["trials"]
    roles = {spec.name: spec for spec in _roles.ROLES}
    for name, role in EXPECTED.items():
        str_columns = [c.name for c in roles[role].schema.columns if c.dtype is str]
        if not str_columns:
            continue
        path = run_two_sizes / trial["files"][name.removeprefix("otg.ccl.")]
        table = pd.read_csv(path)
        for column in str_columns:
            table[column] = [str(11 + i) for i in range(len(table))]
        table.to_csv(path, index=False)

        frame = _source(name).builder(RunDataLoader(run_two_sizes))
        for column in str_columns:
            assert frame[column].map(type).eq(str).all(), (name, column, frame[column].dtype)
            assert frame[column].tolist() == [str(11 + i) for i in range(len(table))]


def test_missing_table_yields_no_frame(tmp_path):
    manifest = {"topology": {"name": "t"}, "artifacts": {"plugins": {"otg.ccl": {"trials": []}}}}
    assert build_qpairs(RunDataLoader.from_manifest(manifest, run_path=tmp_path)) is None


def test_requirement_is_scoped_to_latency_columns_on_the_qp_source():
    assert LATENCY_IS_PLAUSIBLE.columns == ("min_latency_ns", "avg_latency_ns", "max_latency_ns")
    assert LATENCY_IS_PLAUSIBLE.binding == _roles.QP_METRICS
    assert [s.name for s in SOURCES if s.requirements] == ["otg.ccl.qpairs"]


def test_plausible_latency_is_satisfied(run_two_sizes):
    frame = build_qpairs(RunDataLoader(run_two_sizes))
    assert LATENCY_IS_PLAUSIBLE.check(frame).status == "satisfied"


def _latency_and_retx_report() -> Report:
    """Two charts on the QP role: latency (carries the source requirement) and retx."""
    return Report(
        id="test.otg-latency-scope",
        title="Latency Scope",
        sections=[
            Section(
                key="qp",
                title="QP Diagnostics",
                per_fabric=False,
                charts=[
                    Chart(
                        id="latency_cdf",
                        placeholder="No per-QP latency data available.",
                        chart=CdfSpec(
                            title="Packet Latency CDF (Per QP)",
                            role=_roles.QP_METRICS,
                            columns=["min_latency_ns", "avg_latency_ns", "max_latency_ns"],
                            x_axis="Latency",
                        ),
                    ),
                    Chart(
                        id="retx_heatmap",
                        placeholder="No per-QP retransmission data available.",
                        chart=HeatmapSpec(
                            title="Per-QP-pair retransmissions",
                            role=_roles.QP_METRICS,
                            row="source_rank",
                            col="destination_rank",
                            value="frames_retx",
                            agg="sum",
                        ),
                    ),
                ],
            )
        ],
    )


def test_implausible_latency_suppresses_latency_charts_only(run_implausible_latency, tmp_path):
    """Through core's public generate(): the latency chart is suppressed with the
    plugin's explanation while the retransmission chart on the same table renders."""
    result = generate(
        _latency_and_retx_report(),
        [StoredRun.from_dir(run_implausible_latency)],
        output_dir=tmp_path / "out",
    )

    message = next(s.message for s in result.unmet if s.key == "latency_cdf")
    assert "implausible" in message
    assert "5.4 s" in message
    assert "instrumentation that was not enabled" in message
    assert "latency_cdf" not in result.figure_digest
    assert "retx_heatmap" in result.figure_digest
    assert [s.key for s in result.unmet] == ["latency_cdf"]


def test_plausible_latency_renders_both_charts(run_two_sizes, tmp_path):
    result = generate(
        _latency_and_retx_report(),
        [StoredRun.from_dir(run_two_sizes)],
        output_dir=tmp_path / "out",
    )

    assert result.unmet == []
    assert {"latency_cdf", "retx_heatmap"} <= set(result.figure_digest)


def test_implausible_latency_message_is_neutral(run_implausible_latency):
    frame = build_qpairs(RunDataLoader(run_implausible_latency))
    outcome = LATENCY_IS_PLAUSIBLE.check(frame)
    assert outcome.status == "unmet"
    assert "5.4 s" in outcome.message


def test_no_qp_table_is_not_accused_of_bad_latency():
    assert LATENCY_IS_PLAUSIBLE.check(None).status == "satisfied"
    assert LATENCY_IS_PLAUSIBLE.check(pd.DataFrame({"frames_retx": [1]})).status == "satisfied"


def test_protocol_overhead_from_recorded_ib_mtu(run_two_sizes):
    frame = build_protocol_overhead(RunDataLoader(run_two_sizes))
    assert frame is not None
    assert frame["protocol_overhead"].tolist() == [pytest.approx(rocev2_protocol_overhead(4096))]


def test_overhead_follows_the_ib_mtu_sent_not_the_ethernet_mtu(tmp_path):
    # The live gate's first sweep: a 9000-byte link, but 1 KB RoCE frames.
    run = build_run(tmp_path / "small_ib", ethernet_mtu=9000, ib_mtu=1024)
    frame = build_protocol_overhead(RunDataLoader(run))
    assert frame is not None
    assert frame["protocol_overhead"].tolist() == [pytest.approx(rocev2_protocol_overhead(1024))]


def test_no_ib_mtu_no_overhead_row(tmp_path):
    # Not derived from the Ethernet MTU: a run that recorded no IB MTU ran at
    # whatever its server defaulted to, which the Ethernet MTU does not say.
    run = build_run(tmp_path / "no_ib_mtu", ethernet_mtu=9000, ib_mtu=None)
    assert build_protocol_overhead(RunDataLoader(run)) is None


@pytest.mark.parametrize("value", ["jumbo", "2048,4096"])
def test_unusable_ib_mtu_warns_and_yields_no_row(tmp_path, value):
    # A real run's manifest, its recorded IB MTU replaced by a value no run writes.
    run = build_run(tmp_path / "unusable")

    def corrupt(manifest: dict) -> None:
        manifest["plugin_artifacts"]["otg.ccl.ib_mtu"]["value"] = value

    edit_manifest(run, corrupt)
    loader = RunDataLoader(run)
    with structlog.testing.capture_logs() as logs:
        assert build_protocol_overhead(loader) is None
    (event,) = [e for e in logs if e["event"] == "otg_ccl_unusable_ib_mtu"]
    assert event["value"] == value
    assert event["log_level"] == "warning"
