"""Comparability key for a size sweep.

The methodology computes the planned key from experiment parameters and the
run key from a run's recorded artifacts; core requires the two to be equal.
Schema defaults count as unset, because the server fills them in on
read-back.  Pure module: it must not import snappi.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

KEY_FIELDS: tuple[str, ...] = (
    "collective",
    "sizes_bytes",
    "iteration",
    "ethernet_mtu",
    "speed",
    "fec_mode",
    "signaling",
    "dscp",
    "ecn",
)

# Literal copy of the OTG schema defaults (snappi 1.73.0); a test compares
# them with the installed snappi.
SCHEMA_DEFAULTS: Mapping[str, str] = {
    "ethernet_mtu": "1500",
    "fec_mode": "default",
    "signaling": "auto",
    "dscp": "24",
    "ecn": "ect_1",
}

ARTIFACT_FOR_FIELD: Mapping[str, str] = {
    "collective": "otg.ccl.collective_algorithm",
    "sizes_bytes": "otg.ccl.sizes_bytes",
    "iteration": "otg.ccl.iterations",
    "ethernet_mtu": "otg.ccl.ethernet_mtu",
    "speed": "otg.ccl.layer1_speed",
    "fec_mode": "otg.ccl.layer1_fec_mode",
    "signaling": "otg.ccl.layer1_signaling",
    "dscp": "otg.ccl.data_dscp",
    "ecn": "otg.ccl.data_ecn",
}


def _scalar(value: object) -> str:
    """Integer string for numbers and numeric strings; other text unchanged."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    text = str(value).strip()
    try:
        return str(int(text))
    except ValueError:
        pass
    try:
        number = float(text)
    except ValueError:
        return text
    return str(int(number)) if number.is_integer() else text


def _sizes(value: object) -> str:
    items: Sequence[object]
    if isinstance(value, str):
        items = [part for part in value.split(",") if part.strip()]
    elif isinstance(value, Sequence):
        items = value
    else:
        items = [value]
    try:
        return ",".join(str(n) for n in sorted(int(_scalar(i)) for i in items))
    except ValueError:
        return ",".join(_scalar(i) for i in items)


def canonical(field: str, value: object) -> str:
    """The comparable text of one key field; unset and default give ``""``."""
    if value is None or value == "":
        return ""
    text = _sizes(value) if field == "sizes_bytes" else _scalar(value)
    return "" if text == SCHEMA_DEFAULTS.get(field) else text


def sweep_key(values: Mapping[str, object]) -> str:
    """The ``|``-joined comparability key of one set of field values."""
    return "|".join(canonical(f, values.get(f)) for f in KEY_FIELDS)
