"""The ``otg.ccl`` workload: a thin adapter over ``CclSession``.

Registers through the ``fabricgym.workloads`` entry point. The runner turns
the workload's plugin extras into a ``CclParams``, builds the OTG config from
the deployed topology, drives one run (configure/start/wait), collects the
metrics tables, writes them to CSV and returns a ``WorkloadResult``.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog
from fabricgym.workloads import (
    TRAFFIC_GENERATOR,
    ArtifactSpec,
    Drive,
    ParamOverride,
    ProgressEvent,
    SiteSettings,
    WorkloadCapability,
    WorkloadCategory,
    WorkloadDefinition,
    WorkloadParam,
    WorkloadResult,
    endpoints,
)

from fabricgym_otg.ccl import _helpers as helpers
from fabricgym_otg.ccl._config import (
    ConfigInputs,
    build_config,
    derive_config,
    port_name,
)
from fabricgym_otg.ccl._merge import merge_config
from fabricgym_otg.ccl._metrics import collect
from fabricgym_otg.ccl._namespace import NAMESPACE
from fabricgym_otg.ccl._params import CclParams
from fabricgym_otg.ccl._session import CclRunFailed, CclRunStopped, CclSession, CclTimeout
from fabricgym_otg.ccl._site import OtgSiteSettings, site_settings
from fabricgym_otg.ccl._sizes import parse_sizes
from fabricgym_otg.ccl._snappi import require_model
from fabricgym_otg.ccl._validation import DEFAULT_PORT_LOCATION
from fabricgym_otg.ccl._workload_metrics import to_workload_metrics

if TYPE_CHECKING:
    import pandas as pd
    from fabricgym.fabric import DeployedTopology
    from fabricgym.workloads import Workload, WorkloadMetrics

_log = structlog.get_logger(__name__)


# Plugin extras that name a connection or run setting, not config content.
_SETTING_KEYS = frozenset({"port_location", "timeout_s", "tag"})


def _module_paths(value: object) -> list[Path]:
    """The --params-module chain, in the order the user gave it.

    A list (the programmatic path) or one comma-separated string (the CLI
    path: the option builder has no repeatable-flag form).
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [Path(str(v)) for v in value]
    return [Path(part.strip()) for part in str(value).split(",") if part.strip()]


def load_and_merge(paths: Sequence[Path], *, n_ranks: int) -> dict[str, Any]:
    """Import each params module and merge its ``config`` fragment, left to right.

    A module exposes ``params(n_ranks) -> {"config": {...}}``; splitting a
    config across modules lets a fabric contract and a workload shape stay
    separate files.
    """
    merged: dict[str, Any] = {}
    for path in paths:
        if not path.is_file():
            raise ValueError(
                f"{NAMESPACE}: params module {path} is not a file. Pass the path to a "
                "Python module exposing params(n_ranks) -> {'config': {...}} "
                "(via --params-module on the CLI)."
            )
        spec = importlib.util.spec_from_file_location(path.stem, path)
        if spec is None or spec.loader is None:
            raise ValueError(f"params module {path} could not be loaded")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not hasattr(module, "params"):
            raise ValueError(f"params module {path} defines no params(n_ranks) function")
        fragment = module.params(n_ranks)
        if not isinstance(fragment, Mapping):
            raise ValueError(
                f"params module {path}: params() returned "
                f"{type(fragment).__name__}, expected a mapping"
            )
        unknown = set(fragment) - {"config"}
        if unknown:
            raise ValueError(
                f"params module {path}: unknown top-level keys {sorted(unknown)}; expected 'config'"
            )
        merged = merge_config(merged, fragment.get("config", {}))
    return merged


