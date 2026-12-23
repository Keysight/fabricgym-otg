"""``otg.ccl_sweep``: the OTG collective message-size sweep report.

One page per run set of ``ccl`` runs: bandwidth, completion time, flow
fairness, per-QP latency, port counters, fabric health and buffer occupancy
across a message-size sweep, judged against the sweep's acceptance criteria.
The report is authored over the ``otg.*`` roles. Its fabric health and
buffer occupancy sections read core's public telemetry tables through
public ``fabricgym.reporting``.

Bandwidth is shown and judged in Gbit/s: the report's derived tables
(``_report_sources``) convert OTG's GB/s, and the criterion thresholds are
in Gbit/s. The bandwidth charts plot OTG's bus bandwidth. Where OTG reports
no per-iteration utilization or link capacity, ``ideal_percentage_per_size``
(OTG's per-size percentage of ideal) is the measure shown. The latency
section carries per-QP ``retransmission_heatmap`` and ``cnp_nack_scatter``
charts, and the ``port_counters`` section is OTG's per-port table.

``REPORT`` is published through ``fabricgym.reports``.
"""

from __future__ import annotations

import dataclasses
from typing import Literal

from fabricgym.reporting import (
    CURRENT_OCCUPANCY_COUNTER,
    INTERFACE_RATES,
    PFC_TOTALS,
    QUEUE_OCCUPANCY,
    QUEUE_TOTAL_WATERMARKS,
    QUEUE_WATERMARKS,
    SHARED_WATERMARK_COUNTER,
    WATERMARK_COUNTER,
    BarSpec,
    CdfSpec,
    Chart,
    Criterion,
    ExpandableTableSpec,
    GroupedBarSpec,
    HeatmapSpec,
    LineSpec,
    Report,
    ScatterSpec,
    Section,
    TableSpec,
    any_run,
    buffer_counter_status,
    column,
    finding,
    has_diagnostic_telemetry,
    has_queue_buffer_telemetry,
    refuse,
    requirement,
    requires_tiers,
    role,
)

from fabricgym_otg._roles import QP_METRICS
from fabricgym_otg.ccl._report_sources import FCT, ITER, PORT_TOTALS, SWEEP, SWEEP_FLOWS

RATES, PFC, WATERMARKS = INTERFACE_RATES, PFC_TOTALS, QUEUE_WATERMARKS

# A role, not a source: any provider that fills it renders these charts.
PER_QP = role(QP_METRICS, empty="No per-QP data available.")

# --- Does this report apply to these runs? ----------------------------------


@requirement("the run was produced by the ccl workload")
def produced_by_ccl(run):
    workload = run.manifest.get("tags.workload")
    if workload != "ccl":
        return refuse(
            f"tags.workload is {workload!r}: this report describes runs of the OTG "
            "collective-communications workload (tags.workload='ccl') only"
        )


@requirement("the run's manifest carries a metrics block")
def has_metrics(run):
    if not run.manifest.get("metrics"):
        return refuse("manifest carries no metrics block; there is nothing to report on")


# For the next two, an *absent* field predates the schema and is fine;
# a field that is present and wrong is a positive statement and refuses.


@requirement("the run's metrics.type is 'sweep'")
def is_sweep(run):
    if not run.manifest.has("metrics.type"):
        return None
    kind = run.manifest.get("metrics.type")
    if kind != "sweep":
        return refuse(
            f"metrics.type is {kind!r}: this run is not a message-size sweep, "
            "which is the only thing this report describes"
        )


@requirement("the run declares the dimension it swept")
def declares_sweep_dimension(run):
    if run.manifest.has("metrics.sweep_dimension") and not run.manifest.get(
        "metrics.sweep_dimension"
    ):
        return refuse(
            "manifest declares metrics.sweep_dimension empty: this run swept no dimension"
        )


