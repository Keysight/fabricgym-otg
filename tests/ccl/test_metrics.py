"""Paged metrics collection against the scripted fake API."""

from __future__ import annotations

import pandas as pd
import pytest

from fabricgym_otg.ccl._metrics import TABLES, collect, fetch_table
from fabricgym_otg.ccl._session import CclRunFailed
from tests.ccl.fake_api import FakeApi


def _rows(n: int) -> list[dict[str, int]]:
    return [{"source_qp_id": i, "avg_latency_ns": 100 + i} for i in range(n)]


def test_pages_until_total_rows() -> None:
    api = FakeApi(metrics={"qpairs": _rows(2500)})
    df = fetch_table(api, "qpairs", page_size=1000)
    assert len(df) == 2500
    assert df["source_qp_id"].tolist() == list(range(2500))
    assert [s for _, s, _ in api.metrics_requests] == [0, 1000, 2000]


def test_exact_multiple_stops_without_extra_request() -> None:
    api = FakeApi(metrics={"qpairs": _rows(2000)})
    df = fetch_table(api, "qpairs", page_size=1000)
    assert len(df) == 2000
    assert df["source_qp_id"].is_unique
    assert [s for _, s, _ in api.metrics_requests] == [0, 1000]


def test_empty_page_before_total_stops() -> None:
    # The server reports 3000 rows but only holds the first page.
    api = FakeApi(metrics={"qpairs": (_rows(1000), 3000)})
    df = fetch_table(api, "qpairs", page_size=1000)
    assert len(df) == 1000
    assert df["source_qp_id"].is_unique
    assert [s for _, s, _ in api.metrics_requests] == [0, 1000]


def test_unknown_total_pages_until_a_short_page() -> None:
    api = FakeApi(metrics={"qpairs": (_rows(2500), None)})
    df = fetch_table(api, "qpairs", page_size=1000)
    assert df["source_qp_id"].tolist() == list(range(2500))
    assert [s for _, s, _ in api.metrics_requests] == [0, 1000, 2000]


def test_unknown_total_with_a_server_ignoring_start_terminates() -> None:
    api = FakeApi(metrics={"qpairs": (_rows(3), None)}, ignore_start=True)
    df = fetch_table(api, "qpairs", page_size=1000)
    assert df["source_qp_id"].tolist() == [0, 1, 2]
    assert len(api.metrics_requests) == 1


def test_zero_total_with_rows_is_unknown_not_truncated() -> None:
    # A server leaving total_rows at 0 (the wire default) must not cut the table at one page.
    api = FakeApi(metrics={"qpairs": (_rows(2500), 0)})
    df = fetch_table(api, "qpairs", page_size=1000)
    assert df["source_qp_id"].tolist() == list(range(2500))
    assert [s for _, s, _ in api.metrics_requests] == [0, 1000, 2000]


def test_zero_rows_gives_empty_frame() -> None:
    api = FakeApi(metrics={"qpairs": []})
    df = fetch_table(api, "qpairs", page_size=1000)
    assert df.empty
    assert len(api.metrics_requests) == 1


def test_columns_are_otg_field_names() -> None:
    api = FakeApi(metrics={"qpairs": _rows(3)})
    df = fetch_table(api, "qpairs")
    assert "avg_latency_ns" in df.columns
    assert "column_names" not in df.columns


def test_request_selects_table_with_all_columns() -> None:
    api = FakeApi(metrics={"flows": []})
    fetch_table(api, "flows", page_size=50)
    assert api.metrics_requests == [("flows", 0, 50)]


def test_fetch_error_is_run_failed() -> None:
    api = FakeApi(metrics_error=RuntimeError("boom"))
    with pytest.raises(CclRunFailed) as exc:
        fetch_table(api, "ports")
    assert exc.value.errors == ["metrics ports: boom"]


def test_collect_fetches_every_table() -> None:
    api = FakeApi(metrics={"summary": [{"bus_bw_gbps": 45.0}], "ports": []})
    frames = collect(api)
    assert tuple(frames) == TABLES
    assert len(frames["summary"]) == 1
    assert frames["ports"].empty
    assert [t for t, _, _ in api.metrics_requests] == list(TABLES)


def test_int_fields_come_back_as_numbers_and_strings_stay_strings():
    # snappi serializes 64-bit integers as strings; a numeric-looking name must not be coerced.
    api = FakeApi(metrics={"ports": [{"name": "11", "location": "7;11", "frames_tx": 5}]})
    df = fetch_table(api, "ports")
    assert df["frames_tx"].tolist() == [5]
    assert pd.api.types.is_integer_dtype(df["frames_tx"])
    assert df["name"].tolist() == ["11"]


def test_non_numeric_int_field_is_a_run_failure():
    api = FakeApi(metrics={"ports": [{"name": "p", "location": "d;p", "frames_tx": 5}]})
    real = api.get_metrics

    def corrupt(request):
        response = real(request)
        row = response.collective_communications_metrics.single_collective.ports[0]
        row.serialize = lambda *_: {"frames_tx": "n/a"}  # type: ignore[method-assign]
        return response

    api.get_metrics = corrupt  # type: ignore[method-assign]
    with pytest.raises(CclRunFailed, match="metrics ports"):
        fetch_table(api, "ports")
