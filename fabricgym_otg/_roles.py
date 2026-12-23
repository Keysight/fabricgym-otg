"""The ``otg.*`` response-model roles this plugin publishes.

Column names are the OTG ``CollectiveCommunications.SingleCollective``
metric field names verbatim. Each role declares only the columns analysis
depends on; any other column OTG returns passes through, because role
validation checks required columns only. No role declares a ``row_grain``:
a run may concatenate the rows of several trials.

Bandwidth columns named ``*_gbps`` are GB/s (gigabytes), as OTG defines
them.

``ROLES`` is what the ``fabricgym.roles`` entry point hands back.
"""

from __future__ import annotations

from fabricgym.reporting import Column, RoleSpec, TableSchema

COLLECTIVE_SUMMARY = "otg.collective_summary"
COLLECTIVE_ITERATIONS = "otg.collective_iterations"
FLOW_METRICS = "otg.flow_metrics"
QP_METRICS = "otg.qp_metrics"
PORT_METRICS = "otg.port_metrics"

_SIZE = Column(name="data_size_bytes", dtype=int, unit="B")


def _floats(*names: str) -> list[Column]:
    return [Column(name=n, dtype=float) for n in names]


ROLES: list[RoleSpec] = [
    RoleSpec(
        name=COLLECTIVE_SUMMARY,
        version="1.0.0",
        description=(
            "OTG collective-communications single-collective summary metrics: "
            "one row per data size, aggregated over iterations."
        ),
        schema=TableSchema(
            columns=[
                _SIZE,
                Column(name="collective", dtype=str),
                Column(name="iterations", dtype=int),
                Column(name="avg_collective_time_ms", dtype=float, unit="ms"),
                Column(name="algo_bw_gbps", dtype=float, unit="GB/s"),
                Column(name="bus_bw_gbps", dtype=float, unit="GB/s"),
                Column(name="ideal_percentage", dtype=float, unit="%"),
                *_floats("pfc_rx", "ecn_ce_rx", "frames_retx"),
            ]
        ),
    ),
    RoleSpec(
        name=COLLECTIVE_ITERATIONS,
        version="1.0.0",
        description=(
            "OTG collective-communications single-collective iteration metrics: "
            "one row per data size and iteration."
        ),
        schema=TableSchema(
            columns=[
                _SIZE,
                Column(name="collective", dtype=str),
                Column(name="iteration", dtype=int),
                Column(name="collective_start_time_ms", dtype=float, unit="ms"),
                Column(name="collective_completion_time_ms", dtype=float, unit="ms"),
                Column(name="bus_bw_gbps", dtype=float, unit="GB/s"),
                Column(name="algo_bw_gbps", dtype=float, unit="GB/s"),
            ]
        ),
    ),
    RoleSpec(
        name=FLOW_METRICS,
        version="1.0.0",
        description=(
            "OTG collective-communications single-collective flow metrics: "
            "one row per data size, iteration and rank pair."
        ),
        schema=TableSchema(
            columns=[
                _SIZE,
                Column(name="iteration", dtype=int),
                Column(name="source_rank", dtype=int),
                Column(name="destination_rank", dtype=int),
                Column(name="completion_time_ms", dtype=float, unit="ms"),
            ]
        ),
    ),
    RoleSpec(
        name=QP_METRICS,
        version="1.0.0",
        description=(
            "OTG collective-communications single-collective QP metrics: "
            "one row per data size, rank pair and QP, aggregated over iterations."
        ),
        schema=TableSchema(
            columns=[
                _SIZE,
                Column(name="source_rank", dtype=int),
                Column(name="destination_rank", dtype=int),
                Column(name="min_latency_ns", dtype=float, unit="ns"),
                Column(name="avg_latency_ns", dtype=float, unit="ns"),
                Column(name="max_latency_ns", dtype=float, unit="ns"),
                *_floats("frames_retx", "ecn_ce_rx", "cnp_tx", "cnp_rx", "nack_rx"),
            ]
        ),
    ),
    RoleSpec(
        name=PORT_METRICS,
        version="2.0.0",
        description=(
            "OTG collective-communications single-collective port metrics: "
            "one row per port and data size, the port named and located as the config "
            "declared it, with its frame and congestion counters for that size."
        ),
        schema=TableSchema(
            columns=[
                Column(name="name", dtype=str),
                Column(name="location", dtype=str),
                *_floats(
                    "frames_tx",
                    "frames_rx",
                    "pause_frames_rx",
                    "ecn_ce_rx",
                    "crc_errors",
                    "frames_retx",
                ),
            ]
        ),
    ),
]