@requirement("a lossless run carries diagnostic telemetry")
def lossless_has_diagnostics(run):
    m = run.manifest
    lossless = m.get("tags.workload") == "ccl" or m.get("topology.transport_type") in (
        "rdma",
        "infiniband",
    )
    if lossless and not has_diagnostic_telemetry(run.loader):
        return finding(
            "Lossless workload detected without diagnostic telemetry. "
            "Consider collecting PFC counters and buffer occupancy data."
        )


# --- Acceptance criteria: a shortfall labels the run, never refuses it ------

ACCEPTANCE = [
    Criterion(
        "min_message_sizes",
        "the sweep covers at least 3 message sizes",
        SWEEP.data_size_bytes.count() >= 3,
    ),
    Criterion(
        "min_repetitions",
        "every message size was repeated at least 5 times",
        SWEEP.iterations.min() >= 5,
    ),
    Criterion(
        "jct_positive",
        "every message size completed with a positive collective completion time",
        SWEEP.avg_collective_time_ms.min() > 0.0,
    ),
    Criterion(
        "cv_within_bound",
        "collective completion time varies by under 10% across iterations",
        SWEEP.completion_time_cv_pct.max() < 10.0,
    ),
    Criterion(
        "bandwidth_measurable",
        "every message size reports a measurable bus bandwidth",
        SWEEP.bus_bw_gbit.min() > 0.0,
    ),
]


# --- Sections ----------------------------------------------------------------

