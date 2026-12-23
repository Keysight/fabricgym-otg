"""Reporting sources this plugin publishes for the ``otg.ccl`` workload.

Each OTG metrics table the workload stores (one CSV per table per trial) is
exposed as one run-grain source filling the matching ``otg.*`` role. The CSV
columns are already the roles' column names, so no source needs an adapter,
and every extra OTG column passes through for charts that want it.

``SOURCES`` is what the ``fabricgym.sources`` entry point hands back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import structlog
from fabricgym.analysis import rocev2_protocol_overhead
from fabricgym.reporting import (
    Outcome,
    Requirement,
    RoleBinding,
    SourceSpec,
    custom,
    read_artifact,
)

from fabricgym_otg._roles import (
    COLLECTIVE_ITERATIONS,
    COLLECTIVE_SUMMARY,
    FLOW_METRICS,
    PORT_METRICS,
    QP_METRICS,
    ROLES,
)
from fabricgym_otg.ccl._namespace import NAMESPACE

if TYPE_CHECKING:
    from collections.abc import Callable

    from fabricgym.reporting import RunDataLoader

_log = structlog.get_logger(__name__)

# Real per-hop latency is microseconds. When latency instrumentation is not
# enabled on the traffic generator, the latency columns hold timestamp-wrap
# noise whose median sits in the seconds, so anything this far above real
# latency can only be that noise.
_QP_LATENCY_PLAUSIBLE_MAX_NS = 100e6  # 100 ms


def _read(loader: RunDataLoader, table: str) -> pd.DataFrame | None:
    """Concatenate every trial's CSV for one table; None when none is usable.

    Non-fatal: a missing or corrupt file logs a warning and is skipped.
    """
    frames: list[pd.DataFrame] = []
    for trial in loader.plugin_artifact_paths(NAMESPACE):
        rel = (trial.get("files") or {}).get(table)
        if not rel:
            continue
        try:
            frames.append(read_artifact(loader.run_path / rel))
        except Exception as exc:  # a missing/corrupt artifact is non-fatal
            _log.warning("otg_ccl_artifact_read_failed", table=table, error=str(exc))
    if not frames:
        return None
    df = pd.concat(frames, ignore_index=True)
    df["fabric"] = loader.topology_name()
    return df


def _str_columns(role: str) -> list[str]:
    (spec,) = (s for s in ROLES if s.name == role)
    return [c.name for c in spec.schema.columns if c.dtype is str]


def _as_str(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Restore the role's string columns that the CSV round trip made numeric.

    A traffic generator may name ports ``11``, ``13``; read back from CSV,
    pandas infers int64 and the role's ``str`` column fails its schema.
    Missing cells stay missing rather than becoming the string ``"nan"``.
    """
    for column in columns:
        if column in frame.columns:
            frame[column] = frame[column].map(lambda v: v if pd.isna(v) else str(v))
    return frame


def _table_builder(table: str, role: str) -> Callable[[RunDataLoader], pd.DataFrame | None]:
    str_columns = _str_columns(role)

    def build(loader: RunDataLoader) -> pd.DataFrame | None:
        frame = _read(loader, table)
        return None if frame is None else _as_str(frame, str_columns)

    build.__name__ = f"build_{table}"
    return build


build_summary = _table_builder("summary", COLLECTIVE_SUMMARY)
build_iteration = _table_builder("iteration", COLLECTIVE_ITERATIONS)
build_flows = _table_builder("flows", FLOW_METRICS)
build_qpairs = _table_builder("qpairs", QP_METRICS)
build_ports = _table_builder("ports", PORT_METRICS)


