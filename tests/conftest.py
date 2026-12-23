"""Fixtures shared by every test module."""

from __future__ import annotations

import pytest

from tests._skip_gate import pytest_sessionfinish  # noqa: F401


@pytest.fixture
def run_two_sizes(tmp_path):
    """A complete run directory: two data sizes, five tables, recorded MTU 9000,
    on a two-tier fabric with every switch telemetry series the report charts."""
    from tests.ccl.run_fixtures import build_run, switch_telemetry

    return build_run(tmp_path / "run_two_sizes", timeseries=switch_telemetry(), tiers=2)


@pytest.fixture
def run_implausible_latency(tmp_path):
    """Like ``run_two_sizes``, with per-QP latency of timestamp-wrap noise (~5.4 s)."""
    from tests.ccl.run_fixtures import IMPLAUSIBLE_LATENCY_NS, build_run

    return build_run(tmp_path / "run_implausible_latency", latency_ns=IMPLAUSIBLE_LATENCY_NS)