PERFORMANCE_TRENDS = Section(
    "performance_trends",
    "Primary Performance Trends",
    per_fabric=False,
    charts=[
        Chart(
            "summary_table",
            TableSpec(
                title="Summary Table",
                source=SWEEP,
                columns=[
                    column(SWEEP.data_size_label, "Message Size"),
                    column(SWEEP.collective, "Collective"),
                    column(SWEEP.protocol_overhead, "Protocol Overhead (H)", ".4f"),
                    column(SWEEP.avg_collective_time_ms, "Avg Completion Time (ms)", ".4f"),
                    column(SWEEP.bus_bw_gbit, "Avg Bus BW (Gbit/s)", ".2f"),
                    column(SWEEP.algo_bw_gbit, "Avg Algo BW (Gbit/s)", ".2f"),
                    column(SWEEP.ideal_percentage, "Ideal (%)", ".1f"),
                    column(SWEEP.pfc_rx, "PFC Rx", ".0f"),
                    column(SWEEP.ecn_ce_rx, "ECN CE Rx", ".0f"),
                    column(SWEEP.frames_retx, "Frames ReTx", ".0f"),
                    column(SWEEP.iterations, "Iterations", ".0f"),
                ],
            ),
            what="Per-message-size summary of throughput, congestion signals, and reliability.",
            why="The primary at-a-glance comparison of fabric behavior across the size sweep.",
        ),
        Chart(
            "bandwidth_per_size",
            LineSpec(
                title="Bus Bandwidth per Message Size",
                source=SWEEP,
                x=SWEEP.data_size_mb,
                y=SWEEP.bus_bw_gbit,
                color_by=SWEEP.fabric,
                markers=True,
                x_format="msg_size",
                x_axis="Message Size",
                y_axis="Bus Bandwidth (Gbit/s)",
            ),
            what=(
                "Average bus bandwidth of each message size, as the traffic generator "
                "measured it over the size's iterations."
            ),
            why=(
                "Bus bandwidth normalizes a collective's data rate by its algorithm, so "
                "it compares directly against per-link capacity across sizes."
            ),
        ),
        Chart(
            "bandwidth_trend",
            LineSpec(
                title="Bus Bandwidth over Time",
                source=ITER,
                x=ITER.start_time_in_size_ms,
                y=ITER.bus_bw_gbit,
                color_by=ITER.data_size_label,
                markers=True,
                x_axis="Elapsed Time (ms)",
                y_axis="Bus Bandwidth (Gbit/s)",
            ),
            what=(
                "Per-iteration bus bandwidth over elapsed time, one line per message size; "
                "each size's line shares a common time axis starting at its first iteration."
            ),
            why=(
                "Shows whether throughput held steady across iterations or drifted, which "
                "a per-size average hides."
            ),
        ),
        Chart(
            "completion_time_trend",
            LineSpec(
                title="Collective Completion Time per Iteration",
                source=ITER,
                x=ITER.iteration,
                y=ITER.collective_completion_time_ms,
                color_by=ITER.data_size_label,
                markers=True,
                x_axis="Iteration",
                y_axis="Completion Time (ms)",
            ),
            what="Each iteration's collective completion time, one line per message size.",
            why=(
                "A collective is only as fast as its slowest iteration; outliers here are "
                "what the completion-time CV criterion judges."
            ),
        ),
        Chart(
            "ideal_percentage_per_size",
            LineSpec(
                title="Percentage of Ideal",
                source=SWEEP,
                x=SWEEP.data_size_mb,
                y=SWEEP.ideal_percentage,
                color_by=SWEEP.fabric,
                markers=True,
                x_format="msg_size",
                x_axis="Message Size",
                y_axis="Ideal (%)",
            ),
            what=(
                "The traffic generator's measure of each message size's performance as a "
                "percentage of the ideal for the configured ports."
            ),
            why=(
                "Normalizes throughput against link speed so fabrics of different "
                "capacities compare directly."
            ),
        ),
        Chart(
            "fct_max_min_ratio",
            LineSpec(
                title="Flow Completion Time Max / Min Ratio",
                source=FCT,
                x=FCT.data_size_mb,
                y=FCT.fct_max_min_ratio,
                color_by=FCT.fabric,
                markers=True,
                x_format="msg_size",
                hline=1.0,
                y_floor=1.0,
                y_ceil_step=1.0,
                x_axis="Message Size",
                y_axis="max(FCT) / min(FCT)",
            ),
            what=(
                "The ratio of the slowest to the fastest flow completion time within "
                "each message size — a direct diagnostic of flow-level fairness."
            ),
            why=(
                "A collective operation completes at the speed of its slowest flow, so "
                "this disparity bounds collective efficiency regardless of aggregate "
                "throughput."
            ),
        ),
        Chart(
            "fct_consistency_table",
            ExpandableTableSpec(
                title="FCT Min / Avg / Max per Message Size",
                source=FCT,
                row_key_column=FCT.data_size_mb,
                detail_filter_column=SWEEP_FLOWS.data_size_mb,
                columns=[
                    column(FCT.data_size_label, "Message Size"),
                    column(FCT.fct_min_ms, "Min FCT (ms)", ".4f"),
                    column(FCT.fct_avg_ms, "Avg FCT (ms)", ".4f"),
                    column(FCT.fct_max_ms, "Max FCT (ms)", ".4f"),
                    column(FCT.fct_max_min_ratio, "Max/Min", ".4f"),
                ],
                detail=CdfSpec(
                    title="FCT Distribution",
                    source=SWEEP_FLOWS,
                    columns=[SWEEP_FLOWS.completion_time_ms],
                    x_axis="FCT (ms)",
                    percentiles=[50.0, 99.0, 99.9],
                    stat_markers=True,
                ),
            ),
            placeholder="No flow completion times available.",
            what=(
                "Min, average, and max FCT per message size; expand a row to see "
                "that size's full FCT distribution."
            ),
            why=(
                "Values near 1.0 indicate no stragglers; the per-size distribution "
                "shows the shape behind the summary statistics."
            ),
        ),
    ],
)

