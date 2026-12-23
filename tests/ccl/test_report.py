"""The otg.ccl_sweep report: applicability, criteria, performance and bandwidth."""

from __future__ import annotations

import re
from importlib.metadata import entry_points
from pathlib import Path

import pandas as pd
import pytest
from fabricgym.analysis import rocev2_protocol_overhead
from fabricgym.reporting import (
    CURRENT_OCCUPANCY_COUNTER,
    WATERMARK_COUNTER,
    ReportRefused,
    RunDataLoader,
    StoredRun,
    generate,
    load_report,
)

from fabricgym_otg._roles import (
    COLLECTIVE_ITERATIONS,
    COLLECTIVE_SUMMARY,
    FLOW_METRICS,
    PORT_METRICS,
)
from fabricgym_otg.ccl._report import (
    BANDWIDTH_DIAGNOSTICS,
    BUFFER_OCCUPANCY,
    FABRIC_HEALTH,
    LATENCY_DIAGNOSTICS,
    PERFORMANCE_TRENDS,
    PORT_COUNTERS,
    REPORT,
)
from fabricgym_otg.ccl._report_sources import (
    build_fct_by_size,
    build_port_totals,
    build_sweep_summary,
    size_label,
)
from fabricgym_otg.ccl._reporting import build_protocol_overhead
from tests.ccl.run_fixtures import (
    IMPLAUSIBLE_LATENCY_NS,
    MIB,
    build_run,
    read_manifest,
    switch_telemetry,
)

pytestmark = pytest.mark.unit

SECTIONS = (
    PERFORMANCE_TRENDS,
    BANDWIDTH_DIAGNOSTICS,
    LATENCY_DIAGNOSTICS,
    PORT_COUNTERS,
    FABRIC_HEALTH,
    BUFFER_OCCUPANCY,
)
LATENCY_CHARTS = (
    "packet_latency_cdf",
    "packet_latency_heatmap_min",
    "packet_latency_heatmap_avg",
    "packet_latency_heatmap_max",
)
BUFFER_CHARTS = ("buffer_watermarks", "buffer_total_watermarks", "buffer_current_occupancy")

_NO_DATA = re.compile(r"No [^<.]*data available|Data not available")


def _chart_id(key: str) -> str:
    """A digest or gap key's chart id: drop ``@<run>`` and ``#<detail row>``."""
    return re.split(r"[@#]", key)[0]


def _drawn(result) -> set[str]:
    return {_chart_id(key) for key in result.figure_digest}


def _generate(run_dir, tmp_path):
    return generate(REPORT, [StoredRun.from_dir(run_dir)], output_dir=tmp_path / "out")


def test_report_loads_by_id():
    assert load_report("otg.ccl_sweep") is REPORT
    (ep,) = entry_points(group="fabricgym.reports", name="otg_ccl_sweep")
    assert ep.load() is REPORT
    assert REPORT.title == "OTG Collective Message-Size Sweep"


def test_refuses_non_ccl_run(tmp_path):
    run = build_run(tmp_path / "other", workload_kind="other")

    with pytest.raises(ReportRefused, match="tags.workload"):
        _generate(run, tmp_path)


def test_report_carries_every_section_in_order():
    assert [s.key for s in REPORT.sections] == [s.key for s in SECTIONS]


