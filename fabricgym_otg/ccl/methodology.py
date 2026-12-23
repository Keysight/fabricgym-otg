"""The ``otg.ccl_size_sweep`` methodology: one ``ccl`` run over a size range.

Core's experiment machinery and Studio load this module.  It plans one
``fabricgym run ccl`` step from the experiment's parameters and reads the
comparability key back from the run's recorded artifacts, so two runs only
share an experiment when they sent the same sweep.  Pure module: it must not
import snappi at load.  Only building the parameters' JSON Schema (an editor's
completions, such as Studio's) asks the installed snappi for each choose-one
field's values.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fabricgym.methodologies import Methodology, Next, Preset, RegisteredWorkload, Step
from fabricgym.reporting import Slot
from fabricgym.workloads import endpoints
from pydantic import BaseModel, ConfigDict, Field, field_validator

from fabricgym_otg.ccl import _helpers as helpers
from fabricgym_otg.ccl._site import OtgSiteError, site_settings
from fabricgym_otg.ccl._sizes import parse_sizes
from fabricgym_otg.ccl._sweep_key import ARTIFACT_FOR_FIELD, KEY_FIELDS, sweep_key

STEP_TAG = "otg.ccl_size_sweep.step"
SLOT_ID = "sweep"
_MIN_ENDPOINTS = 2


def _add_choices(schema: dict[str, Any]) -> None:
    """Offer each choose-one field's values, read from the installed snappi, as an ``enum``.

    Asked only when a schema is built, never at load. Validation stays free text,
    as the run flags are (snappi checks the value when the run builds its config),
    so a snappi that cannot answer leaves the fields free text instead of failing.
    """
    try:
        values = helpers.enum_values()
    except Exception:  # noqa: BLE001 - any snappi that cannot answer: no choices, still a schema
        return
    for field, choices in values.items():
        prop = schema["properties"][field]
        for branch in prop.get("anyOf", [prop]):
            if branch.get("type") == "string":
                branch["enum"] = list(choices)


class SizeSweepParams(BaseModel):
    """Every field maps to one ``ccl`` run flag; unset fields leave that flag's default."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_add_choices)

    sizes: str = Field(
        "32MB..512MB:2",
        description="Collective data sizes: '512MB', '512MB,1GB' or 'START..END[:STEP]'.",
    )
    iteration: int = Field(6, ge=1, description="Iterations of the collective per size.")
    collective: str = Field("all_to_all_parallel", description="The collective algorithm.")
    ethernet_mtu: int | None = Field(None, description="Ethernet MTU sent to the ports.")
    port_location: str | None = Field(
        None, description="Port location template; the workload's default applies when unset."
    )
    speed: str | None = Field(None, description="Layer1 speed, an OTG enum value.")
    fec_mode: str | None = Field(None, description="Layer1 FEC mode, an OTG enum value.")
    signaling: str | None = Field(None, description="Layer1 signaling, an OTG enum value.")
    dscp: int | None = Field(None, ge=0, le=63, description="DSCP of the data traffic.")
    ecn: str | None = Field(None, description="ECN codepoint of the data traffic, an OTG enum.")
    timeout_s: int = Field(1800, ge=1, description="Seconds before the run is abandoned.")

    @field_validator("sizes")
    @classmethod
    def _sizes_parse(cls, value: str) -> str:
        parse_sizes(value)
        return value


_FLAGS = (
    ("sizes", "--sizes"),
    ("iteration", "--iteration"),
    ("collective", "--collective"),
    ("ethernet_mtu", "--ethernet-mtu"),
    ("port_location", "--port-location"),
    ("speed", "--speed"),
    ("fec_mode", "--fec-mode"),
    ("signaling", "--signaling"),
    ("dscp", "--dscp"),
    ("ecn", "--ecn"),
    ("timeout_s", "--timeout-s"),
)


def step_args(params: SizeSweepParams) -> tuple[str, ...]:
    """The ``ccl`` flags for the fields that are set, in a fixed order."""
    args: list[str] = []
    for name, flag in _FLAGS:
        value = getattr(params, name)
        if value is not None:
            args += [flag, str(value)]
    return tuple(args)


def key(params: SizeSweepParams, target: Any) -> str:
    """The planned comparability key (``target`` is unused until defaults derive from it)."""
    values: dict[str, object] = {f: getattr(params, f, None) for f in KEY_FIELDS}
    values["sizes_bytes"] = parse_sizes(params.sizes)
    return sweep_key(values)


