# The OTG Sweep Report

`otg.ccl_sweep` is one page per run set of `ccl` runs: bandwidth, completion
time, flow fairness, per-QP latency, port counters, fabric health and buffer
occupancy across a message-size sweep, judged against the sweep's acceptance
criteria. Generate it like any other report:

```bash
fabricgym results generate otg.ccl_sweep -t experiment=my-sweep
```

The report applies only to runs of the `ccl` workload (`tags.workload` is
`ccl`); it refuses any other run with the reason.

## Bandwidth units

OTG reports `bus_bw_gbps` and `algo_bw_gbps` in **gigabytes** per second
(GB/s), despite the `_gbps` suffix. The report shows and judges bandwidth in
**gigabits** per second (Gbit/s), so it multiplies both by 8: a size whose
summary says `bus_bw_gbps = 45.0` is charted at 360 Gbit/s. The stored
`otg.*` tables keep OTG's own GB/s values.

## Latency suppression

Per-QP latency is real only when latency instrumentation was enabled on the
traffic generator. Without it, the latency columns hold timestamp-wrap noise
in the seconds, where real per-hop latency is microseconds. When the median
`avg_latency_ns` of a run is above 100 ms, every latency chart is suppressed
and its place states why, naming the median it saw. Charts from the same
table that do not read latency, such as retransmissions and congestion
notifications, still render.

## Acceptance criteria

A shortfall labels the run; it never hides the report.

| Criterion | Passes when |
| --- | --- |
| `min_message_sizes` | the sweep covers at least 3 message sizes |
| `min_repetitions` | every message size was repeated at least 5 times |
| `jct_positive` | every message size has a positive average collective completion time |
| `cv_within_bound` | collective completion time varies by under 10% across iterations (sample coefficient of variation) |
| `bandwidth_measurable` | every message size reports a bus bandwidth above zero |

## Sections

| Section | What it shows | Fed by |
| --- | --- | --- |
| Primary Performance Trends | Summary table per size (completion time, bus and algorithm bandwidth, percentage of ideal, PFC, ECN CE and retransmission totals, protocol overhead); bus bandwidth per size and per iteration; completion time per iteration; percentage of ideal; flow completion time max/min ratio and per-size distribution | `otg.collective_summary`, `otg.collective_iterations`, `otg.flow_metrics` |
| Bus Bandwidth Diagnostics | Bus bandwidth of every iteration, one size at a time | `otg.collective_iterations` |
| Packet Latency & Flow Diagnostics | Per-QP latency CDF; minimum, average and maximum latency heatmaps by source and destination rank on one shared colour range; retransmitted frames per rank pair; congestion notifications against NACKs per QP | `otg.qp_metrics` |
| Traffic Generator Port Counters | Frames transmitted and received, pause frames and CRC errors per port, and a table of the port counters, all summed over every data size | `otg.port_metrics` |
| Fabric Health Diagnostics | Aggregate leaf-to-spine uplink rate and PFC pause frames by tier, from switch telemetry. Not applicable to a single-tier fabric | core's `INTERFACE_RATES` and `PFC_TOTALS` tables |
| Buffer Occupancy Analysis | Per-queue shared-buffer watermark, whole-queue watermark and current occupancy, from switch telemetry | core's `QUEUE_WATERMARKS`, `QUEUE_TOTAL_WATERMARKS` and `QUEUE_OCCUPANCY` tables |

The **protocol overhead** in the summary table is the RoCEv2 header overhead
factor for the Ethernet MTU the run recorded. OTG has no such field; a run
that recorded no MTU leaves the column empty.

Switches expose different queue buffer counters. A counter one switch does
not expose is stated in that chart's place, naming the counters it does
expose; a counter that stayed below the noise floor is stated as
congestion-free. A run with no queue buffer telemetry at all gets one note
for the whole section.

## What the report measures

- It plots OTG's own measures: the percentage-of-ideal chart, and bus
  bandwidth. OTG reports no per-iteration utilization or link capacity, so
  there is no bandwidth utilization over time.
- The summary table carries no endpoint count, total payload or total data
  columns: OTG's summary has none of them.
- Packet Latency & Flow Diagnostics includes two per-QP charts:
  `retransmission_heatmap` (retransmitted frames per rank pair) and
  `cnp_nack_scatter` (congestion notifications against NACKs per QP).
- Traffic Generator Port Counters reports the traffic generator's own port
  counters.
