from __future__ import annotations

import pandas as pd
import pytest

from fabricgym_otg.ccl._workload_metrics import to_workload_metrics

MIB = 2**20


def _summary(*sizes: int, **extra: object) -> pd.DataFrame:
    return pd.DataFrame([{"data_size_bytes": s, "ideal_percentage": 80.0, **extra} for s in sizes])


def _iteration(size: int, times_ms: list[float], bw: float = 45.0) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "data_size_bytes": size,
                "iteration": i,
                "collective_completion_time_ms": t,
                "bus_bw_gbps": bw,
            }
            for i, t in enumerate(times_ms)
        ]
    )


def test_bus_bandwidth_converted_to_gbit() -> None:
    m = to_workload_metrics(_summary(MIB), _iteration(MIB, [10.0, 10.0]), None)
    assert m.sweep_results[0]["throughput_gbps"] == 360.0
    assert m.sweep_results[0]["effective_bandwidth_gbps"] == 360.0
    assert m.throughput_gbps == 360.0


def test_jct_samples_seconds() -> None:
    m = to_workload_metrics(_summary(MIB), _iteration(MIB, [10.0, 12.0]), None)
    row = m.sweep_results[0]
    assert row["jct_samples"] == pytest.approx([0.010, 0.012])
    assert row["jct_mean"] == pytest.approx(0.011)
    assert row["jct_min"] == pytest.approx(0.010)
    assert row["jct_max"] == pytest.approx(0.012)
    assert row["repetitions"] == 2
    assert row["message_size_mb"] == 1.0
    assert row["ideal_pct_mean"] == 80.0
    assert "jct_cv_pct" in row and "distribution_flag" in row
    assert m.jct_seconds == pytest.approx(0.011)


def test_one_row_per_size_sorted() -> None:
    iteration = pd.concat([_iteration(2 * MIB, [5.0]), _iteration(MIB, [10.0, 12.0])])
    m = to_workload_metrics(_summary(2 * MIB, MIB), iteration, None)
    assert [r["message_size_mb"] for r in m.sweep_results] == [1.0, 2.0]
    assert [r["repetitions"] for r in m.sweep_results] == [2, 1]
    assert m.jct_seconds == pytest.approx((0.010 + 0.012 + 0.005) / 3)


def test_congestion_columns_carried() -> None:
    summary = _summary(MIB, pfc_rx=7, ecn_ce_rx=3, frames_retx=1)
    row = to_workload_metrics(summary, _iteration(MIB, [10.0]), None).sweep_results[0]
    assert (row["pfc_rx"], row["ecn_ce_rx"], row["frames_retx"]) == (7, 3, 1)
    bare = to_workload_metrics(_summary(MIB), _iteration(MIB, [10.0]), None)
    assert "pfc_rx" not in bare.sweep_results[0]


def test_fct_from_flows() -> None:
    flows = pd.DataFrame({"completion_time_ms": [1.0, 2.0, 3.0]})
    it = _iteration(MIB, [10.0, 12.0])
    m = to_workload_metrics(_summary(MIB), it, flows)
    assert m.fct_samples == pytest.approx([0.001, 0.002, 0.003])
    for empty in (None, pd.DataFrame()):
        m = to_workload_metrics(_summary(MIB), it, empty)
        assert m.fct_samples == pytest.approx([0.010, 0.012])


def test_missing_iteration_rows_raises() -> None:
    with pytest.raises(ValueError, match=str(2 * MIB)):
        to_workload_metrics(_summary(MIB, 2 * MIB), _iteration(MIB, [10.0]), None)


def test_empty_summary_raises() -> None:
    with pytest.raises(ValueError, match="empty"):
        to_workload_metrics(pd.DataFrame(), pd.DataFrame(), None)


def test_non_positive_jct_raises_naming_size() -> None:
    with pytest.raises(ValueError, match=str(MIB)):
        to_workload_metrics(_summary(MIB), _iteration(MIB, [10.0, 0.0]), None)


def test_utilization_only_with_measured_bandwidth() -> None:
    args = (_summary(MIB), _iteration(MIB, [10.0]), None)
    assert "bandwidth_utilization_pct" not in to_workload_metrics(*args).sweep_results[0]
    zero = to_workload_metrics(*args, measured_bandwidth_gbps=0.0)
    assert "bandwidth_utilization_pct" not in zero.sweep_results[0]
    row = to_workload_metrics(*args, measured_bandwidth_gbps=720.0).sweep_results[0]
    assert row["bandwidth_utilization_pct"] == pytest.approx(50.0)


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("summary", "data_size_bytes"),
        ("summary", "ideal_percentage"),
        ("iteration", "data_size_bytes"),
        ("iteration", "collective_completion_time_ms"),
        ("iteration", "bus_bw_gbps"),
        ("flows", "completion_time_ms"),
    ],
)
def test_missing_required_column_names_table_and_column(table: str, column: str) -> None:
    frames = {
        "summary": _summary(MIB),
        "iteration": _iteration(MIB, [10.0]),
        "flows": pd.DataFrame([{"completion_time_ms": 9.0, "source_rank": 0}]),
    }
    frames[table] = frames[table].drop(columns=[column])
    with pytest.raises(ValueError, match=f"OTG {table} table has no {column!r} column"):
        to_workload_metrics(frames["summary"], frames["iteration"], frames["flows"])
