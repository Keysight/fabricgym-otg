"""Loading the plugin never imports snappi; only running the workload does.

Reports, sources and roles only read stored CSVs and manifests, and the
workload definition only describes the workload, so discovery (the docs
build, a results viewer listing installed plugins) works with any snappi or
none, including one that is installed but fails to import. Only running the
workload needs a snappi with the OTG collective model, and it says so when
the installed one cannot.

Each case runs in a fresh interpreter: an import already cached in this
process would hide the failure.
"""

import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

_LOAD_REPORT_SIDE = """
from importlib.metadata import entry_points
loaded = []
for group in ("fabricgym.reports", "fabricgym.sources", "fabricgym.roles"):
    for ep in entry_points(group=group):
        if ep.value.startswith("fabricgym_otg"):
            ep.load()
            loaded.append(ep.name)
print(sorted(loaded))
"""

_OLD_SNAPPI = """
import sys, types
stub = types.ModuleType("snappi")
stub.Config = type("Config", (), {})  # a snappi without collective_communications
sys.modules["snappi"] = stub
"""

_BROKEN_SNAPPI = """
import sys
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
class _Broken(MetaPathFinder, Loader):
    # A snappi whose generated gRPC code needs a newer grpcio than is installed.
    def find_spec(self, name, path=None, target=None):
        return ModuleSpec(name, self) if name == "snappi" else None
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        raise RuntimeError("the grpc package installed is at version 1.78.0")
sys.meta_path.insert(0, _Broken())
"""

_NO_SNAPPI = 'import sys\nsys.modules["snappi"] = None\n'

_SETUPS = pytest.mark.parametrize(
    "setup",
    [_OLD_SNAPPI, _NO_SNAPPI, _BROKEN_SNAPPI],
    ids=["old-snappi", "no-snappi", "broken-snappi"],
)


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)


_LOAD_EVERY_ENTRY_POINT = """
import sys
from importlib.metadata import entry_points
loaded = []
for group in ("fabricgym.reports", "fabricgym.sources", "fabricgym.roles", "fabricgym.workloads"):
    for ep in entry_points(group=group):
        if ep.value.startswith("fabricgym_otg"):
            ep.load()
            loaded.append(ep.name)
print(sorted(loaded))
print("SNAPPI_IMPORTED", "snappi" in sys.modules)
"""


def test_loading_every_entry_point_never_imports_snappi():
    # The real snappi is installed here; loading must still leave it alone.
    result = _run(_LOAD_EVERY_ENTRY_POINT)
    assert result.returncode == 0, result.stderr
    assert "'ccl'" in result.stdout and "otg_ccl_sweep" in result.stdout
    assert "SNAPPI_IMPORTED False" in result.stdout


@_SETUPS
def test_reports_sources_and_roles_load_with_any_snappi(setup):
    result = _run(setup + _LOAD_REPORT_SIDE)
    assert result.returncode == 0, result.stderr
    assert "otg_ccl_sweep" in result.stdout and "otg_ccl" in result.stdout


_LOAD_AND_RUN_WORKLOAD = """
from importlib.metadata import entry_points
(ep,) = entry_points(group="fabricgym.workloads", name="ccl")
defn = ep.load()
print("DESCRIPTION", defn.description)
(collective,) = [p for p in defn.params if p.name == "collective"]
print("CHOICES", collective.choices)
from fabricgym_otg.ccl._runner import CclRunner
try:
    CclRunner.run(object.__new__(CclRunner), None, None)
except RuntimeError as exc:
    print("RUN_ERROR", exc)
"""


@_SETUPS
def test_the_workload_loads_but_refuses_to_run_without_the_model(setup):
    result = _run(setup + _LOAD_AND_RUN_WORKLOAD)
    assert result.returncode == 0, result.stderr
    assert "DESCRIPTION OTG collective-communications" in result.stdout
    assert "CHOICES None" in result.stdout
    assert "RUN_ERROR the ccl workload cannot run" in result.stdout
    assert "collective_communications" in result.stdout


def test_a_snappi_that_fails_to_import_is_named_in_the_refusal():
    result = _run(_BROKEN_SNAPPI + _LOAD_AND_RUN_WORKLOAD)
    assert result.returncode == 0, result.stderr
    assert "snappi fails to import (RuntimeError: the grpc package" in result.stdout


def test_the_definition_leaves_enum_values_to_snappi():
    # Copied enum lists would go stale when snappi gains a value; snappi checks
    # them at run time instead (see test_config's bad-enum cases).
    result = _run(_LOAD_AND_RUN_WORKLOAD.split("from fabricgym_otg.ccl._runner")[0])
    assert result.returncode == 0, result.stderr
    assert "CHOICES None" in result.stdout


_LOAD_METHODOLOGY = """
import sys
from importlib.metadata import entry_points
(ep,) = entry_points(group="fabricgym.methodologies", name="ccl_size_sweep")
methodology = ep.load()
from fabricgym_otg.ccl.methodology import PRESETS, SizeSweepParams
for preset in PRESETS:
    SizeSweepParams(**preset.params)
print("PRESETS", [p.name for p in PRESETS])
print("SNAPPI_IMPORTED", "snappi" in sys.modules)
"""


def test_the_methodology_and_its_presets_load_without_snappi():
    result = _run(_NO_SNAPPI + _LOAD_METHODOLOGY)
    assert result.returncode == 0, result.stderr
    assert "size-sweep-400g-pam4-53-kp4-p3" in result.stdout


def test_loading_the_methodology_never_imports_the_real_snappi():
    result = _run(_LOAD_METHODOLOGY)
    assert result.returncode == 0, result.stderr
    assert "SNAPPI_IMPORTED False" in result.stdout


_METHODOLOGY_SCHEMA = """
import json
from fabricgym_otg.ccl.methodology import SizeSweepParams
schema = json.dumps(SizeSweepParams.model_json_schema())
print("HAS_ENUM", '"enum"' in schema)
"""


@_SETUPS
def test_the_params_schema_builds_without_choices_when_snappi_cannot_give_them(setup):
    # The editor's choices come from the installed snappi when a schema is asked
    # for; without a usable one the fields stay free text instead of failing.
    result = _run(setup + _METHODOLOGY_SCHEMA)
    assert result.returncode == 0, result.stderr
    assert "HAS_ENUM False" in result.stdout