BANDWIDTH_DIAGNOSTICS = Section(
    "bandwidth_diagnostics",
    "Bus Bandwidth Diagnostics",
    collapsible=True,
    charts=[
        Chart(
            "eff_bw_per_size",
            BarSpec(
                title="Bus Bandwidth per Iteration",
                source=ITER,
                x=ITER.iteration,
                y=ITER.bus_bw_gbit,
                color_by=ITER.data_size_label,
                barmode="group",
                rangeslider=True,
                default_single_series=True,
                x_axis="Iteration",
                y_axis="Bus Bandwidth (Gbit/s)",
            ),
            what=(
                "Per-iteration bus bandwidth, one bar per iteration, over the whole run. "
                "Opens on one message size — single-click a legend entry to switch sizes, "
                "Ctrl/Cmd-click to add another. Use the range slider to zoom into the "
                "warm-up or steady-state region."
            ),
            why="Direct comparison of throughput across all tested sizes in a single view.",
        ),
    ],
)


# One list: the heatmaps' shared colour range is what makes Min/Avg/Max comparable.
LATENCY_COLUMNS = ["min_latency_ns", "avg_latency_ns", "max_latency_ns"]


def latency_heatmap(
    stat: str, agg: Literal["sum", "mean", "max", "min"], what: str, why: str
) -> Chart:
    label = stat.capitalize()  # "min" -> "Min"
    return Chart(
        f"packet_latency_heatmap_{stat}",
        HeatmapSpec(
            title=f"Packet Latency Heatmap — {label}",
            role=PER_QP,
            row="source_rank",
            col="destination_rank",
            value=f"{stat}_latency_ns",
            agg=agg,
            colorscale="Viridis",
            value_range_columns=LATENCY_COLUMNS,
            value_format="duration_ns",
            value_label=f"{label} latency",
        ),
        what=what,
        why=why,
    )


# Every latency chart reads the latency columns of ``otg.qp_metrics``, so the
# ``otg.ccl.qpairs`` source's latency-plausibility requirement (scoped to those
# columns) suppresses each of them when the latency is timestamp-wrap noise,
# and leaves the retransmission and CNP/NACK charts on the same table alone.
LATENCY_DIAGNOSTICS = Section(
    "latency_diagnostics",
    "Packet Latency & Flow Diagnostics",
    collapsible=True,
    charts=[
        Chart(
            "packet_latency_cdf",
            CdfSpec(
                title="Packet Latency CDF (Per QP)",
                role=PER_QP,
                columns=LATENCY_COLUMNS,
                x_axis="Latency",
                x_scale="log",
                x_format="duration_ns",
            ),
            what="ECDF of per-QP minimum, average, and maximum latency across all QPs.",
            why=(
                "Multi-modal distributions reveal distinct path classes (intra-leaf vs "
                "cross-spine) and the latency cost of topology locality."
            ),
        ),
        latency_heatmap(
            "min",
            "min",
            what="Minimum packet latency keyed by (source rank, destination rank).",
            why="Best-case path latency; shared color scale makes Min/Avg/Max directly comparable.",
        ),
        latency_heatmap(
            "avg",
            "mean",
            what="Average packet latency keyed by (source rank, destination rank).",
            why="Localizes high-latency endpoint pairs to specific links or paths.",
        ),
        latency_heatmap(
            "max",
            "max",
            what="Worst-case packet latency keyed by (source rank, destination rank).",
            why="Tail latency per pair; shared color scale makes Min/Avg/Max directly comparable.",
        ),
        Chart(
            "retransmission_heatmap",
            HeatmapSpec(
                title="Retransmitted Frames per Rank Pair",
                role=PER_QP,
                row="source_rank",
                col="destination_rank",
                value="frames_retx",
                agg="sum",
                colorscale="Viridis",
                value_label="Frames retransmitted",
            ),
            what=(
                "Frames retransmitted, summed over every QP and message size, keyed by "
                "(source rank, destination rank)."
            ),
            why=(
                "Retransmissions mean frames were lost or reordered; a hot pair localizes "
                "the loss to the links on that pair's path."
            ),
        ),
        Chart(
            "cnp_nack_scatter",
            ScatterSpec(
                title="Congestion Notifications vs NACKs per QP",
                role=PER_QP,
                x="cnp_rx",
                y="nack_rx",
            ),
            what=(
                "One point per QP and message size: congestion notification packets (CNPs) "
                "the QP received against the NACKs it received."
            ),
            why=(
                "CNPs are congestion control working; NACKs are frames lost anyway. QPs "
                "high on both saw congestion that rate reduction did not contain."
            ),
        ),
    ],
)