def build_protocol_overhead(loader: RunDataLoader) -> pd.DataFrame | None:
    """One row carrying the RoCEv2 protocol overhead factor of the run's IB MTU.

    Reads the RoCEv2 IB MTU the run recorded as sent. It is not derived from
    the Ethernet MTU: OTG's ``ib_mtu`` has its own default (1024), so a run
    that recorded none ran at whatever its server applied, which the Ethernet
    MTU does not say. None then, and when ranks used different IB MTUs or the
    value is unreadable; a consumer's optional column stays null.
    """
    entry = (loader.manifest().get("plugin_artifacts") or {}).get(f"{NAMESPACE}.ib_mtu")
    value = entry.get("value") if isinstance(entry, dict) else None
    if value in (None, ""):
        return None
    try:
        ib_mtu = int(value)
    except (TypeError, ValueError):
        _log.warning("otg_ccl_unusable_ib_mtu", value=value)
        return None
    return pd.DataFrame({"protocol_overhead": [float(rocev2_protocol_overhead(ib_mtu))]})


def _implausible_latency_outcome(frame: pd.DataFrame | None) -> Outcome:
    """Unmet when the latency columns hold timestamp-wrap noise.

    Scoped to the latency columns by the requirement's ``columns``, so it
    suppresses latency charts without touching retransmission charts built
    from the same table.
    """
    if frame is None or "avg_latency_ns" not in frame.columns:
        return Outcome("satisfied")
    avg = pd.to_numeric(frame["avg_latency_ns"], errors="coerce").dropna()
    if avg.empty or avg.median() <= _QP_LATENCY_PLAUSIBLE_MAX_NS:
        return Outcome("satisfied")
    return Outcome(
        "unmet",
        "Per-QP latency in this run is implausible "
        f"(median average latency {avg.median() / 1e9:.1f} s; real per-hop latency is "
        "microseconds) and has been suppressed. This is the signature of latency "
        "instrumentation that was not enabled on the traffic generator.",
    )


LATENCY_IS_PLAUSIBLE: Requirement = custom(
    "Per-QP latency in this run is plausible",
    _implausible_latency_outcome,
    scope="chart",
    unknown="satisfied",
    kind="source",
    columns=("min_latency_ns", "avg_latency_ns", "max_latency_ns"),
    binding=QP_METRICS,
)
"""Suppresses a latency chart whose data is timestamp-wrap noise.

``unknown="satisfied"``: a run with no QP table has not been shown to have bad
latency; that absence is the chart's own placeholder to report.
"""


SOURCES: list[SourceSpec] = [
    SourceSpec(
        name=f"{NAMESPACE}.summary",
        description="The run's OTG summary table: one row per data size, aggregated over iterations.",
        builder=build_summary,
        grain="run",
        provides=[RoleBinding(role=COLLECTIVE_SUMMARY)],
    ),
    SourceSpec(
        name=f"{NAMESPACE}.iteration",
        description="The run's OTG iteration table: one row per data size and iteration.",
        builder=build_iteration,
        grain="run",
        provides=[RoleBinding(role=COLLECTIVE_ITERATIONS)],
    ),
    SourceSpec(
        name=f"{NAMESPACE}.flows",
        description="The run's OTG flow table: one row per data size, iteration and rank pair.",
        builder=build_flows,
        grain="run",
        provides=[RoleBinding(role=FLOW_METRICS)],
    ),
    SourceSpec(
        name=f"{NAMESPACE}.qpairs",
        description="The run's OTG queue-pair table: one row per data size, rank pair and QP, aggregated over iterations.",
        builder=build_qpairs,
        grain="run",
        provides=[RoleBinding(role=QP_METRICS)],
        requirements=[LATENCY_IS_PLAUSIBLE],
    ),
    SourceSpec(
        name=f"{NAMESPACE}.ports",
        description="The run's OTG port table: one row per port and data size, with the port's frame and congestion counters for that size.",
        builder=build_ports,
        grain="run",
        provides=[RoleBinding(role=PORT_METRICS)],
    ),
    SourceSpec(
        name=f"{NAMESPACE}.protocol_overhead",
        description="One row: the RoCEv2 protocol overhead factor for the IB MTU the run sent; empty when the run recorded none or its ranks differed.",
        builder=build_protocol_overhead,
        grain="run",
    ),
]
