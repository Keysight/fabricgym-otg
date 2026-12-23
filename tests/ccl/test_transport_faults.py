"""A transport error mid-run stops the run, closes the API, and surfaces as CclRunFailed."""

from __future__ import annotations

import time

import pytest
import snappi

from fabricgym_otg.ccl._session import CclRunFailed, CclSession
from tests.ccl.test_runner import _api, _runner_for, _workload


def test_get_states_error_stops_and_closes(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    api = _api(get_states_error=ConnectionError("gone"))
    with pytest.raises(CclRunFailed, match="gone") as info:
        _runner_for(api, tmp_path).run(_workload(), topology)
    assert isinstance(info.value.__cause__, ConnectionError)
    assert api.execution_states[-1] == "stop"
    assert api.closed is True


def test_set_control_state_error_is_ccl_run_failed(routed_two_hosts, tmp_path):
    _, topology = routed_two_hosts
    # The stop also fails (same scripted error); it must not mask the start error.
    api = _api(set_control_state_error=ConnectionError("gone"))
    with pytest.raises(CclRunFailed, match="gone"):
        _runner_for(api, tmp_path).run(_workload(), topology)
    assert api.execution_states[-1] == "stop"
    assert api.closed is True


def test_unreachable_controller():
    # Nothing listens on port 1: the connection is refused, no real network needed.
    session = CclSession("127.0.0.1:1", transport="grpc", timeout_s=2)
    started = time.monotonic()
    try:
        with pytest.raises(CclRunFailed):
            session.configure(snappi.Config())
    finally:
        session.close()
    assert time.monotonic() - started < 30
