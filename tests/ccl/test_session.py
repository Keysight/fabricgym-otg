from __future__ import annotations

import pytest
import snappi
from fabricgym.workloads import ProgressEvent

from fabricgym_otg.ccl._session import (
    CclOutcome,
    CclRunFailed,
    CclRunStopped,
    CclSession,
    CclTimeout,
)
from tests.ccl.fake_api import FakeApi


def session(api, **kw):
    kw.setdefault("poll_interval_s", 0.001)
    return CclSession("loc", api=api, **kw)


def test_success_returns_warnings():
    api = FakeApi([("started", None, []), ("stopped", "success", ["slow link"])])
    assert session(api).wait() == CclOutcome(warnings=["slow link"])


def test_failure_raises_with_server_errors():
    api = FakeApi([("stopped", "failure", ["bad qp", "no route"])])
    with pytest.raises(CclRunFailed) as exc:
        session(api).wait()
    assert exc.value.errors == ["bad qp", "no route"]


def test_manual_stop_raises():
    api = FakeApi([("stopped", "manual", [])])
    with pytest.raises(CclRunStopped):
        session(api).wait()


def test_unrun_keeps_polling_until_terminal():
    api = FakeApi([("stopped", "unrun", []), ("started", None, []), ("stopped", "success", [])])
    assert session(api).wait() == CclOutcome(warnings=[])
    assert api.get_states_calls == 3


def test_timeout_names_last_state():
    api = FakeApi([("started", None, [])])
    with pytest.raises(CclTimeout) as exc:
        session(api, poll_interval_s=0.01, timeout_s=0.05).wait()
    assert exc.value.last_state == "started"
    assert "started" in str(exc.value)


def test_timeout_names_unrun_sub_state():
    api = FakeApi([("stopped", "unrun", [])])
    with pytest.raises(CclTimeout) as exc:
        session(api, poll_interval_s=0.01, timeout_s=0.05).wait()
    assert exc.value.last_state == "stopped/unrun"


def test_set_config_rejection_is_run_failed():
    api = FakeApi(set_config_error=RuntimeError("port 3 not found"))
    with pytest.raises(CclRunFailed) as exc:
        session(api).configure(snappi.Config())
    assert exc.value.errors == ["port 3 not found"]


def test_start_and_stop_send_control_state():
    api = FakeApi()
    s = session(api)
    s.start()
    s.stop()
    assert api.execution_states == ["start", "stop"]


def test_progress_event_per_state_change():
    api = FakeApi([("started", None, []), ("started", None, []), ("stopped", "success", [])])
    events: list[ProgressEvent] = []
    session(api, progress=events.append).wait()
    assert [e.levels[0].detail for e in events] == ["started", "stopped/success"]


def test_api_property_and_close():
    api = FakeApi()
    s = session(api)
    assert s.api is api
    s.close()
    assert api.closed


def test_stopped_with_unset_sub_choice_fails_instead_of_polling():
    # Only unrun keeps polling; with no timeout an unset sub-choice would hang.
    api = FakeApi([("stopped", None, [])])
    with pytest.raises(CclRunFailed, match="stopped/unknown") as exc:
        session(api).wait()
    assert api.get_states_calls == 1
    assert exc.value.errors and "stopped/unknown" in exc.value.errors[0]


def test_unset_execution_choice_is_non_terminal_and_named_unknown():
    api = FakeApi([(None, None, [])])
    events: list[ProgressEvent] = []
    with pytest.raises(CclTimeout) as exc:
        session(api, poll_interval_s=0.01, timeout_s=0.05, progress=events.append).wait()
    assert exc.value.last_state == "unknown"
    assert [e.levels[0].detail for e in events] == ["unknown"]


def test_unset_execution_choice_then_success():
    api = FakeApi([(None, None, []), ("stopped", "success", [])])
    assert session(api).wait() == CclOutcome(warnings=[])


def test_failure_message_names_code_and_kind_and_keeps_errors_verbatim():
    api = FakeApi(
        [("stopped", "failure", ["bad qp", "no route"])], failure_code=13, failure_kind="internal"
    )
    with pytest.raises(CclRunFailed) as exc:
        session(api).wait()
    assert exc.value.errors == ["bad qp", "no route"]
    assert "code 13" in str(exc.value)
    assert "kind internal" in str(exc.value)
    assert "bad qp; no route" in str(exc.value)


def test_failure_without_code_or_kind_is_errors_only():
    api = FakeApi([("stopped", "failure", ["bad qp"])])
    with pytest.raises(CclRunFailed) as exc:
        session(api).wait()
    assert str(exc.value) == "bad qp"
