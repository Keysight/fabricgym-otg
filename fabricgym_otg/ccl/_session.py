"""Drive one collective run through the OTG control and state API."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from fabricgym.workloads import ProgressEvent, ProgressLevel

if TYPE_CHECKING:
    from collections.abc import Callable

    import snappi


class CclRunFailed(RuntimeError):
    """The server rejected the config or reported ``stopped/failure``.

    ``errors`` holds the server's messages verbatim; ``code`` and ``kind`` are
    the failure's code and kind when the server set them, and lead the message.
    """

    def __init__(
        self, errors: list[str], *, code: int | None = None, kind: str | None = None
    ) -> None:
        self.errors = errors
        self.code = code
        self.kind = kind
        text = "; ".join(errors) if errors else "collective run failed"
        detail = ", ".join(
            part
            for part in (
                f"kind {kind}" if kind is not None else "",
                f"code {code}" if code is not None else "",
            )
            if part
        )
        super().__init__(f"({detail}) {text}" if detail else text)


class CclRunStopped(RuntimeError):
    """The run was stopped manually (``stopped/manual``)."""


class CclTimeout(RuntimeError):
    """The server never reached a terminal state within the timeout."""

    def __init__(self, last_state: str, timeout_s: float) -> None:
        self.last_state = last_state
        super().__init__(
            f"collective run did not finish within {timeout_s:g}s; last state: {last_state}"
        )


@dataclass(frozen=True)
class CclOutcome:
    warnings: list[str]


class CclSession:
    def __init__(
        self,
        location: str,
        *,
        transport: Literal["grpc", "http"] = "grpc",
        api: Any | None = None,
        poll_interval_s: float = 2.0,
        timeout_s: float | None = None,
        progress: Callable[[ProgressEvent], None] | None = None,
    ) -> None:
        if api is None:
            import snappi

            api = snappi.api(location=location, transport=transport)
        self._api = api
        self._poll_interval_s = poll_interval_s
        self._timeout_s = timeout_s
        self._progress = progress

    @property
    def api(self) -> Any:
        return self._api

    def configure(self, config: snappi.Config) -> list[str]:
        """Send ``config``; return the warnings the server attached to accepting it."""
        try:
            response = self._api.set_config(config)
        except Exception as exc:
            raise CclRunFailed([str(exc)]) from exc
        return list(getattr(response, "warnings", None) or [])

    def start(self) -> None:
        self._set_execution("start")

    def stop(self) -> None:
        self._set_execution("stop")

    def _set_execution(self, which: Literal["start", "stop"]) -> None:
        control = self._api.control_state()
        control.choice = control.COLLECTIVE_COMMUNICATIONS
        execution = control.collective_communications.execution
        execution.state = execution.START if which == "start" else execution.STOP
        self._api.set_control_state(control)

    def wait(self) -> CclOutcome:
        request = self._api.states_request()
        request.choice = request.COLLECTIVE_COMMUNICATIONS
        request.collective_communications.choice = request.collective_communications.EXECUTION

        deadline = None if self._timeout_s is None else time.monotonic() + self._timeout_s
        last_state = ""
        while True:
            execution = self._api.get_states(request).collective_communications.execution
            # An unset choice is not terminal; it is named "unknown", never None.
            stopped = execution.stopped if execution.choice == execution.STOPPED else None
            if stopped is None:
                state = execution.choice or "unknown"
            else:
                state = f"stopped/{stopped.choice or 'unknown'}"
            if state != last_state:
                last_state = state
                self._emit(state)

            if stopped is not None:
                if stopped.choice == stopped.SUCCESS:
                    return CclOutcome(warnings=list(stopped.success.warnings or []))
                if stopped.choice == stopped.FAILURE:
                    failure = stopped.failure
                    raise CclRunFailed(
                        list(failure.errors or []), code=failure.code, kind=failure.kind
                    )
                if stopped.choice == stopped.MANUAL:
                    raise CclRunStopped("collective run was stopped manually")
                if stopped.choice != stopped.UNRUN:
                    # Stopped with no outcome this client knows: polling would
                    # never end without a timeout, so fail naming the state.
                    raise CclRunFailed([f"collective run stopped with no known outcome: {state}"])
                # unrun: the server has not picked the run up yet; keep polling.

            delay = self._poll_interval_s
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    assert self._timeout_s is not None
                    raise CclTimeout(last_state, self._timeout_s)
                delay = min(delay, remaining)
            time.sleep(delay)

    def close(self) -> None:
        close = getattr(self._api, "close", None)
        if callable(close):
            close()

    def _emit(self, state: str) -> None:
        if self._progress is not None:
            self._progress(ProgressEvent(levels=(ProgressLevel("state", 1, 1, state),)))
