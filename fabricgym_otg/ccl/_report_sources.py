"""The ``otg.ccl_sweep`` report's derived tables.

Each source here reshapes ``otg.*`` role frames into the table a chart of
the sweep report reads: message-size columns for the x axis and tick labels,
bandwidth in Gbit/s, completion-time CV and the protocol overhead.

Bandwidth is shown and judged in Gbit/s. OTG reports ``bus_bw_gbps`` and
``algo_bw_gbps`` in GB/s, so these sources derive ``bus_bw_gbit`` /
``algo_bw_gbit`` (x 8) from the role frames.

The completion-time CV per size is ``fabricgym.analysis``'s repeatability
metric (sample standard deviation; a size with one iteration has CV 0).

``SOURCES`` is published through the ``otg_ccl_report`` ``fabricgym.sources``
entry point.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import pandas as pd
from fabricgym.analysis import calculate_repeatability_metrics
from fabricgym.reporting import Need, SourceSpec, source_handle

from fabricgym_otg._roles import (
    COLLECTIVE_ITERATIONS,
    COLLECTIVE_SUMMARY,
    FLOW_METRICS,
    PORT_METRICS,
)
from fabricgym_otg.ccl._namespace import NAMESPACE

if TYPE_CHECKING:
    from fabricgym.reporting import RunDataLoader

_MIB = 2**20
_GBIT_PER_GBYTE = 8.0
_PROTOCOL_OVERHEAD = f"{NAMESPACE}.protocol_overhead"


def _readable(value: float) -> str:
    """``value`` to three significant figures, without exponent notation."""
    if value == 0:
        return "0"
    # Every caller passes a value below 1024, which ``g`` prints in full.
    return f"{round(value, 2 - math.floor(math.log10(abs(value)))):g}"


def size_label(size_bytes: float) -> str:
    """A message size in binary units, as the sweep charts tick it ("128 MB")."""
    mb = size_bytes / _MIB
    if mb >= 1024:
        return f"{_readable(mb / 1024)} GB"
    if mb < 1:
        return f"{_readable(mb * 1024)} KB"
    return f"{_readable(mb)} MB"


def _with_sizes(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["data_size_mb"] = frame["data_size_bytes"] / _MIB
    frame["data_size_label"] = frame["data_size_bytes"].map(size_label)
    return frame


def _with_gbit(frame: pd.DataFrame) -> pd.DataFrame:
    for name in ("bus_bw", "algo_bw"):
        frame[f"{name}_gbit"] = pd.to_numeric(frame[f"{name}_gbps"]) * _GBIT_PER_GBYTE
    return frame


def _fabric(frame: pd.DataFrame) -> pd.DataFrame:
    if "fabric" not in frame.columns:
        frame["fabric"] = None
    return frame


def build_sweep_summary(loader: RunDataLoader, *, needed) -> pd.DataFrame | None:
    """The OTG summary per size, in Gbit/s, with completion-time CV and overhead."""
    summary = needed.get(COLLECTIVE_SUMMARY)
    if summary is None or summary.empty:
        return None
    frame = _fabric(_with_gbit(_with_sizes(summary)))
    iterations = needed.get(COLLECTIVE_ITERATIONS)
    if iterations is not None and not iterations.empty:
        time = pd.to_numeric(iterations["collective_completion_time_ms"])
        cv = (
            time.groupby(iterations["data_size_bytes"])
            .agg(lambda samples: calculate_repeatability_metrics(samples.tolist())["cv_pct"])
            .rename("completion_time_cv_pct")
        )
        frame = frame.merge(cv, left_on="data_size_bytes", right_index=True, how="left")
    else:
        frame["completion_time_cv_pct"] = float("nan")
    overhead = needed.get(_PROTOCOL_OVERHEAD)
    frame["protocol_overhead"] = (
        float(overhead["protocol_overhead"].iloc[0])
        if overhead is not None and not overhead.empty
        else float("nan")
    )
    return frame.sort_values("data_size_bytes", ignore_index=True)


def build_sweep_iterations(loader: RunDataLoader, *, needed) -> pd.DataFrame | None:
    """Per-iteration rows in Gbit/s, with start time measured from each size's first."""
    iterations = needed.get(COLLECTIVE_ITERATIONS)
    if iterations is None or iterations.empty:
        return None
    frame = _fabric(_with_gbit(_with_sizes(iterations)))
    start = pd.to_numeric(frame["collective_start_time_ms"])
    frame["start_time_in_size_ms"] = start - start.groupby(frame["data_size_bytes"]).transform(
        "min"
    )
    return frame.sort_values(["data_size_bytes", "iteration"], ignore_index=True)


