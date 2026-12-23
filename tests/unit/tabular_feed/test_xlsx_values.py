"""What a cell of an Excel file becomes in the rows a workflow reads."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any

import openpyxl
import polars as pl
import pytest

from core.infrastructure.tabular_feed.engine_plane import _df_rows
from core.infrastructure.tabular_feed.readers import _dataframe_from_artifact_path


def _read(tmp_path, rows: list[list[Any]]) -> list[dict[str, Any]]:
    workbook = openpyxl.Workbook()
    for row in rows:
        workbook.active.append(row)
    path = tmp_path / "tools.xlsx"
    workbook.save(path)
    frame, _info = _dataframe_from_artifact_path(str(path), {"filename": path.name}, {})
    found = _df_rows(frame)
    json.dumps(found)
    return found


def test_a_price_list_keeps_every_value(tmp_path) -> None:
    head = ["Code", "Price", "Deposit", "From"]
    rows = [["00071", 12.35, 50, date(2027, 1, 1)], ["00072", 0.95, 60, date(2027, 2, 21)]]

    assert _read(tmp_path, [head, *rows]) == [
        {"Code": "00071", "Price": 12.35, "Deposit": 50, "From": "2027-01-01"},
        {"Code": "00072", "Price": 0.95, "Deposit": 60, "From": "2027-02-21"},
    ]


def test_a_column_of_dates_may_have_empty_cells_and_text(tmp_path) -> None:
    rows = [["From", "Name"], [date(2027, 1, 1), "a"], [None, "b"], ["on request", "c"]]

    assert [row["From"] for row in _read(tmp_path, rows)] == ["2027-01-01", "", "on request"]


@pytest.mark.parametrize(
    ("cell", "text"),
    [
        (datetime(2027, 1, 31, 10, 30), "2027-01-31T10:30:00"),
        (time(9, 5), "09:05:00"),
        (timedelta(hours=26), "1 day, 2:00:00"),
    ],
)
def test_a_time_is_text_too(tmp_path, cell: Any, text: str) -> None:
    assert _read(tmp_path, [["At"], [cell]]) == [{"At": text}]


def test_dates_of_a_typed_file_can_be_written_as_json() -> None:
    frame = pl.DataFrame({"day": [date(2027, 1, 31)], "at": [datetime(2027, 1, 31, 10, 30)]})

    assert _df_rows(frame) == [{"day": "2027-01-31", "at": "2027-01-31T10:30:00"}]


def test_a_read_can_name_the_row_of_the_sheet(tmp_path) -> None:
    """An empty row is left out, so the place in the list is not the row."""
    path = tmp_path / "gaps.xlsx"
    workbook = openpyxl.Workbook()
    for row in [["Price list"], ["Code"], ["a"], [None], ["b"]]:
        workbook.active.append(row)
    workbook.save(path)
    options = {"header_row": 2, "row_numbers": True}
    frame, _info = _dataframe_from_artifact_path(str(path), {"filename": path.name}, options)

    assert _df_rows(frame) == [{"Code": "a", "_row": 3}, {"Code": "b", "_row": 5}]
