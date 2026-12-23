"""Build complete ``otg.ccl`` run directories for reporting tests.

The tables come from real snappi metric objects through ``FakeApi`` and
``collect`` and are stored through ``workload_result``, so the CSVs and the
manifest block are exactly what a real run writes. Reports (the sweep report
tests) reuse ``build_run`` through the ``run_two_sizes`` fixtures in conftest.

``switch_telemetry`` writes the switch side a fabric-health and buffer
occupancy section reads, in the long-form ``timeseries.parquet`` shape core's
own report tests use.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
from fabricgym import testing
from fabricgym.reporting import BUFFER_COUNTERS, RunDataLoader
from fabricgym.runs import open_query_service, runs_dir
from fabricgym.workloads import Workload

from fabricgym_otg.ccl import workload_definition
from fabricgym_otg.ccl._namespace import NAMESPACE
from fabricgym_otg.ccl._runner import CclRunner
from tests.ccl.conftest import routed_two_hosts_topology
from tests.ccl.fake_api import FakeApi, MetricRows, StateStep

if TYPE_CHECKING:
    from collections.abc import Iterable

    from fabricgym.reporting import QueueBufferCounter

MIB = 2**20
SIZES = (128 * MIB, 256 * MIB)
RANKS = (0, 1)
ITERATIONS = 2
QPS = 2
REALISTIC_LATENCY_NS = 50_000
IMPLAUSIBLE_LATENCY_NS = 5.4e9  # about half the 32-bit timestamp wrap


_IB_MTU_MODULE = (
    "def params(n_ranks):\n"
    "    return {{'config': {{'devices': [\n"
    "        {{'rocev2': {{'ipv4_interfaces': [{{'ib_mtu': {ib_mtu}}}]}}}} for _ in range(n_ranks)\n"
    "    ]}}}}\n"
)


def _tables(latency_ns: float, bus_bw_gbps: float | None) -> dict[str, list[dict[str, Any]]]:
    pairs = [(s, d) for s in RANKS for d in RANKS if s != d]
    summary, iteration, flows, qpairs = [], [], [], []
    for size in SIZES:
        bw = bus_bw_gbps if bus_bw_gbps is not None else 40.0 + size / MIB / 64
        summary.append(
            {
                "data_size_bytes": size,
                "collective": "all_reduce",
                "iterations": ITERATIONS,
                "avg_collective_time_ms": 10.0 * size / MIB / 128,
                "algo_bw_gbps": bw / 2,
                "bus_bw_gbps": bw,
                "ideal_percentage": 80.0,
                "pfc_rx": 3,
                "ecn_ce_rx": 5,
                "frames_retx": 2,
            }
        )
        for i in range(ITERATIONS):
            iteration.append(
                {
                    "data_size_bytes": size,
                    "collective": "all_reduce",
                    "iteration": i,
                    "collective_start_time_ms": 100.0 * i,
                    "collective_completion_time_ms": 10.0 * size / MIB / 128 + i,
                    "bus_bw_gbps": bw,
                    "algo_bw_gbps": bw / 2,
                }
            )
            for src, dst in pairs:
                flows.append(
                    {
                        "data_size_bytes": size,
                        "collective": "all_reduce",
                        "iteration": i,
                        "source_rank": src,
                        "destination_rank": dst,
                        "completion_time_ms": 9.0 * size / MIB / 128 + i,
                    }
                )
        for src, dst in pairs:
            for qp in range(QPS):
                qpairs.append(
                    {
                        "data_size_bytes": size,
                        "collective": "all_reduce",
                        "source_rank": src,
                        "destination_rank": dst,
                        "source_qp_id": 100 + qp,
                        "destination_qp_id": 200 + qp,
                        "frames_retx": src + qp,
                        "ecn_ce_rx": 4,
                        "cnp_tx": 1,
                        "cnp_rx": 1,
                        "nack_rx": qp,
                        "min_latency_ns": int(latency_ns * 0.9),
                        "avg_latency_ns": int(latency_ns),
                        "max_latency_ns": int(latency_ns * 1.1),
                    }
                )
    ports = [
        {
            "name": f"rank{r}-port",
            "location": f"chassis;{r}",
            "frames_tx": 1000,
            "frames_rx": 1000,
            "pause_frames_rx": 0,
            "ecn_ce_rx": 2,
            "crc_errors": 0,
            "frames_retx": 1,
        }
        for r in RANKS
    ]
    return {
        "summary": summary,
        "iteration": iteration,
        "flows": flows,
        "qpairs": qpairs,
        "ports": ports,
    }


def _telemetry_row(metric: str, timestamp: int, value: float, node: str, queue: str) -> dict:
    return {
        "metric": metric,
        "timestamp": timestamp,
        "value": value,
        "node": node,
        "interface": "Ethernet1",
        "queue": queue,
        "qdisc": queue,
    }


def switch_telemetry(counters: Iterable[QueueBufferCounter] = BUFFER_COUNTERS) -> pd.DataFrame:
    """Switch telemetry: leaf uplink octets, PFC pauses on two tiers, and ``counters``.

    Each queue buffer counter peaks above core's noise floor, so its chart
    has rows to draw; pass fewer counters for a switch that exposes fewer,
    or none for switch telemetry with no queue buffer counter in it.
    """
    rows = [
        _telemetry_row("fabricgym_iface_out_octets", ts, octets, "leaf1", "")
        for ts, octets in ((1000, 0.0), (2000, 1.25e9), (3000, 2.5e9))
    ]
    for scale, counter in enumerate(counters, start=2):
        rows += [
            _telemetry_row(counter.metric, ts, watermark * scale / 2, "leaf1", "3")
            for ts, watermark in ((1000, 8192.0), (2000, 16384.0), (3000, 4096.0))
        ]
    rows += [
        _telemetry_row("fabricgym_pfc_in_priority_pkts", 1000, pauses, node, "3")
        for node, pauses in (("leaf1", 120.0), ("spine1", 45.0))
    ]
    return pd.DataFrame(rows)


def _topology_artifact(tiers: int) -> dict:
    """Two hosts, a leaf tier and, for ``tiers > 1``, a spine tier."""
    nodes: list[dict[str, Any]] = [
        {"name": "host0", "role": "host"},
        {"name": "host1", "role": "host"},
        {"name": "leaf1", "role": "leaf", "tier": 1},
    ]
    if tiers > 1:
        nodes.append({"name": "spine1", "role": "spine", "tier": 2})
    return {"nodes": nodes, "links": []}


def build_run(
    run_dir: Path,
    *,
    latency_ns: float = REALISTIC_LATENCY_NS,
    ethernet_mtu: int | None = 9000,
    ib_mtu: int | None = 4096,
    topology: str = "test-fabric",
    bus_bw_gbps: float | None = None,
    timeseries: pd.DataFrame | None = None,
    tiers: int | None = None,
    workload_kind: str = "ccl",
) -> Path:
    """Write a complete two-size run directory and return it.

    The run is named ``run_dir.name`` and lives in the runs directory of the results
    root ``run_dir.parent`` (``<root>/runs/<name>``); the returned path is that directory.
    ``workload_kind`` is the manifest's ``tags.workload``.

    ``ethernet_mtu=None`` records no MTU, as a run whose config never said;
    ``ib_mtu=None`` records no RoCEv2 IB MTU, as a run from before it was recorded.
    ``bus_bw_gbps`` (GB/s, as OTG reports it) sets every size's bus bandwidth;
    by default each size gets its own. ``timeseries`` is written as the run's
    ``timeseries.parquet``; ``tiers`` records a topology artifact with that
    many switch tiers (None records none).
    """
    # A real runner drives the fake server: the CSVs, metrics and manifest block are
    # what a run stores. The run directory is made by core's writer afterwards, so the
    # runner writes into a staging directory whose CSVs are then placed in the run.
    _, topo = routed_two_hosts_topology()
    flags: dict[str, Any] = {
        "port_location": "{control_address};{port_id}",
    }
    if ethernet_mtu is not None:
        flags["ethernet_mtu"] = ethernet_mtu
    with tempfile.TemporaryDirectory() as staging:
        staged = Path(staging) / "artifacts"
        staged.mkdir()
        if ib_mtu is not None:
            module = Path(staging) / "ib_mtu.py"
            module.write_text(_IB_MTU_MODULE.format(ib_mtu=ib_mtu))
            flags["params_module"] = str(module)
        states: list[StateStep] = [("started", None, []), ("stopped", "success", [])]
        metrics: dict[str, MetricRows] = {**_tables(latency_ns, bus_bw_gbps)}
        api = FakeApi(states=states, metrics=metrics)
        result = CclRunner(
            artifacts_dir=staged, api_factory=lambda *_: api, poll_interval_s=0.001
        ).run(Workload(kind="ccl", message_sizes_mb=[1.0], extra={NAMESPACE: flags}), topo)
        # A run from before the MTUs were recorded, or whose config never said.
        recorded = {
            k: v
            for k, v in result.metrics.artifacts.items()
            if not (k == "ethernet_mtu" and ethernet_mtu is None)
            and not (k == "ib_mtu" and ib_mtu is None)
        }
        result = dataclasses.replace(
            result, metrics=result.metrics.model_copy(update={"artifacts": recorded})
        )
        run = testing.finished_run(
            runs_dir(run_dir.parent),
            run_dir.name,
            tags={"workload": workload_kind},
            # The telemetry rows sit at epoch seconds 1-3; the run's window must hold them.
            start="1970-01-01T00:00:00+00:00",
            end="1970-01-01T00:00:10+00:00",
            timeseries=timeseries,
            result=result,
            workload=workload_definition,
        )
        shutil.copytree(staged, run / "artifacts", dirs_exist_ok=True)

    def record_topology(manifest: dict) -> None:
        manifest["topology"]["name"] = topology
        if tiers is not None:
            manifest["topology"]["topology_artifact"] = "topology.json"

    edit_manifest(run, record_topology)
    if tiers is not None:
        (run / "topology.json").write_text(json.dumps(_topology_artifact(tiers)))
    return run


def edit_manifest(run: Path, edit: Callable[[dict], None]) -> None:
    """Rewrite a run's manifest in place: ``edit`` mutates the parsed dict.

    The file is reached through the run catalog, not by its name. ``run`` must
    sit directly under a results root's runs directory, as ``build_run`` makes it.
    """
    with contextlib.closing(open_query_service(run.parent.parent, sources=(), roles=())) as service:
        (entry,) = service.entries([run.name])
    assert entry.manifest_path is not None
    manifest = json.loads(entry.manifest_path.read_text())
    edit(manifest)
    entry.manifest_path.write_text(json.dumps(manifest))


def read_manifest(run: Path) -> dict:
    """A run's manifest as the loader parses it."""
    return RunDataLoader(run).manifest()
