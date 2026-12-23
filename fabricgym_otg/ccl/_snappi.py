"""Whether the installed snappi can run the ccl workload.

The workload builds its config, drives the run and reads its results through
snappi's OTG ``collective_communications`` model, which public snappi carries
from 1.68.0 (older builds, and any other snappi without it, are refused). The
plugin itself requires 1.70.0, the first with per-port data traffic DSCP/ECN.
Describing the workload (discovery, its CLI flags, the docs build, a results
viewer listing installed plugins) never imports snappi, so the workload loads with any snappi or none; only running it does,
and it refuses then with the reason this module gives.

The valid enum values (collectives, speeds, FEC modes) are deliberately not
copied here or into the definition: they belong to the installed snappi, whose
own schema rejects a bad value at run time and lists the valid ones.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


def model_problem() -> str | None:
    """Why the installed snappi cannot run ccl, or None when it can."""
    try:
        import snappi
    except ImportError:
        return "snappi is not installed"
    except Exception as exc:
        # A snappi that is installed but fails to import, such as generated
        # gRPC code newer than the installed grpcio, which raises RuntimeError.
        return f"snappi fails to import ({type(exc).__name__}: {exc})"
    if not hasattr(getattr(snappi, "Config", None), "collective_communications"):
        try:
            found = f"snappi {version('snappi')}"
        except PackageNotFoundError:
            found = "the installed snappi"
        return (
            f"{found} has no OTG collective_communications model "
            "(fabricgym-otg requires public snappi 1.70.0 or later)"
        )
    return None


def require_model() -> None:
    """Raise when the installed snappi cannot run ccl, saying which snappi it needs."""
    problem = model_problem()
    if problem is not None:
        raise RuntimeError(
            f"the ccl workload cannot run: {problem}. Install a snappi build with "
            "the OTG collective_communications model. Reports over stored ccl runs "
            "do not need it."
        )
