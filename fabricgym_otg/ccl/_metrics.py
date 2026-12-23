"""Collect the OTG collective-communications metrics tables, page by page."""

from __future__ import annotations

from typing import Any, Literal, get_args

import pandas as pd

from fabricgym_otg.ccl._session import CclRunFailed

MetricTable = Literal["summary", "iteration", "flows", "qpairs", "ports"]
TABLES: tuple[MetricTable, ...] = get_args(MetricTable)


def _request(api: Any, table: MetricTable, start: int, count: int) -> Any:
    request = api.metrics_request()
    request.choice = "collective_communications"
    single = request.collective_communications.single_collective
    single.choice = table
    getattr(single, table).column_names = []  # empty means every column
    request.pagination.start = start
    request.pagination.count = count
    return request


def fetch_table(api: Any, table: MetricTable, *, page_size: int = 1000) -> pd.DataFrame:
    """Return every row of one metrics table; columns are the OTG field names."""
    rows: list[dict[str, Any]] = []
    int_fields: set[str] = set()
    start = 0
    try:
        while True:
            response = api.get_metrics(_request(api, table, start, page_size))
            page = getattr(response.collective_communications_metrics.single_collective, table)
            batch = [metric.serialize(metric.DICT) for metric in page]
            if not batch:
                break
            if not int_fields:
                int_fields = {n for n, d in page[0]._TYPES.items() if d["type"] is int}
            rows.extend(batch)
            start += len(batch)
            total = response.pagination.total_rows
            if total:
                if start >= total:
                    break
            elif len(batch) < page_size:
                # Total unknown (unset, or 0 beside rows: the wire default): a
                # short page is the last one. Also ends a server that ignores
                # ``start`` and resends the same short page.
                break
    except Exception as exc:
        raise CclRunFailed([f"metrics {table}: {exc}"]) from exc
    frame = pd.DataFrame(rows)
    # snappi serializes 64-bit integers as strings; restore the numbers so sums
    # and sorts behave. Only int-typed fields: a string field may look numeric.
    try:
        for column in int_fields & set(frame.columns):
            frame[column] = pd.to_numeric(frame[column])
    except ValueError as exc:
        raise CclRunFailed([f"metrics {table}: {exc}"]) from exc
    return frame


def collect(api: Any, *, page_size: int = 1000) -> dict[MetricTable, pd.DataFrame]:
    """Fetch every table in ``TABLES``."""
    return {table: fetch_table(api, table, page_size=page_size) for table in TABLES}
