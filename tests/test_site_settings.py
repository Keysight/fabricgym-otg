"""The OTG site block, its ``fabricgym.site_files`` hook and the workload's guide declarations."""

from __future__ import annotations

from pathlib import Path

import pytest
from fabricgym.methodologies import site_files_problem
from fabricgym.workloads import TRAFFIC_GENERATOR
from pydantic import ValidationError

from fabricgym_otg.ccl import OtgSiteError, site_settings, workload_definition
from fabricgym_otg.ccl._site import OtgSiteSettings
from fabricgym_otg.site_files import site_files
from tests.ccl.conftest import routed_two_hosts_topology


def test_location_required():
    with pytest.raises(ValidationError) as err:
        OtgSiteSettings()
    assert {e["loc"][0] for e in err.value.errors()} == {"location"}


def test_transport_defaults_to_grpc():
    assert OtgSiteSettings(location="x:1").transport == "grpc"


def test_settings_refuse_unknown_key():
    with pytest.raises(ValidationError, match="locaton"):
        OtgSiteSettings(locaton="x:1", location="x:1")


@pytest.mark.parametrize(
    ("key", "value", "flag"),
    [
        ("port_location", "{port_id}", "--port-location"),
        ("speed", "speed_400_gbps", "--speed"),
        ("fec_mode", "rs_fec", "--fec-mode"),
        ("ethernet_mtu", 9000, "--ethernet-mtu"),
    ],
)
def test_moved_field_is_rejected_naming_its_flag(key, value, flag):
    with pytest.raises(ValidationError) as err:
        OtgSiteSettings.model_validate({"location": "x:1", key: value})
    assert f"plugins.otg.{key} is a run setting now: pass {flag} on the run" in str(err.value)
    assert "remove it from the site file" in str(err.value)


def _topology(block):
    _, topo = routed_two_hosts_topology()
    return topo.model_copy(update={"plugins": {"otg": block} if block is not None else {}})


def test_invalid_transport_names_the_field():
    with pytest.raises(OtgSiteError, match="transport"):
        site_settings(_topology({"location": "x:1", "transport": "udp"}))


def test_site_settings_reads_the_topology_block():
    got = site_settings(_topology({"location": "h:1", "transport": "http"}))
    assert got == OtgSiteSettings(location="h:1", transport="http")


def test_missing_block_names_the_block_and_the_rebuild():
    with pytest.raises(OtgSiteError, match=r"plugins\.otg") as err:
        site_settings(_topology(None))
    assert "location" in str(err.value)
    assert "site file" in str(err.value)
    assert "rebuild" in str(err.value)


def test_invalid_block_raises_site_error_with_the_message():
    with pytest.raises(OtgSiteError, match=r"plugins\.otg\.speed is a run setting now"):
        site_settings(_topology({"location": "h:1", "speed": "speed_400_gbps"}))
    with pytest.raises(OtgSiteError, match="location"):
        site_settings(_topology({"transport": "grpc"}))


def test_hook_reply_passes_core_check():
    reply = site_files(Path("/tmp/site.yaml"), {"location": "x:1"})
    assert site_files_problem(reply, "otg") is None
    assert reply["files"] == []
    assert reply["block_schema"] == OtgSiteSettings.model_json_schema()


def test_definition_declares_guide_fields():
    d = workload_definition
    assert d.site_settings.block == "otg"
    assert d.site_settings.model is OtgSiteSettings
    assert [x.endpoint for x in d.drives] == [TRAFFIC_GENERATOR]
    assert set(d.smoke) <= {p.name for p in d.params}


def test_no_param_help_points_at_the_site_block():
    stale = [p.name for p in workload_definition.params if "plugins.otg" in (p.help or "")]
    assert stale == []