def _flag_fragments(data: dict[str, Any], port_names: Sequence[str]) -> list[dict[str, Any]]:
    """The config fragments the everyday config flags stand for; consumes them."""
    fragments: list[dict[str, Any]] = []
    if (value := data.pop("collective", None)) is not None:
        fragments.append(helpers.algorithm(value))
    if (value := data.pop("sizes", None)) is not None:
        fragments.append(helpers.data_sizes(parse_sizes(str(value))))
    if (value := data.pop("iteration", None)) is not None:
        fragments.append(helpers.iterations(int(value)))
    rocev2 = {
        "rdma_message_size": data.pop("rdma_message_size", None),
        "qps_per_rankpair": data.pop("qps_per_rankpair", None),
    }
    if any(v is not None for v in rocev2.values()):
        fragments.append(helpers.rocev2(**rocev2))
    layer1 = helpers.layer1(
        port_names,
        speed=data.pop("speed", None),
        fec_mode=data.pop("fec_mode", None),
        signaling=data.pop("signaling", None),
    )
    if layer1:
        fragments.append(layer1)
    traffic = helpers.data_traffic(
        port_names,
        dscp=None if (dscp := data.pop("dscp", None)) is None else int(dscp),
        ecn=data.pop("ecn", None),
    )
    if traffic:
        fragments.append(traffic)
    return fragments


def _inputs_override(
    eps: Sequence[Any], topology: DeployedTopology, inputs: ConfigInputs
) -> dict[str, Any]:
    """A fragment re-asserting the MTU flag over whatever a module wrote.

    The MTU lands in the derived base, which a params module merges over; a
    passed flag must still win, so the same value is merged last, shaped to
    the derived config's own device/ethernet layout. The other config flags
    are fragments, merged after the modules already.
    """
    override: dict[str, Any] = {}
    if inputs.mtu is not None:
        base = derive_config(eps, topology, inputs)
        override["devices"] = [
            {"ethernets": [{"mtu": inputs.mtu} for _ in device["ethernets"]]}
            for device in base["devices"]
        ]
    return override


def _coerce(
    plugin: Mapping[str, Any],
    eps: Sequence[Any],
    topology: DeployedTopology,
) -> tuple[CclParams, ConfigInputs]:
    """Run flags -> params and derivation inputs.

    Precedence is derived base, then params modules left to right, then flags.
    The site block carries only the server connection, never a run setting. A
    flag's MTU lands in the derived base and is re-asserted over the modules.
    """
    data = {key: value for key, value in plugin.items() if value is not None}
    module_config = load_and_merge(_module_paths(data.pop("params_module", None)), n_ranks=len(eps))
    inputs = ConfigInputs(
        port_location=data.get("port_location", DEFAULT_PORT_LOCATION),
        mtu=int(data["ethernet_mtu"]) if "ethernet_mtu" in data else None,
    )
    data.pop("ethernet_mtu", None)
    port_names = [port_name(rank) for rank in range(len(eps))]
    fragments = _flag_fragments(data, port_names)

    unknown = set(data) - _SETTING_KEYS
    if unknown:
        raise ValueError(
            f"{NAMESPACE}: unknown workload params {sorted(unknown)}; see "
            "`fabricgym run ccl --help` for the flags."
        )
    if inputs.mtu is not None:
        fragments.append(_inputs_override(eps, topology, inputs))
    return CclParams(config=merge_config(module_config, _fold(fragments))), inputs