PORT_COUNTERS = Section(
    "port_counters",
    "Traffic Generator Port Counters",
    collapsible=True,
    charts=[
        Chart(
            "port_frames",
            GroupedBarSpec(
                title="Frames Transmitted and Received per Port",
                source=PORT_TOTALS,
                x="name",
                ys=["frames_tx", "frames_rx"],
            ),
            what="Frames each traffic generator port transmitted and received over the run.",
            why=(
                "Transmitted and received counts that differ across ports show traffic "
                "that did not spread evenly, or frames the fabric did not deliver."
            ),
        ),
        Chart(
            "port_pause_and_crc",
            GroupedBarSpec(
                title="Pause Frames and CRC Errors per Port",
                source=PORT_TOTALS,
                x="name",
                ys=["pause_frames_rx", "crc_errors"],
            ),
            what=(
                "Pause frames each port received from the fabric, and frames it received "
                "with a CRC error, over the run."
            ),
            why=(
                "Pause frames are the fabric pushing back on that port; CRC errors point "
                "at a bad cable, transceiver or port rather than at congestion."
            ),
        ),
        Chart(
            "port_counters_table",
            TableSpec(
                title="Port Counters",
                source=PORT_TOTALS,
                columns=[
                    column("name", "Port"),
                    column("location", "Location"),
                    column("frames_tx", "Frames Tx", ".0f"),
                    column("frames_rx", "Frames Rx", ".0f"),
                    column("pause_frames_rx", "Pause Rx", ".0f"),
                    column("ecn_ce_rx", "ECN CE Rx", ".0f"),
                    column("crc_errors", "CRC Errors", ".0f"),
                    column("frames_retx", "Frames ReTx", ".0f"),
                ],
            ),
            what="Each traffic generator port's frame and congestion counters, summed over the run.",
            why="The exact values behind the per-port charts.",
        ),
    ],
)

FABRIC_HEALTH = Section(
    "fabric_health",
    "Fabric Health Diagnostics",
    collapsible=True,
    # Shown if any run has tiers to compare; each chart then degrades per run.
    requires=[
        any_run(
            requires_tiers(
                2,
                "N/A for single-tier fabrics — these diagnostics compare behavior across "
                "fabric tiers, and a single-tier fabric has only one.",
            )
        )
    ],
    charts=[
        Chart(
            "uplink_utilization",
            LineSpec(
                title="Aggregate Fabric Uplink Utilization",
                source=RATES,
                where={RATES.role: "uplink"},
                x=RATES.timestamp_dt,
                y=RATES.rate_gbps,
                fill_zero=True,
                rangeslider=True,
                x_axis="Time",
                y_axis="Aggregate Uplink Rate (Gbps)",
            ),
            placeholder="No uplink telemetry data available.",
            requires=[
                requires_tiers(
                    2,
                    "N/A for single-tier fabrics — there are no leaf-to-spine uplinks to aggregate.",
                )
            ],
            what=(
                "Bytes Transmitted across all Ingress Switch Uplink ports to higher tiers "
                "in the fabric."
            ),
            why=(
                "Shows the load actually spreading across the fabric's uplinks, "
                "corroborating endpoint-reported bandwidth with switch-side counters."
            ),
        ),
        Chart(
            "pfc_statistics",
            BarSpec(
                title="PFC Pause Frames by Tier",
                source=PFC,
                x=PFC.tier,
                y=PFC.pause_frames,
                color_by=PFC.priority,
                barmode="stack",
                x_axis="Tier",
                y_axis="Pause Frames",
            ),
            requires=[
                requires_tiers(
                    2,
                    "N/A for single-tier fabrics — PFC pause frames are compared across "
                    "tiers, and a single-tier fabric has only one.",
                )
            ],
            what="Total PFC Pause Frames triggered at the ingress tier vs. the higher tier(s).",
            why=(
                "Pause frames are the fabric's backpressure signal: zero pause activity at "
                "full load demonstrates congestion-free operation, while pauses concentrated "
                "at one tier localize the bottleneck."
            ),
        ),
    ],
)