def _tags(manifest: Mapping[str, Any]) -> Mapping[str, Any]:
    return manifest.get("tags") or {}


def _artifact(manifest: Mapping[str, Any], name: str) -> str | None:
    entry = (manifest.get("plugin_artifacts") or {}).get(name)
    return None if entry is None else entry.get("value")


def run_key(manifest: Mapping[str, Any]) -> str | None:
    """The key rebuilt from a run's recorded artifacts; ``None`` for foreign runs."""
    tags = _tags(manifest)
    if tags.get("workload") != "ccl" or STEP_TAG not in tags:
        return None
    return sweep_key({f: _artifact(manifest, ARTIFACT_FOR_FIELD[f]) for f in KEY_FIELDS})


def _size_text(size: int) -> str:
    for unit, factor in (("TB", 1024**4), ("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if size >= factor and size % factor == 0:
            return f"{size // factor} {unit}"
    return f"{size} B"


def _span(sizes: list[int]) -> str:
    return f"{_size_text(sizes[0])} to {_size_text(sizes[-1])}"


def _recorded_sizes(manifest: Mapping[str, Any]) -> list[int]:
    return sorted(
        int(n) for n in (_artifact(manifest, "otg.ccl.sizes_bytes") or "").split(",") if n
    )


def slot(manifest: Mapping[str, Any]) -> Slot | None:
    if STEP_TAG not in _tags(manifest):
        return None
    sizes = _recorded_sizes(manifest)
    if not sizes:
        return None
    iterations = _artifact(manifest, "otg.ccl.iterations")
    return Slot(SLOT_ID, f"{_span(sizes)}, {iterations} iterations", "pick", ())


def label(manifest: Mapping[str, Any]) -> str:
    collective = _artifact(manifest, "otg.ccl.collective_algorithm")
    sizes = _recorded_sizes(manifest)
    return f"Size sweep, {collective}, {_span(sizes)}" if sizes else f"Size sweep, {collective}"


def requires(params: SizeSweepParams, topology: Any) -> list[str]:
    try:
        site_settings(topology)
    except OtgSiteError as exc:
        return [str(exc)]
    # The ccl workload drives the endpoints core derives for every host node;
    # the runner counts the same list.
    count = len(endpoints(topology))
    if count < _MIN_ENDPOINTS:
        return [
            f"{topology.name} has {count} endpoints a traffic generator drives; "
            f"the sweep needs at least {_MIN_ENDPOINTS}"
        ]
    return []


def plan(params: SizeSweepParams, facts: Any, done: Any) -> Next:
    sizes = parse_sizes(params.sizes)
    planned = Slot(SLOT_ID, f"{_span(sizes)}, {params.iteration} iterations", "pick", ())
    step = Step(SLOT_ID, planned, {STEP_TAG: SLOT_ID}, RegisteredWorkload("ccl", step_args(params)))
    return Next((step,), complete=True)


PRESETS = (
    Preset(
        "size-sweep",
        "Size sweep, server defaults",
        "Sweeps 32 MB to 512 MB with the server's own settings: no Layer1, MTU, DSCP or ECN is sent.",
        {},
    ),
    Preset(
        "size-sweep-400g-pam4-53-kp4-p3",
        "Size sweep, 400G PAM4-53 KP4, lossless priority 3",
        "Sweeps 32 MB to 512 MB with 400G PAM4-53 KP4 Layer1, MTU 9000 and DSCP 3 with ECT(0). "
        "Suits a 400GBASE-CR8 port in PAM4-53 mode on a fabric that maps DSCP 3 to a lossless queue.",
        {
            "speed": "speed_400_gbps",
            "fec_mode": "rs_fec_kp4",
            "signaling": "pam4_53_gbps",
            "ethernet_mtu": 9000,
            "dscp": 3,
            "ecn": "ect_0",
        },
    ),
)

METHODOLOGY = Methodology(
    id="otg.ccl_size_sweep",
    title="Collective size sweep",
    params=SizeSweepParams,
    key=key,
    run_key=run_key,
    slot=slot,
    label=label,
    plan=plan,
    report="otg.ccl_sweep",
    requires=requires,
    presets=PRESETS,
)