def _fold(fragments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    folded: dict[str, Any] = {}
    for fragment in fragments:
        folded = merge_config(folded, fragment)
    return folded


def _sent_algorithm(sent: Mapping[str, Any]) -> str:
    """The collective algorithm the run uses.

    An unset algorithm is absent from the wire and the server applies the
    schema default; read it off a copy of the sent config so recording it
    never changes what is sent.
    """
    import snappi

    copy = snappi.Config()
    copy.deserialize(json.dumps(sent))
    algo = copy.collective_communications.workload.single_collective.collective_algorithm
    return str(algo.algorithm_type)


def _sent_sizes_and_iterations(sent: Mapping[str, Any]) -> tuple[str, str]:
    """The iteration count and ascending data sizes the run uses.

    Unset values are absent from the wire and the server applies the schema
    defaults; read them off a copy of the sent config, like the algorithm.
    """
    import snappi

    copy = snappi.Config()
    copy.deserialize(json.dumps(sent))
    single = copy.collective_communications.workload.single_collective
    sizes = sorted(int(size) for size in single.datasizes.list.size_bytes)
    return str(single.iterations), ",".join(str(size) for size in sizes)


def _rank_of(port_name: str) -> tuple[int, str]:
    """Sort key putting ``rank{N}-port`` names in rank order."""
    match = re.fullmatch(r"rank(\d+)-port", port_name)
    return (int(match.group(1)) if match else sys.maxsize, port_name)


def _sent_data_traffic(sent: Mapping[str, Any]) -> tuple[str, str]:
    """Distinct data-traffic DSCP and ECN values of the rank ports, in rank order.

    Only ports that send ``data_traffic`` count. Unset DSCP/ECN are absent from
    the wire and the server applies the schema defaults; read them off a copy
    of the sent config so recording them never changes what is sent.
    """
    import snappi

    copy = snappi.Config()
    copy.deserialize(json.dumps(sent))
    wire = sent.get("options", {}).get("per_port_options", [])
    dscps: list[tuple[tuple[int, str], str]] = []
    ecns: list[tuple[tuple[int, str], str]] = []
    for index, port in enumerate(copy.options.per_port_options):
        holder = next(
            (
                position
                for position, protocol in enumerate(wire[index].get("protocols", []))
                if "data_traffic" in (protocol.get("rocev2") or {})
            ),
            None,
        )
        if holder is None:
            continue
        traffic = port.protocols[holder].data_traffic
        key = _rank_of(str(port.port_name))
        dscps.append((key, str(traffic.ip_dscp.value)))
        ecns.append((key, str(traffic.ecn_value)))

    def distinct(pairs: list[tuple[tuple[int, str], str]]) -> str:
        return ",".join(dict.fromkeys(value for _, value in sorted(pairs, key=lambda p: p[0])))

    return distinct(dscps), distinct(ecns)


def _provenance(
    sent: Mapping[str, Any], warnings: Sequence[str], *, location: str, transport: str
) -> dict[str, str]:
    """What actually reached the wire, read off the built config, plus server warnings."""
    mtus = [
        eth["mtu"]
        for device in sent.get("devices", [])
        for eth in device.get("ethernets", [])
        if "mtu" in eth
    ]
    ib_mtus = [
        str(interface["ib_mtu"])
        for device in sent.get("devices", [])
        for interface in (device.get("rocev2") or {}).get("ipv4_interfaces", [])
        if "ib_mtu" in interface
    ]
    layer1 = (sent.get("layer1") or [{}])[0]
    iterations, sizes = _sent_sizes_and_iterations(sent)
    data_dscp, data_ecn = _sent_data_traffic(sent)
    return {
        "snappi_version": version("snappi"),
        "otg_location": location,
        "otg_transport": transport,
        "collective_algorithm": _sent_algorithm(sent),
        "ethernet_mtu": str(mtus[0]) if mtus else "",
        # Distinct values in rank order: one when every rank agrees.
        "ib_mtu": ",".join(dict.fromkeys(ib_mtus)),
        "iterations": iterations,
        "sizes_bytes": sizes,
        # Layer1 as serialized, so schema defaults (fec_mode, signaling) are in.
        "layer1_speed": str(layer1.get("speed", "")),
        "layer1_fec_mode": str(layer1.get("fec_mode", "")),
        "layer1_signaling": str(layer1.get("signaling", "")),
        "data_dscp": data_dscp,
        "data_ecn": data_ecn,
        "server_warnings": "; ".join(warnings),
    }


def _server_warnings(source: str, warnings: Sequence[str]) -> list[str]:
    """Log each server warning; return them labelled with their source."""
    for warning in warnings:
        _log.warning("otg_ccl_server_warning", source=source, warning=warning)
    return [f"{source}: {warning}" for warning in warnings]


def workload_result(
    tables: Mapping[str, pd.DataFrame],
    metrics: WorkloadMetrics,
    artifacts_dir: Path,
    *,
    label: str,
    provenance: Mapping[str, str],
) -> WorkloadResult:
    """One collected run as the results a run stores: CSVs plus manifest block.

    Writes each table to ``artifacts_dir`` as ``<label>_<table>.csv`` and
    returns the metrics, with ``provenance`` merged into their artifacts,
    beside the ``otg.ccl`` plugin block that names those files. The block's
    paths are relative to the run directory, so ``artifacts_dir`` is expected
    to be the run's ``artifacts/`` directory. Public so a caller driving
    ``CclSession`` itself stores the same run the CLI would.
    """
    files = _write_tables(tables, artifacts_dir, label=label)
    return _result(metrics, files, label=label, provenance=provenance)


def _write_tables(
    tables: Mapping[str, pd.DataFrame], artifacts_dir: Path, *, label: str
) -> dict[str, str]:
    """Write each table as ``<label>_<table>.csv``; return run-relative paths by table."""
    files: dict[str, str] = {}
    for table, df in tables.items():
        path = artifacts_dir / f"{label}_{table}.csv"
        df.to_csv(path, index=False)
        _log.info("otg_ccl_saved_artifact", table=table, path=str(path))
        files[table] = f"artifacts/{label}_{table}.csv"
    return files


def _result(
    metrics: WorkloadMetrics,
    files: Mapping[str, str],
    *,
    label: str,
    provenance: Mapping[str, str],
) -> WorkloadResult:
    block = {
        "plugins": {
            NAMESPACE: {
                "schema_version": "1.0.0",
                "trials": [{"tag": label, "files": dict(files)}],
            }
        }
    }
    merged = {**metrics.artifacts, **provenance}
    return WorkloadResult(
        metrics=metrics.model_copy(update={"artifacts": merged}), manifest_artifacts=block
    )


class CclRunner:
    """Run one OTG collective through ``CclSession``."""

    def __init__(
        self,
        *,
        artifacts_dir: Path | None = None,
        plugin_dir: Path | None = None,
        progress_emit: Callable[[ProgressEvent], None] | None = None,
        api_factory: Callable[[str, str], Any] | None = None,
        poll_interval_s: float = 2.0,
    ) -> None:
        self._artifacts_dir = artifacts_dir
        self._plugin_dir = plugin_dir
        self._progress_emit = progress_emit
        self._api_factory = api_factory
        self._poll_interval_s = poll_interval_s

    @staticmethod
    def _stop_quietly(session: CclSession) -> None:
        """Best-effort stop: a failing stop is logged and never masks the original error."""
        try:
            session.stop()
        except Exception as exc:
            _log.warning("otg_ccl_stop_failed", error=str(exc))

    def run(self, workload: Workload, topology: DeployedTopology) -> WorkloadResult:
        require_model()
        if self._artifacts_dir is None:
            raise RuntimeError(
                "otg.ccl requires RuntimeContext.artifacts_dir; the metrics tables are "
                "the primary output (drive CclSession directly for in-memory results)"
            )
        eps = endpoints(topology)
        if not eps:
            raise RuntimeError("No host endpoints found in topology")
        flags = workload.extra.get(NAMESPACE, {})
        site = site_settings(topology)
        location, transport = site.location, site.transport
        plugin = {**flags}
        if not plugin.get("port_location"):
            plugin["port_location"] = DEFAULT_PORT_LOCATION
        params, inputs = _coerce(plugin, eps, topology)
        config = build_config(eps, topology, inputs, params)
        sent = json.loads(config.serialize())
        if self._plugin_dir is not None:
            (self._plugin_dir / "otg_config.json").write_text(json.dumps(sent, indent=2))

        api = self._api_factory(location, transport) if self._api_factory else None
        timeout = plugin.get("timeout_s")
        session = CclSession(
            location,
            transport=transport,
            api=api,
            poll_interval_s=self._poll_interval_s,
            timeout_s=float(timeout) if timeout is not None else None,
            progress=self._progress_emit,
        )
        warnings: list[str] = []
        try:
            warnings += _server_warnings("set_config", session.configure(config))
            try:
                session.start()
                outcome = session.wait()
            except (CclRunFailed, CclRunStopped):
                raise  # the server already reports the run as terminal
            except BaseException as exc:
                # Interrupt, timeout or a transport error: the run may still be
                # active on the chassis, so stop it before surfacing the cause.
                _log.warning("otg_ccl_run_aborted", reason=type(exc).__name__)
                self._stop_quietly(session)
                if isinstance(exc, Exception) and not isinstance(exc, CclTimeout):
                    # A failed stop is only logged, so this is always the original error.
                    raise CclRunFailed([f"{type(exc).__name__}: {exc}"]) from exc
                raise
            warnings += _server_warnings("run", outcome.warnings)
            tables = collect(session.api)
        finally:
            session.close()

        by_name: dict[str, pd.DataFrame] = {str(k): v for k, v in tables.items()}
        label = plugin.get("tag") or "single"
        # The CSVs first: a mapping failure still fails the trial, but the
        # collected tables stay on disk for diagnosis.
        files = _write_tables(by_name, self._artifacts_dir, label=label)
        metrics = to_workload_metrics(
            tables["summary"],
            tables["iteration"],
            tables["flows"],
            measured_bandwidth_gbps=topology.measured_bandwidth_gbps,
        )
        return _result(
            metrics,
            files,
            label=label,
            provenance=_provenance(sent, warnings, location=location, transport=transport),
        )


# The definition never imports snappi, so the workload can be discovered and
# described (the docs build, a results viewer listing installed plugins) with
# any snappi or none, even one that fails to import. run() refuses first thing
# without a snappi carrying the OTG collective model.


workload_definition = WorkloadDefinition(
    vendor="otg",
    name="ccl",
    description="OTG collective-communications benchmark (single collective) via snappi",
    # Sizes come from --sizes (or a params module); the shared --message-sizes
    # would be accepted and silently ignored. Hiding it also tells core this
    # workload owns its sizes.
    shared_overrides={"message_sizes": ParamOverride(hidden=True)},
    provides=[
        WorkloadCapability(
            category=WorkloadCategory.COLLECTIVE,
            subtypes=None,
        )
    ],
    params=[
        # Every optional flag defaults to None, not the value that applies: an
        # unpassed flag must be distinguishable from one passed at its default,
        # or it would override a --params-module value. The default that applies
        # (the OTG schema's, or the server's) is stated in the help text.
        WorkloadParam(
            name="port_location",
            type=str,
            default=None,
            help=(
                "Template for each rank's OTG port location over the endpoint fields "
                "{name}, {kind}, {control_address}, {port_id}, {fabric_ip}, {peer_ip}, "
                "e.g. '{control_address};{port_id}'. "
                "Default: '{control_address};{port_id}'."
            ),
        ),
        WorkloadParam(
            name="collective",
            type=str,
            default=None,
            help=(
                "Collective algorithm to run: an OTG algorithm_type value, e.g. "
                "'all_reduce_bidirectional_ring'. The installed snappi checks it at run "
                "time; [Valid values](guides/usage.md#values) lists them. Default: the OTG server's default."
            ),
        ),
        WorkloadParam(
            name="sizes",
            type=str,
            default=None,
            help=(
                "Data size: one size (e.g. '512MB'), a comma-separated list "
                "('512MB,1GB'), or a geometric sweep 'START..END[:STEP]' "
                "(e.g. '128MB..2GB:2', step defaults to 2). Default: the OTG server's default."
            ),
        ),
        WorkloadParam(
            name="iteration",
            type=int,
            default=None,
            help=(
                "Iterations per data size (>=1). Default 1: the OTG schema default, "
                "which snappi sends whenever any workload setting is given (collective, "
                "sizes, RoCEv2 settings or a params module's workload)."
            ),
        ),
        WorkloadParam(
            name="ethernet_mtu",
            type=int,
            default=None,
            help=(
                "Ethernet MTU (bytes) on every rank's interface. Unset: 1500, the OTG "
                "schema default, which is always sent."
            ),
        ),
        WorkloadParam(
            name="speed",
            type=str,
            default=None,
            help=(
                "Layer-1 port speed applied to every rank's port: an OTG Layer1 speed "
                "value, e.g. 'speed_400_gbps', checked by snappi at run time ([Valid values](guides/usage.md#values)). "
                "Unset: the port's speed is left to the server."
            ),
        ),
        WorkloadParam(
            name="fec_mode",
            type=str,
            default=None,
            help=(
                "Layer-1 FEC mode applied to every rank's port: an OTG Layer1 fec_mode "
                "value, e.g. 'rs_fec', checked by snappi at run time ([Valid values](guides/usage.md#values)). "
                "Unset: the port's FEC mode is left to the server."
            ),
        ),
        WorkloadParam(
            name="signaling",
            type=str,
            default=None,
            help=(
                "Layer-1 signaling applied to every rank's port: an OTG Layer1 signaling "
                "value, e.g. 'pam4_53_gbps', checked by snappi at run time ([Valid values](guides/usage.md#values)). "
                "Default: the server's default."
            ),
        ),
        WorkloadParam(
            name="dscp",
            type=int,
            default=None,
            help=(
                "IP DSCP of the RoCEv2 data traffic on every rank's port. Default: the "
                "server's default. The installed snappi checks the value at run time."
            ),
        ),
        WorkloadParam(
            name="ecn",
            type=str,
            default=None,
            help=(
                "ECN codepoint of the RoCEv2 data traffic on every rank's port: an OTG "
                "ecn_value, e.g. 'ect_0', checked by snappi at run time ([Valid values](guides/usage.md#values)). "
                "Default: the server's default."
            ),
        ),
        WorkloadParam(
            name="rdma_message_size",
            type=int,
            default=None,
            help="RoCEv2 RDMA message size in bytes. Default: the OTG server's default.",
        ),
        WorkloadParam(
            name="qps_per_rankpair",
            type=int,
            default=None,
            help="RoCEv2 queue pairs per rank pair. Default: the OTG server's default.",
        ),
        WorkloadParam(
            name="timeout_s",
            type=float,
            default=None,
            help="Give up when the run has not finished after this many seconds. Default: no timeout.",
        ),
        WorkloadParam(
            name="params_module",
            type=str,
            default=None,
            help=(
                "Python params module(s) exposing params(n_ranks) -> {'config': {...}}, "
                "applied under any individual flags above (a flag always wins). Give "
                "several comma-separated to compose them; later modules win over earlier "
                "ones. This is how the full OTG config surface reaches the run."
            ),
        ),
        WorkloadParam(
            name="tag", type=str, default=None, help="Artifact label for the run. Default 'single'."
        ),
    ],
    runner_factory=lambda ctx: CclRunner(
        artifacts_dir=ctx.artifacts_dir,
        plugin_dir=ctx.plugin_dir,
        progress_emit=ctx.progress,
    ),
    drives=(Drive(TRAFFIC_GENERATOR),),
    smoke={"sizes": "512MB", "iteration": 2, "timeout_s": 900},
    site_settings=SiteSettings("otg", OtgSiteSettings),
    requires_topology=True,
    min_endpoints=2,  # a collective needs at least two ranks
    is_lossless=True,
    # Core's L3 gate demands an address on every interface of every node; a
    # chassis-driven generator that owns its addressing opts out (core's
    # validate_l3_addressing docstring). The plugin checks the per-port
    # addresses it actually uses in _validation.validate before sending.
    requires_l3_addressing=False,
    artifacts=[
        ArtifactSpec(slug="snappi_version", name="snappi Version", show_in_results_show=True),
        ArtifactSpec(
            slug="collective_algorithm", name="Collective Algorithm", show_in_results_show=True
        ),
        ArtifactSpec(slug="otg_location", name="OTG Server", show_in_results_show=True),
        ArtifactSpec(slug="otg_transport", name="OTG Transport", show_in_results_show=False),
        # Resolved MTU; reporting derives the protocol overhead factor from it.
        ArtifactSpec(slug="ethernet_mtu", name="Ethernet MTU", show_in_results_show=False),
        ArtifactSpec(slug="ib_mtu", name="RoCEv2 IB MTU", show_in_results_show=True),
        ArtifactSpec(slug="iterations", name="Iterations", show_in_results_show=False),
        ArtifactSpec(slug="sizes_bytes", name="Data Sizes (bytes)", show_in_results_show=False),
        ArtifactSpec(slug="layer1_speed", name="Layer1 Speed", show_in_results_show=True),
        ArtifactSpec(slug="layer1_fec_mode", name="Layer1 FEC Mode", show_in_results_show=True),
        ArtifactSpec(slug="layer1_signaling", name="Layer1 Signaling", show_in_results_show=True),
        ArtifactSpec(slug="data_dscp", name="Data Traffic DSCP", show_in_results_show=True),
        ArtifactSpec(slug="data_ecn", name="Data Traffic ECN", show_in_results_show=True),
        # Warnings the server attached to the config and the finished run,
        # "<source>: <text>" joined with "; "; empty when there were none.
        ArtifactSpec(slug="server_warnings", name="Server Warnings", show_in_results_show=True),
    ],
)
