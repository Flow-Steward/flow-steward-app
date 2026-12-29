"""Extension output datasets uploaded as NDJSON read through every tabular path."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

import pytest

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.tabular_feed.context import TabularFeedExecutionContext
from core.application.tabular_feed.service import TabularFeedService
from core.infrastructure.tabular_feed import engine_plane

OWNER_SCOPE = {"account_id": "acct_ndjson", "project_id": "proj_ndjson", "workflow_id": "wf_ndjson"}
NDJSON = "application/x-ndjson"
ROWS = [
    {"sku": "A-1", "name": "Alpha", "qty": "3"},
    {"sku": "B-2", "name": "Beta", "qty": ""},
    {"sku": "C-3", "name": "Gamma", "qty": "7"},
]


def _execute(plane: ArtifactDatasetPlane, operation: str, payload: dict[str, Any]) -> dict:
    context = TabularFeedExecutionContext(
        account_id=OWNER_SCOPE["account_id"],
        project_id=OWNER_SCOPE["project_id"],
        workflow_id=OWNER_SCOPE["workflow_id"],
        run_id="run_ndjson",
        step_id="step_ndjson",
    )
    return TabularFeedService(plane=plane).execute(
        operation=operation, payload={"input": dict(payload)}, context=context
    )


def _extension_dataset(plane: ArtifactDatasetPlane, body: bytes) -> str:
    """Publish a dataset the way an extension output grant does (rows.json key, NDJSON body)."""
    handle, meta = plane.create_dataset_grant(
        owner_scope=dict(OWNER_SCOPE),
        run_id="run_ndjson",
        step_id="read_google_sheet",
        content_type=NDJSON,
    )
    assert meta["object_key"].endswith("/rows.json")
    plane._storage.put(meta["object_key"], body, content_type=NDJSON)
    finalized = plane.finalize_dataset_upload(handle.dataset_id, content_type=NDJSON)
    assert finalized is not None and finalized.get("upload_status") != "rejected", finalized
    return handle.dataset_id


def _ndjson(rows: list[dict[str, Any]]) -> bytes:
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def _json_array_dataset(plane: ArtifactDatasetPlane, rows: list[dict[str, Any]]) -> str:
    handle, meta = plane.create_dataset(
        owner_scope=dict(OWNER_SCOPE), run_id="run_ndjson", step_id="seed", rows=rows
    )
    assert "content_type" not in meta and meta["object_key"].endswith("/rows.json")
    return handle.dataset_id


def _ok(result: dict) -> dict:
    assert result["ok"] is True, result
    return result["result"]


def _export(plane: ArtifactDatasetPlane, dataset_handle: str, fmt: str) -> bytes:
    written = _ok(
        _execute(
            plane,
            "write",
            {"dataset_handle": dataset_handle, "format": fmt, "options": {"filename": f"o.{fmt}"}},
        )
    )
    body = plane.read_artifact_bytes(written["artifact_handle"], max_size_bytes=1 << 20)
    assert body is not None
    return body


@pytest.fixture(params=["ndjson", "json_array"])
def dataset(request) -> tuple[ArtifactDatasetPlane, str]:
    plane = ArtifactDatasetPlane()
    if request.param == "ndjson":
        # A blank line in the middle and a missing trailing newline are both valid NDJSON.
        body = _ndjson(ROWS[:2]) + b"\n" + json.dumps(ROWS[2]).encode()
        return plane, _extension_dataset(plane, body)
    return plane, _json_array_dataset(plane, ROWS)


def test_read_rows_unfiltered(dataset) -> None:
    plane, handle = dataset

    result = _ok(_execute(plane, "read_rows", {"dataset_handle": handle, "limit": 1000}))

    assert result["rows"] == ROWS
    assert result["total_matching"] == 3
    assert result["next_offset"] is None


def test_read_rows_unfiltered_pages(dataset) -> None:
    plane, handle = dataset

    result = _ok(_execute(plane, "read_rows", {"dataset_handle": handle, "offset": 1, "limit": 1}))

    assert result["rows"] == [ROWS[1]]
    assert result["total_matching"] == 3
    assert result["next_offset"] == 2


def test_read_rows_filtered(dataset) -> None:
    plane, handle = dataset

    equals = _ok(
        _execute(
            plane,
            "read_rows",
            {"dataset_handle": handle, "filter": {"column_equals": {"sku": "C-3"}}},
        )
    )
    missing = _ok(
        _execute(
            plane,
            "read_rows",
            {"dataset_handle": handle, "filter": {"missing": ["qty"]}, "columns": ["sku"]},
        )
    )

    assert equals["rows"] == [ROWS[2]]
    assert equals["total_matching"] == 1
    assert missing["rows"] == [{"sku": "B-2"}]


def test_lazyframe_path_exports_csv(dataset) -> None:
    plane, handle = dataset

    body = _export(plane, handle, "csv")

    assert list(csv.DictReader(io.StringIO(body.decode("utf-8")))) == ROWS


def test_dataframe_path_exports_json(dataset) -> None:
    plane, handle = dataset

    body = _export(plane, handle, "json")

    assert json.loads(body) == ROWS


def test_dataframe_path_concat(dataset) -> None:
    plane, handle = dataset

    result = _ok(_execute(plane, "concat", {"dataset_handles": [handle, handle]}))

    assert result["row_count"] == 6
    rows = _ok(_execute(plane, "read_rows", {"dataset_handle": result["dataset_handle"]}))
    assert rows["rows"] == ROWS + ROWS


def test_validate_reads_rows(dataset) -> None:
    plane, handle = dataset

    result = _ok(
        _execute(
            plane,
            "validate",
            {"dataset_handle": handle, "checks": {"required_columns": ["sku", "missing_col"]}},
        )
    )

    assert result["report"]["required_columns"]["sample_failures"] == ["missing_col"]


def test_empty_ndjson_dataset_reads_as_no_rows() -> None:
    plane = ArtifactDatasetPlane()
    # A body of blank lines only: the uploaded object is not empty, the dataset has no rows.
    handle = _extension_dataset(plane, b"\n\n")

    result = _ok(_execute(plane, "read_rows", {"dataset_handle": handle}))

    assert result["rows"] == []
    assert result["total_matching"] == 0
    assert _export(plane, handle, "json") in {b"[]", b"[]\n"}


@pytest.mark.parametrize(
    ("meta", "suffix"),
    [
        ({"object_key": "datasets/d/rows.json", "content_type": NDJSON}, ".jsonl"),
        (
            {"object_key": "datasets/d/rows.json", "content_type": f"{NDJSON}; charset=utf-8"},
            ".jsonl",
        ),
        ({"object_key": "datasets/d/rows.jsonl"}, ".jsonl"),
        ({"object_key": "datasets/d/rows.ndjson"}, ".jsonl"),
        ({"object_key": "datasets/d/rows.json", "encoding": "ndjson"}, ".jsonl"),
        ({"object_key": "datasets/d/rows.json"}, ".json"),
        ({"object_key": "datasets/d/rows.json", "content_type": "application/json"}, ".json"),
        ({"object_key": "datasets/d/rows.parquet", "encoding": "parquet"}, ".parquet"),
    ],
)
def test_storage_format_comes_from_metadata(meta: dict[str, Any], suffix: str) -> None:
    assert engine_plane._dataset_storage_suffix(meta) == suffix


def test_ndjson_row_reader_skips_blank_and_non_object_lines(tmp_path) -> None:
    path = tmp_path / "rows.jsonl"
    path.write_bytes(b'{"a":1}\n\n  \n[1,2]\n"text"\n{"a":2}\n')

    assert engine_plane._read_ndjson_rows(str(path)) == [{"a": 1}, {"a": 2}]
    with pytest.raises(OverflowError, match="too_many_rows"):
        engine_plane._read_ndjson_rows(str(path), max_rows=1)


def test_ndjson_row_reader_rejects_a_malformed_line(tmp_path) -> None:
    path = tmp_path / "rows.jsonl"
    path.write_bytes(b'{"a":1}\n{"a":\n')

    with pytest.raises(ValueError):
        engine_plane._read_ndjson_rows(str(path))