def build_fct_by_size(loader: RunDataLoader, *, needed) -> pd.DataFrame | None:
    """Min / average / max flow completion time per size, and their max/min ratio."""
    flows = needed.get(FLOW_METRICS)
    if flows is None or flows.empty:
        return None
    fct = pd.to_numeric(flows["completion_time_ms"]).groupby(flows["data_size_bytes"])
    frame = pd.DataFrame(
        {"fct_min_ms": fct.min(), "fct_avg_ms": fct.mean(), "fct_max_ms": fct.max()}
    ).reset_index()
    # A zero minimum leaves the ratio undefined rather than infinite.
    frame["fct_max_min_ratio"] = frame["fct_max_ms"] / frame["fct_min_ms"].where(
        frame["fct_min_ms"] > 0
    )
    frame["fabric"] = flows["fabric"].iloc[0] if "fabric" in flows.columns else None
    return _with_sizes(frame)


def build_sweep_flows(loader: RunDataLoader, *, needed) -> pd.DataFrame | None:
    """The OTG flow rows with the size columns the FCT table keys its rows on."""
    flows = needed.get(FLOW_METRICS)
    if flows is None or flows.empty:
        return None
    return _with_sizes(flows)


def build_port_totals(loader: RunDataLoader, *, needed) -> pd.DataFrame | None:
    """Each port's counters summed over the run, in the order the ports first appear.

    OTG returns a row per port and data size, its counters restarting at each
    size, and the row does not name its size, so only the totals can be
    labelled. A counter no row reports stays missing rather than reading 0.
    """
    ports = needed.get(PORT_METRICS)
    if ports is None or ports.empty:
        return None
    counters = ports[list(_PORT_COUNTERS)].apply(pd.to_numeric)
    totals = counters.groupby([ports["name"], ports["location"]], sort=False, dropna=False)
    frame = totals.sum(min_count=1).reset_index()
    frame["fabric"] = ports["fabric"].iloc[0] if "fabric" in ports.columns else None
    return frame


_PORT_COUNTERS = (
    "frames_tx",
    "frames_rx",
    "pause_frames_rx",
    "ecn_ce_rx",
    "crc_errors",
    "frames_retx",
)
_SIZE_COLUMNS = ("fabric", "data_size_bytes", "data_size_mb", "data_size_label")

SWEEP = source_handle(
    f"{NAMESPACE}.sweep_summary",
    [
        *_SIZE_COLUMNS,
        "collective",
        "iterations",
        "avg_collective_time_ms",
        "bus_bw_gbit",
        "algo_bw_gbit",
        "ideal_percentage",
        "pfc_rx",
        "ecn_ce_rx",
        "frames_retx",
        "completion_time_cv_pct",
        "protocol_overhead",
    ],
)
ITER = source_handle(
    f"{NAMESPACE}.sweep_iterations",
    [
        *_SIZE_COLUMNS,
        "iteration",
        "collective_completion_time_ms",
        "start_time_in_size_ms",
        "bus_bw_gbit",
        "algo_bw_gbit",
    ],
)
FCT = source_handle(
    f"{NAMESPACE}.fct_by_size",
    [*_SIZE_COLUMNS, "fct_min_ms", "fct_avg_ms", "fct_max_ms", "fct_max_min_ratio"],
)
SWEEP_FLOWS = source_handle(
    f"{NAMESPACE}.sweep_flows",
    [*_SIZE_COLUMNS, "iteration", "source_rank", "destination_rank", "completion_time_ms"],
)
PORT_TOTALS = source_handle(
    f"{NAMESPACE}.port_totals",
    ["fabric", "name", "location", *_PORT_COUNTERS],
    empty="No per-port counter data available.",
)

SOURCES: list[SourceSpec] = [
    SourceSpec(
        name=SWEEP,
        builder=build_sweep_summary,
        needs=[
            Need(name=COLLECTIVE_SUMMARY, optional=False),
            Need(name=COLLECTIVE_ITERATIONS),
            Need(name=_PROTOCOL_OVERHEAD),
        ],
        description="The OTG collective summary per data size, bandwidth in Gbit/s.",
    ),
    SourceSpec(
        name=ITER,
        builder=build_sweep_iterations,
        needs=[Need(name=COLLECTIVE_ITERATIONS, optional=False)],
        description="The OTG collective iterations, bandwidth in Gbit/s.",
    ),
    SourceSpec(
        name=FCT,
        builder=build_fct_by_size,
        needs=[Need(name=FLOW_METRICS, optional=False)],
        description="Flow completion time min / average / max per data size.",
    ),
    SourceSpec(
        name=SWEEP_FLOWS,
        builder=build_sweep_flows,
        needs=[Need(name=FLOW_METRICS, optional=False)],
        description="The OTG flow rows with message-size columns.",
    ),
    SourceSpec(
        name=PORT_TOTALS,
        builder=build_port_totals,
        needs=[Need(name=PORT_METRICS, optional=False)],
        description="The OTG port counters, summed per port over every data size.",
    ),
]