BUFFER_OCCUPANCY = Section(
    "buffer_occupancy",
    "Buffer Occupancy Analysis",
    collapsible=True,
    requires=[dataclasses.replace(has_queue_buffer_telemetry, scope="per_run")],
    charts=[
        Chart(
            "buffer_watermarks",
            LineSpec(
                title="Buffer Occupancy (Shared Watermark)",
                source=WATERMARKS,
                x=WATERMARKS.timestamp_dt,
                y=WATERMARKS.watermark_bytes,
                color_by=WATERMARKS.queue,
                rangeslider=True,
                x_axis="Time",
                y_axis="Shared Watermark (bytes)",
            ),
            requires=[buffer_counter_status(SHARED_WATERMARK_COUNTER)],
            what="Per-queue peak shared-buffer occupancy over time at each fabric tier.",
            why=(
                "Queue watermarks quantify the headroom that remained — how close the "
                "fabric came to packet loss or PFC backpressure at peak load."
            ),
        ),
        Chart(
            "buffer_total_watermarks",
            LineSpec(
                title="Buffer Occupancy (Queue Watermark)",
                source=QUEUE_TOTAL_WATERMARKS,
                x=QUEUE_TOTAL_WATERMARKS.timestamp_dt,
                y=QUEUE_TOTAL_WATERMARKS.watermark_bytes,
                color_by=QUEUE_TOTAL_WATERMARKS.queue,
                rangeslider=True,
                x_axis="Time",
                y_axis="Queue Watermark (bytes)",
            ),
            requires=[buffer_counter_status(WATERMARK_COUNTER)],
            what=(
                "Per-queue peak occupancy over time at each fabric tier, counting the "
                "queue's reserved buffer as well as its shared buffer."
            ),
            why=(
                "On a switch that has no shared-buffer watermark, this is the peak that "
                "shows how close a queue came to dropping or pausing."
            ),
        ),
        Chart(
            "buffer_current_occupancy",
            LineSpec(
                title="Buffer Occupancy (Current)",
                source=QUEUE_OCCUPANCY,
                x=QUEUE_OCCUPANCY.timestamp_dt,
                y=QUEUE_OCCUPANCY.occupancy_bytes,
                color_by=QUEUE_OCCUPANCY.queue,
                rangeslider=True,
                x_axis="Time",
                y_axis="Current Occupancy (bytes)",
            ),
            requires=[buffer_counter_status(CURRENT_OCCUPANCY_COUNTER)],
            what=(
                "Per-queue buffer occupancy at each poll, at each fabric tier. Each point "
                "is a snapshot, so a burst between polls does not show."
            ),
            why=(
                "Shows whether queues stayed occupied across the run rather than only "
                "at their worst moment, which is all a watermark records."
            ),
        ),
    ],
)


# --- The report ---------------------------------------------------------------

REPORT = Report(
    "otg.ccl_sweep",
    "OTG Collective Message-Size Sweep",
    requires=[
        produced_by_ccl,
        has_metrics,
        is_sweep,
        declares_sweep_dimension,
        lossless_has_diagnostics,
    ],
    criteria=ACCEPTANCE,
    sections=[
        PERFORMANCE_TRENDS,
        BANDWIDTH_DIAGNOSTICS,
        LATENCY_DIAGNOSTICS,
        PORT_COUNTERS,
        FABRIC_HEALTH,
        BUFFER_OCCUPANCY,
    ],
)
