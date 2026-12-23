"""Map the OTG summary, iteration and flow tables onto ``WorkloadMetrics``."""

from __future__ import annotations

from typing import Any

import pandas as pd
from fabricgym.analysis import (
    calculate_repeatability_metrics,
    calculate_robust_metrics,
    validate_distribution,
)
from fabricgym.workloads import WorkloadMetrics

# OTG reports bandwidth in GB/s under ``_gbps`` names; FabricGym wants Gbit/s.
_GBYTE_TO_GBIT = 8

_CONGESTION_COLUMNS = ("pfc_rx", "ecn_ce_rx", "frames_retx")


def _require(frame: pd.DataFrame, table: str, columns: tuple[str, ...]) -> None:
    """Fail naming the table and column, not with a bare ``KeyError``."""
    for column in columns:
        if column not in frame.columns:
            raise ValueError(
                f"OTG {table} table has no {column!r} column; columns present: "
                f"{sorted(map(str, frame.columns))}"
            )


def _attach_sample_statistics(result: dict[str, Any], jcts: list[float]) -> None:
    repeat = calculate_repeatability_metrics(jcts)
    result["jct_std"] = repeat["std"]
    result["jct_cv_pct"] = repeat["cv_pct"]
    result["ci_95_lower"] = repeat["ci_95_lower"]
    result["ci_95_upper"] = repeat["ci_95_upper"]
    result["passes_repeatability"] = repeat["passes_repeatability"]

    robust = calculate_robust_metrics(jcts)
    result["jct_median"] = robust["median"]
    result["outlier_count"] = robust["outlier_count"]
    result["data_quality"] = robust["data_quality"]

    result["distribution_flag"] = validate_distribution(jcts)["distribution_flag"]


def to_workload_metrics(
    summary: pd.DataFrame,
    iteration: pd.DataFrame,
    flows: pd.DataFrame | None,
    *,
    measured_bandwidth_gbps: float | None = None,
) -> WorkloadMetrics:
    """Build ``WorkloadMetrics`` with one ``sweep_results`` row per data size."""
    if summary.empty:
        raise ValueError("OTG summary table is empty; the trial produced no results")
    _require(summary, "summary", ("data_size_bytes", "ideal_percentage"))
    _require(
        iteration, "iteration", ("data_size_bytes", "collective_completion_time_ms", "bus_bw_gbps")
    )
    if flows is not None and not flows.empty:
        _require(flows, "flows", ("completion_time_ms",))

    sweep_results: list[dict[str, Any]] = []
    all_jct_s: list[float] = []
    all_bw_gbps: list[float] = []

    for size_b, size_rows in summary.groupby("data_size_bytes"):
        size = int(size_b)
        rows = iteration[iteration["data_size_bytes"] == size_b]
        if rows.empty:
            raise ValueError(
                f"OTG iteration table has no rows for data_size_bytes={size} "
                "but the summary does; iteration data is incomplete"
            )
        jcts = [float(v) / 1000.0 for v in rows["collective_completion_time_ms"]]
        if any(jct <= 0 for jct in jcts):
            raise ValueError(
                f"OTG iteration table has non-positive collective_completion_time_ms "
                f"for data_size_bytes={size}; the server reported a zero or negative time"
            )
        bws = [float(v) * _GBYTE_TO_GBIT for v in rows["bus_bw_gbps"]]
        ideals = [float(v) for v in size_rows["ideal_percentage"]]

        mean_bw = sum(bws) / len(bws)
        result: dict[str, Any] = {
            "message_size_mb": size / 2**20,
            "repetitions": len(jcts),
            "jct_mean": sum(jcts) / len(jcts),
            "jct_min": min(jcts),
            "jct_max": max(jcts),
            "jct_samples": jcts,
            "throughput_gbps": mean_bw,
            "effective_bandwidth_gbps": mean_bw,
            "ideal_pct_mean": sum(ideals) / len(ideals),
        }
        if measured_bandwidth_gbps is not None and measured_bandwidth_gbps > 0:
            result["bandwidth_utilization_pct"] = mean_bw / measured_bandwidth_gbps * 100
        for column in _CONGESTION_COLUMNS:
            if column in size_rows:
                result[column] = size_rows[column].sum().item()
        _attach_sample_statistics(result, jcts)
        sweep_results.append(result)
        all_jct_s.extend(jcts)
        all_bw_gbps.extend(bws)

    if flows is not None and not flows.empty:
        fct_samples = [float(v) / 1000.0 for v in flows["completion_time_ms"]]
    else:
        fct_samples = all_jct_s

    return WorkloadMetrics(
        jct_seconds=sum(all_jct_s) / len(all_jct_s),
        throughput_gbps=sum(all_bw_gbps) / len(all_bw_gbps),
        fct_samples=fct_samples,
        sweep_results=sweep_results,
    )
