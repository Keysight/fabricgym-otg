"""A scripted stand-in for the snappi Api, built on a real offline client.

Request and response objects come from a real offline ``snappi.api()`` so
the code under test navigates genuine models. Later tasks extend this fake
(metrics pages) and inject it through the runner's ``api_factory`` seam.
"""

from __future__ import annotations

from typing import Any

import snappi

# One scripted get_states answer: (execution choice, stopped sub-choice, messages).
# The messages are warnings for stopped/success and errors for stopped/failure.
# A None choice or sub-choice leaves that field unset on the response.
StateStep = tuple[str | None, str | None, list[str]]

# One scripted metrics table: its rows (dicts keyed by OTG field names) and
# optionally the total_rows the server reports, which may disagree with len(rows)
# (None leaves total_rows unset).
MetricRows = list[dict[str, Any]] | tuple[list[dict[str, Any]], int | None]


class FakeApi:
    def __init__(
        self,
        states: list[StateStep] | None = None,
        *,
        failure_code: int | None = None,
        failure_kind: str | None = None,
        set_config_error: Exception | None = None,
        get_states_error: Exception | None = None,
        set_control_state_error: Exception | None = None,
        interrupt_on_get_states: int | None = None,
        metrics: dict[str, MetricRows] | None = None,
        metrics_error: Exception | None = None,
        ignore_start: bool = False,
        config_warnings: list[str] | None = None,
    ) -> None:
        self._real = snappi.api()
        self._states = list(states or [])
        self._set_config_error = set_config_error
        self._interrupt_on = interrupt_on_get_states
        self._get_states_error = get_states_error
        self._set_control_state_error = set_control_state_error
        self._metrics = metrics or {}
        self._metrics_error = metrics_error
        # One (table, start, count) per get_metrics call.
        self.metrics_requests: list[tuple[str, int, int]] = []
        self.configs: list[Any] = []
        self.control_states: list[Any] = []
        self.execution_states: list[str] = []
        self.get_states_calls = 0
        self.closed = False
        self._failure_code = failure_code
        self._failure_kind = failure_kind
        # A server that ignores pagination.start and always serves the first rows.
        self._ignore_start = ignore_start
        self._config_warnings = config_warnings

    # Request/response factories delegate to the real offline client.
    def control_state(self) -> Any:
        return self._real.control_state()

    def states_request(self) -> Any:
        return self._real.states_request()

    def metrics_request(self) -> Any:
        return self._real.metrics_request()

    def set_config(self, config: Any) -> Any:
        self.configs.append(config)
        if self._set_config_error is not None:
            raise self._set_config_error
        if self._config_warnings is None:
            return None
        # The real Api returns a Warning model carrying the server's warnings.
        warning = snappi.Warning()
        warning.warnings = list(self._config_warnings)
        return warning

    def set_control_state(self, control_state: Any) -> None:
        self.control_states.append(control_state)
        self.execution_states.append(control_state.collective_communications.execution.state)
        if self._set_control_state_error is not None:
            raise self._set_control_state_error

    def get_states(self, request: Any) -> Any:
        self.get_states_calls += 1
        if self._interrupt_on is not None and self.get_states_calls == self._interrupt_on:
            raise KeyboardInterrupt
        if self._get_states_error is not None:
            raise self._get_states_error
        # The last scripted step repeats forever.
        step = self._states[min(self.get_states_calls, len(self._states)) - 1]
        choice, sub_choice, messages = step
        response = snappi.StatesResponse()
        execution = response.collective_communications.execution
        if choice is not None:
            execution.choice = choice
        if choice == "stopped" and sub_choice is not None:
            stopped = execution.stopped
            stopped.choice = sub_choice
            if sub_choice == "success":
                stopped.success.warnings = list(messages)
            elif sub_choice == "failure":
                failure = stopped.failure
                failure.errors = list(messages)
                if self._failure_code is not None:
                    failure.code = self._failure_code
                if self._failure_kind is not None:
                    failure.kind = self._failure_kind
        return response

    def get_metrics(self, request: Any) -> Any:
        single = request.collective_communications.single_collective
        table = single.choice
        start = request.pagination.start or 0
        count = request.pagination.count
        self.metrics_requests.append((table, start, count))
        if self._metrics_error is not None:
            raise self._metrics_error
        scripted = self._metrics.get(table, [])
        rows, total = scripted if isinstance(scripted, tuple) else (scripted, len(scripted))
        first = 0 if self._ignore_start else start
        page = rows[first : first + count]
        response = snappi.MetricsResponse()
        response.choice = "collective_communications_metrics"
        table_out = getattr(response.collective_communications_metrics.single_collective, table)
        for row in page:
            metric = table_out.add()
            for name, value in row.items():
                setattr(metric, name, value)  # real model: unknown names raise
        response.pagination.start_index = start
        response.pagination.number_of_rows_returned = len(page)
        if total is not None:
            response.pagination.total_rows = total
        return response

    def close(self) -> None:
        self.closed = True