def test_generates_on_fixture_run(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    drawn = {_chart_id(key) for key in result.figure_digest}
    for section in SECTIONS:
        ids = {chart.id for chart in section.charts}
        assert ids & drawn, section.key
        gaps = [s for s in result.unmet if _chart_id(s.key) in ids]
        assert gaps == [], section.key
    html = result.html_path.read_text()
    assert not _NO_DATA.search(html), _NO_DATA.search(html)


def test_every_chart_draws(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    drawn = {_chart_id(key) for key in result.figure_digest}
    for section in SECTIONS:
        for chart in section.charts:
            assert chart.id in drawn, chart.id


def test_bandwidth_chart_in_gbit(tmp_path):
    run = build_run(tmp_path / "bw45", bus_bw_gbps=45.0)
    result = _generate(run, tmp_path)

    chart = next(c for c in PERFORMANCE_TRENDS.charts if c.id == "bandwidth_per_size")
    assert "Gbit/s" in chart.chart.y_axis
    digest = result.figure_digest["bandwidth_per_size"]
    assert digest["traces"] == 1
    (first,), (last,) = digest["first"], digest["last"]
    assert first == pytest.approx([128.0, 360.0])
    assert last == pytest.approx([256.0, 360.0])
    # The embedded Plotly figure JSON-escapes the slash.
    assert r'"Bus Bandwidth (Gbit\u002fs)"' in result.html_path.read_text()


def test_criteria_judge_the_otg_summary(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    by_name = {c.id: c for c in result.criteria}
    assert set(by_name) == {
        "min_message_sizes",
        "min_repetitions",
        "jct_positive",
        "cv_within_bound",
        "bandwidth_measurable",
    }
    # The fixture sweeps two sizes, two iterations each.
    assert by_name["min_message_sizes"].status == "fail"
    assert by_name["min_repetitions"].status == "fail"
    assert by_name["jct_positive"].status == "pass"
    assert by_name["bandwidth_measurable"].status == "pass"
    # Sample CV (ddof=1) of [10, 11] and [20, 21] ms: 6.73% and 3.45%.
    assert by_name["cv_within_bound"].status == "pass"
    assert by_name["cv_within_bound"].value == pytest.approx(100 * (0.5**0.5) / 10.5)


def _set_iteration_times(run_dir, times_ms):
    """Rewrite every size's per-iteration completion times to ``times_ms``."""
    manifest = read_manifest(run_dir)
    (trial,) = manifest["artifacts"]["plugins"]["otg.ccl"]["trials"]
    path = run_dir / trial["files"]["iteration"]
    frame = pd.read_csv(path)
    frame["collective_completion_time_ms"] = [times_ms[i] for i in frame["iteration"].astype(int)]
    frame.to_csv(path, index=False)


def test_cv_criterion_uses_the_sample_estimator(tmp_path):
    """[10.0, 11.6] ms: sample CV 10.48% fails the 10% bound; population CV 7.41%
    would pass it, so this pins the estimator to core's repeatability metric."""
    run = build_run(tmp_path / "cv")
    _set_iteration_times(run, [10.0, 11.6])

    result = _generate(run, tmp_path)

    (cv,) = [c for c in result.criteria if c.id == "cv_within_bound"]
    assert cv.value == pytest.approx(100 * 1.6 / (2**0.5) / 10.8)
    assert cv.value == pytest.approx(10.476, abs=1e-3)
    assert cv.status == "fail"


def test_single_iteration_size_has_zero_cv():
    needed = {
        COLLECTIVE_SUMMARY: pd.DataFrame(
            {
                "data_size_bytes": [MIB],
                "bus_bw_gbps": [1.0],
                "algo_bw_gbps": [1.0],
            }
        ),
        COLLECTIVE_ITERATIONS: pd.DataFrame(
            {"data_size_bytes": [MIB], "collective_completion_time_ms": [5.0]}
        ),
    }
    frame = build_sweep_summary(None, needed=needed)
    assert frame["completion_time_cv_pct"].tolist() == [0.0]


@pytest.mark.parametrize(
    ("size_bytes", "label"),
    [
        (512 * 2**10, "512 KB"),
        (MIB, "1 MB"),
        (128 * MIB, "128 MB"),
        (1000 * MIB, "1000 MB"),
        (1536 * MIB, "1.5 GB"),
        (1023.9 * MIB, "1020 MB"),
    ],
)
def test_size_label_is_readable(size_bytes, label):
    assert size_label(size_bytes) == label


def test_zero_minimum_fct_has_no_ratio():
    flows = pd.DataFrame({"data_size_bytes": [MIB, MIB], "completion_time_ms": [0.0, 2.0]})
    frame = build_fct_by_size(None, needed={FLOW_METRICS: flows})
    assert frame["fct_max_min_ratio"].isna().all()


def test_fct_rows_are_keyed_by_readable_size(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    rows = sorted(k for k in result.figure_digest if k.startswith("fct_consistency_table#"))
    assert rows == ["fct_consistency_table#128", "fct_consistency_table#256"]


def test_ccl_run_without_diagnostics_gets_a_finding(tmp_path):
    run = build_run(tmp_path / "no-telemetry", tiers=1)
    result = _generate(run, tmp_path)

    assert any("diagnostic telemetry" in f.message for f in result.findings)


def test_ccl_run_with_switch_buffer_telemetry_gets_no_finding(tmp_path):
    # The live sweep carried gNMI queue-buffer counters and was still told it
    # had no diagnostic telemetry: the check read a manifest field nothing wrote.
    run = build_run(tmp_path / "with-telemetry", timeseries=switch_telemetry(), tiers=1)
    result = _generate(run, tmp_path)

    assert not any("diagnostic telemetry" in f.message for f in result.findings)


# --- Latency, ports, fabric health, buffer occupancy ---------------------------


def test_latency_heatmaps_render_from_otg_qp_metrics(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    charts = {c.id: c.chart for c in LATENCY_DIAGNOSTICS.charts}
    for stat, agg in (("min", "min"), ("avg", "mean"), ("max", "max")):
        spec = charts[f"packet_latency_heatmap_{stat}"]
        assert spec.role == "otg.qp_metrics"
        assert (spec.row, spec.col) == ("source_rank", "destination_rank")
        assert (spec.value, spec.agg) == (f"{stat}_latency_ns", agg)
        # One shared colour range is what makes Min/Avg/Max comparable.
        assert spec.value_range_columns == ["min_latency_ns", "avg_latency_ns", "max_latency_ns"]
        assert f"packet_latency_heatmap_{stat}" in _drawn(result)
    retx = charts["retransmission_heatmap"]
    assert (retx.role, retx.value, retx.agg) == ("otg.qp_metrics", "frames_retx", "sum")
    assert (charts["cnp_nack_scatter"].x, charts["cnp_nack_scatter"].y) == ("cnp_rx", "nack_rx")
    for chart_id in (*LATENCY_CHARTS, "retransmission_heatmap", "cnp_nack_scatter"):
        assert chart_id in _drawn(result), chart_id


def test_implausible_latency_suppresses_every_latency_chart(tmp_path):
    run = build_run(tmp_path / "noise", latency_ns=IMPLAUSIBLE_LATENCY_NS)
    result = _generate(run, tmp_path)

    gaps = {_chart_id(s.key): s.message for s in result.unmet if _chart_id(s.key) in LATENCY_CHARTS}
    assert set(gaps) == set(LATENCY_CHARTS)
    assert all("implausible" in message for message in gaps.values())
    for chart_id in ("retransmission_heatmap", "cnp_nack_scatter"):
        assert chart_id in _drawn(result), chart_id


def test_port_section_renders(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    for chart in PORT_COUNTERS.charts:
        assert chart.id in _drawn(result), chart.id
    columns = {c.id: c.chart for c in PORT_COUNTERS.charts}
    assert columns["port_frames"].ys == ["frames_tx", "frames_rx"]
    assert columns["port_pause_and_crc"].ys == ["pause_frames_rx", "crc_errors"]


def test_port_counters_are_totals_over_the_sweep(tmp_path):
    """The server returns a row per port and data size, its counters restarting each size.

    Charted as they came, a port's bars overlapped and only the largest size showed.
    """
    recorded = pd.read_csv(LIVE_RUN / "artifacts" / "otg-sweep_ports.csv")
    assert len(recorded) > recorded["name"].nunique(), "the recording no longer has several sizes"

    result = _generate(LIVE_RUN, tmp_path)

    totals = recorded.groupby(recorded["name"].astype(str))["frames_tx"].sum()
    digest = result.figure_digest["port_frames@live-fabric"]
    assert digest["points"] == [len(totals)] * 2
    assert digest["first"][0] == [totals.index[0], totals.iloc[0]]
    assert digest["last"][0] == [totals.index[-1], totals.iloc[-1]]
    assert result.figure_digest["port_counters_table@live-fabric"]["points"] == [len(totals)]


def test_port_totals_keep_port_order_and_missing_counters_missing():
    rows = pd.DataFrame(
        {
            "fabric": "f",
            "name": ["b", "a", "b", "a"],
            "location": ["c;2", "c;1", "c;2", "c;1"],
            "frames_tx": [1.0, 2.0, 10.0, 20.0],
            "frames_rx": [1.0, 2.0, 10.0, 20.0],
            "pause_frames_rx": [0.0, 3.0, 0.0, 4.0],
            "ecn_ce_rx": [0.0] * 4,
            "crc_errors": [float("nan")] * 4,
            "frames_retx": [0.0] * 4,
        }
    )
    frame = build_port_totals(None, needed={PORT_METRICS: rows})
    assert frame["name"].tolist() == ["b", "a"]
    assert frame["location"].tolist() == ["c;2", "c;1"]
    assert frame["frames_tx"].tolist() == [11.0, 22.0]
    assert frame["pause_frames_rx"].tolist() == [0.0, 7.0]
    assert frame["crc_errors"].isna().all()
    assert build_port_totals(None, needed={}) is None


def test_fabric_health_renders_from_switch_telemetry(run_two_sizes, tmp_path):
    result = _generate(run_two_sizes, tmp_path)

    assert {"uplink_utilization", "pfc_statistics"} <= _drawn(result)


def test_single_tier_fabric_health_is_not_applicable(tmp_path):
    run = build_run(tmp_path / "flat", timeseries=switch_telemetry(), tiers=1)
    result = _generate(run, tmp_path)

    gap = next(s.message for s in result.unmet if _chart_id(s.key) == "fabric_health")
    assert "single-tier" in gap


def _buffer_statuses(result) -> dict[str, tuple[str, str]]:
    statuses = {s.key: ("unmet", s.message) for s in result.unmet if s.key in BUFFER_CHARTS}
    statuses |= {f.key: ("finding", f.message) for f in result.findings if f.key in BUFFER_CHARTS}
    statuses |= {k: ("render", "") for k in _drawn(result) if k in BUFFER_CHARTS}
    return statuses


def test_buffer_section_uses_public_counter_requirements(tmp_path):
    """A switch with the whole-queue watermark but no shared one: the shared
    chart states what the switch does expose, from ``buffer_counter_status``."""
    telemetry = switch_telemetry([WATERMARK_COUNTER, CURRENT_OCCUPANCY_COUNTER])
    run = build_run(tmp_path / "no-shared", timeseries=telemetry, tiers=2)
    result = _generate(run, tmp_path)

    statuses = _buffer_statuses(result)
    assert statuses["buffer_total_watermarks"][0] == "render"
    assert statuses["buffer_current_occupancy"][0] == "render"
    status, message = statuses["buffer_watermarks"]
    assert status == "finding"
    assert "does not expose" in message
    assert "whole-queue watermark" in message and "current occupancy" in message


def test_no_buffer_telemetry_is_one_gap(tmp_path):
    run = build_run(tmp_path / "no-queues", timeseries=switch_telemetry([]), tiers=2)
    result = _generate(run, tmp_path)

    gaps = {_chart_id(s.key): s.message for s in result.unmet}
    assert gaps["buffer_occupancy"] == "No per-queue buffer occupancy data available."
    assert [f.key for f in result.findings if _chart_id(f.key) in BUFFER_CHARTS] == []
    body, anchor, _ = result.html_path.read_text().partition('<h2 id="coverage">')
    assert anchor, "the coverage section is missing, so this split proves nothing"
    section = body[body.index("Buffer Occupancy Analysis") :]
    assert section.count("No per-queue buffer occupancy data available.") == 1


# --- Recorded live run ----------------------------------------------------------

# Recorded on the pre-1.68 OTG model. Its ports table was converted to the
# 1.68.0 field names (port -> name, device;port -> location, link_speed "400G"
# -> speed 400.0); every other value is as recorded. Re-record it from a live
# run on a 1.68.0 server.
LIVE_RUN = Path(__file__).parent / "fixtures" / "run_live_recorded"


def test_report_accepts_recorded_live_run(tmp_path):
    """A real OTG server's sweep, trimmed and scrubbed by scripts/freeze_live_fixture.py.

    Three sizes, not two: the report's min_message_sizes criterion needs three,
    so a two-size recording could not pin an accepted verdict.
    """
    result = _generate(LIVE_RUN, tmp_path)

    assert result.verdict == "pass"
    assert [c.status for c in result.criteria] == ["pass"] * len(result.criteria)
    drawn = _drawn(result)
    for section in (PERFORMANCE_TRENDS, BANDWIDTH_DIAGNOSTICS, LATENCY_DIAGNOSTICS, PORT_COUNTERS):
        for chart in section.charts:
            assert chart.id in drawn, (section.key, chart.id)
    # The recording has one switch tier and no switch timeseries, so only the
    # tier comparisons and the buffer section may go without data.
    assert {_chart_id(s.key) for s in result.unmet} <= {
        "fabric_health",
        "uplink_utilization",
        "pfc_statistics",
        "buffer_occupancy",
        *BUFFER_CHARTS,
    }
    ports = pd.read_csv(LIVE_RUN / "artifacts" / "otg-sweep_ports.csv")
    assert ports["name"].dtype.kind == "i", "the recording no longer has numeric port names"
    # Recorded after the IB MTU fix: 4096 on a 9000-byte link, so the
    # report's protocol overhead is the 4096 one.
    overhead = build_protocol_overhead(RunDataLoader(LIVE_RUN))
    assert overhead is not None
    assert overhead["protocol_overhead"].tolist() == [pytest.approx(rocev2_protocol_overhead(4096))]
