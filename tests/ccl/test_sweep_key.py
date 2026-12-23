"""The size-sweep comparability key."""

from __future__ import annotations

import pytest

from fabricgym_otg.ccl._sweep_key import (
    ARTIFACT_FOR_FIELD,
    KEY_FIELDS,
    SCHEMA_DEFAULTS,
    canonical,
    sweep_key,
)


def test_schema_defaults_match_installed_snappi() -> None:
    snappi = pytest.importorskip("snappi")
    layer1 = snappi.Layer1._DEFAULTS
    assert str(layer1["fec_mode"]) == SCHEMA_DEFAULTS["fec_mode"]
    assert str(layer1["signaling"]) == SCHEMA_DEFAULTS["signaling"]
    assert str(snappi.DeviceEthernet._DEFAULTS["mtu"]) == SCHEMA_DEFAULTS["ethernet_mtu"]
    assert str(snappi.Rocev2DataTrafficPriorityValue._DEFAULTS["value"]) == SCHEMA_DEFAULTS["dscp"]
    assert str(snappi.Rocev2DataTraffic._DEFAULTS["ecn_value"]) == SCHEMA_DEFAULTS["ecn"]


def test_default_counts_as_unset() -> None:
    assert canonical("fec_mode", "default") == canonical("fec_mode", None) == ""
    assert canonical("dscp", 24) == ""
    assert canonical("ethernet_mtu", "1500") == ""


def test_numbers_normalize() -> None:
    assert canonical("ethernet_mtu", 9000) == canonical("ethernet_mtu", "9000") == "9000"
    assert canonical("ethernet_mtu", 9000.0) == "9000"


def test_sizes_as_list_or_recorded_string_match() -> None:
    assert canonical("sizes_bytes", [67108864, 33554432]) == canonical(
        "sizes_bytes", "33554432,67108864"
    )


def test_multi_value_string_passes_through() -> None:
    assert canonical("dscp", "3,10") == "3,10"
    assert canonical("dscp", "3,10") != canonical("dscp", 3)


def test_partial_layer1_planned_equals_recorded() -> None:
    planned = {"speed": "speed_400_gbps"}
    recorded = {"speed": "speed_400_gbps", "fec_mode": "default", "signaling": "auto"}
    assert sweep_key(planned) == sweep_key(recorded)


def test_ecn_only_planned_equals_recorded() -> None:
    assert sweep_key({"ecn": "ect_0"}) == sweep_key({"ecn": "ect_0", "dscp": "24"})


def test_key_shape_and_artifact_map() -> None:
    assert sweep_key({}) == "|" * (len(KEY_FIELDS) - 1)
    assert set(ARTIFACT_FOR_FIELD) == set(KEY_FIELDS)
    assert ARTIFACT_FOR_FIELD["iteration"] == "otg.ccl.iterations"


_DIFFERING = {
    "collective": ("all_reduce", "all_gather"),
    "sizes_bytes": ("1048576", "2097152"),
    "iteration": (5, 10),
    "ethernet_mtu": (4200, 9000),
    "speed": ("speed_100_gbps", "speed_400_gbps"),
    "fec_mode": ("rs528", "rs544"),
    "signaling": ("pam4_112_gbps", "nrz"),
    "dscp": (3, 10),
    "ecn": ("ect_0", "ect_1_alt"),
}


@pytest.mark.parametrize("field", KEY_FIELDS)
def test_differing_field_changes_the_key(field: str) -> None:
    a, b = _DIFFERING[field]
    assert sweep_key({field: a}) != sweep_key({field: b})
