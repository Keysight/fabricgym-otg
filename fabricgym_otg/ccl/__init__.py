"""The collective-communications (CCL) workload.

Public surface: the params carrier and session API, the passthrough
``helpers`` fragments, ``workload_result`` (a collected run as the results a
run stores) and the ``workload_definition`` entry-point hook.
"""

from typing import TYPE_CHECKING, Any

from fabricgym_otg.ccl import _helpers as helpers
from fabricgym_otg.ccl._params import CclParams
from fabricgym_otg.ccl._site import OtgSiteError, OtgSiteSettings, site_settings

if TYPE_CHECKING:
    from fabricgym_otg.ccl._runner import workload_definition, workload_result
    from fabricgym_otg.ccl._session import CclSession

__all__ = [
    "CclParams",
    "CclSession",
    "OtgSiteError",
    "OtgSiteSettings",
    "helpers",
    "site_settings",
    "workload_definition",
    "workload_result",
]

# Loaded on first use: the runner and session need a snappi with the OTG
# collective model, and importing this package (as every entry point here
# does, the report's included) must not require one.
_LAZY = {
    "workload_definition": "fabricgym_otg.ccl._runner",
    "workload_result": "fabricgym_otg.ccl._runner",
    "CclSession": "fabricgym_otg.ccl._session",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        import importlib

        return getattr(importlib.import_module(_LAZY[name]), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
