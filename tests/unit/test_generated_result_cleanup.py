from datetime import UTC, datetime, timedelta

NOW = datetime(2026, 11, 28, tzinfo=UTC)
SAVED = NOW - timedelta(days=8)
FINISHED = SAVED + timedelta(hours=1)


class PreviewConnection:
    def __init__(self, jobs, references=(), opaque_replay_projects=()):
        self.jobs = jobs
        self.references = references
        self.opaque_replay_projects = opaque_replay_projects
        self.results = ()

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, sql, params):
        assert params[0] == "a" and params[1] > 0
        assert "LIMIT %s" in sql
        if "SELECT j.id" in sql:
            assert "j.account_id = scope.account_id" in sql
            assert "p.account_id = scope.account_id" in sql
            self.results = [row for account, row in self.jobs if account == params[0]]
        else:
            self.results = [
                (payload, None) for account, payload in self.references if account == params[0]
            ] + [(None, project_id) for project_id in self.opaque_replay_projects]

    def fetchall(self):
        return self.results


def _job(job_id, artifact_ids, *, status="completed", finished=FINISHED, **meta):
    return (
        job_id,
        "project",
        status,
        finished,
        False,
        {"workflow_outputs": {"artifacts": {"file": artifact_ids}}, **meta},
    )


def _metadata(artifact_id, *, job_id="done", source="http_request", account_id="a", saved=SAVED):
    return {
        "artifact_id": artifact_id,
        "owner_scope": {
            "account_id": account_id,
            "project_id": "project",
            "job_id": job_id,
            "generated_result_source": source,
        },
        "run_id": f"job:{job_id}",
        "object_key": f"artifacts/{artifact_id}/result.pdf",
        "filename": "result.pdf",
        "size_bytes": 55,
        "sha256": "a" * 64,
        "persistence_status": "available",
        "retention_class": "run_window",
        "created_at": saved.timestamp(),
    }


def _preview(jobs, metadata, references=(), opaque_replay_projects=(), **policy):
    from core.application.jobs.generated_result_cleanup import preview_generated_result_cleanup

    return preview_generated_result_cleanup(
        PreviewConnection(jobs, references, opaque_replay_projects),
        account_id="a",
        retention_days=7,
        now=NOW,
        resolve_artifact=metadata.get,
        **policy,
    )


def test_only_verified_generated_results_from_the_account_are_eligible():
    jobs = [
        (
            "a",
            _job(
                "done",
                ["artifact:generated", {"artifact_id": "input"}, "unknown", "foreign", "fresh"],
                files=[{"artifact_id": "input"}],
            ),
        ),
        ("b", _job("other", "other-result")),
    ]
    metadata = {
        "generated": _metadata("generated"),
        "input": _metadata("input"),
        "unknown": _metadata("unknown", source=None),
        "foreign": _metadata("foreign", account_id="b"),
        "other-result": _metadata("other-result", job_id="other", account_id="b"),
        "fresh": _metadata("fresh", saved=NOW - timedelta(days=2)),
    }

    preview = _preview(jobs, metadata)

    assert [row.artifact_id for row in preview.eligible] == ["generated"]
    assert preview.eligible_count == 1
    assert preview.eligible_bytes == 55
    assert {row.artifact_id: row.protection for row in preview.protected} == {
        "input": "input_or_other_reference",
        "unknown": "unverified_provenance",
    }


def test_open_approval_and_receipt_references_hold_old_output():
    jobs = [("a", _job("done", ["generated", "receipt"]))]
    metadata = {artifact_id: _metadata(artifact_id) for artifact_id in ("generated", "receipt")}
    references = [("a", {"reviewed_values": {"evidence": "artifact:receipt"}})]
    active = _job(
        "pending",
        [],
        finished=None,
        status="awaiting_approval",
        approval={"original": {"file": {"artifact_id": "generated"}}},
    )

    open_preview = _preview([*jobs, ("a", active)], metadata, references)
    assert open_preview.eligible_count == 0
    assert {row.artifact_id: row.protection for row in open_preview.protected} == {
        "generated": "open_approval",
        "receipt": "input_or_other_reference",
    }

    closed_preview = _preview([*jobs, ("b", active)], metadata, references)
    assert [row.artifact_id for row in closed_preview.eligible] == ["generated"]
    assert [row.artifact_id for row in closed_preview.protected] == ["receipt"]


def test_notice_period_and_recently_finished_run_delay_cleanup():
    jobs = [
        ("a", _job("done", ["one", "one"])),
        ("a", _job("recent", "two", finished=NOW - timedelta(hours=1))),
    ]
    metadata = {"one": _metadata("one"), "two": _metadata("two", job_id="recent")}
    scheduled_for = NOW + timedelta(hours=48)

    preview = _preview(jobs, metadata, not_before=scheduled_for)

    assert preview.eligible_count == 0
    assert [(row.artifact_id, row.eligible_at, row.protection) for row in preview.protected] == [
        ("one", scheduled_for, "notice_period"),
        ("two", NOW + timedelta(days=7) - timedelta(hours=1), "run_retention"),
    ]


def test_fresh_artifact_read_verifies_body_even_when_process_cache_is_populated():
    from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
    from core.infrastructure.extension_runtime.object_storage import InMemoryObjectStorage

    storage = InMemoryObjectStorage()
    plane = ArtifactDatasetPlane(storage=storage)
    handle, metadata = plane.create_artifact(
        owner_scope={"account_id": "a", "project_id": "p", "job_id": "j"},
        run_id="job:j",
        step_id="output",
        filename="result.txt",
        content_type="text/plain",
        body=b"result",
    )

    assert plane.get_persisted_artifact(handle.artifact_id) == metadata
    assert storage.delete(metadata["object_key"])
    assert plane.get_artifact(handle.artifact_id) is not None
    assert plane.get_persisted_artifact(handle.artifact_id) is None


def test_retained_result_source_and_scan_overflow_fail_closed(monkeypatch):
    import pytest

    from core.application.jobs import generated_result_cleanup
    from core.application.management.errors import ServiceUnavailableError

    jobs = [("a", _job("done", ["one", "two"]))]
    metadata = {artifact_id: _metadata(artifact_id) for artifact_id in ("one", "two")}
    preview = _preview(jobs, metadata, [("a", [{}, "done"])])
    assert preview.eligible_count == 0
    assert [row.protection for row in preview.protected] == ["input_or_other_reference"] * 2

    monkeypatch.setattr(generated_result_cleanup, "_MAX_OBJECT_LOOKUPS", 1)
    with pytest.raises(ServiceUnavailableError, match="supported account scan size"):
        _preview(jobs, metadata)


def test_job_progress_does_not_protect_its_own_outputs_but_another_run_can():
    owner = _job("done", "generated", public_progress_v1={"job_id": "done"})
    metadata = {"generated": _metadata("generated")}

    before_reference = _preview([("a", owner)], metadata)
    assert [row.artifact_id for row in before_reference.eligible] == ["generated"]

    consumer = _job("consumer", [], source_job_id="done")
    after_reference = _preview([("a", owner), ("a", consumer)], metadata)
    assert after_reference.eligible_count == 0
    assert [row.protection for row in after_reference.protected] == ["input_or_other_reference"]


def test_reusable_runtime_references_hold_generated_result():
    from core.application.jobs import generated_result_cleanup

    jobs = [("a", _job("done", "generated"))]
    metadata = {"generated": _metadata("generated")}
    for table, field in (
        ("registry_workflow_steps", "input_mapping_jsonb"),
        ("scheduled_jobs", "inputs"),
        ("workflow_entrypoints", "input_mapping_jsonb"),
        ("workflow_wait_events", "payload"),
        ("extension_project_state", "value_jsonb"),
    ):
        sql = generated_result_cleanup._PROTECTED_REFERENCES_SQL
        assert f"FROM {table} JOIN scope USING (account_id)" in sql
        preview = _preview(jobs, metadata, [("a", {field: "artifact:generated"})])
        assert [row.protection for row in preview.protected] == ["input_or_other_reference"]
        preview = _preview(jobs, metadata, [("b", {field: "artifact:generated"})])
        assert [row.artifact_id for row in preview.eligible] == ["generated"]


def test_unreadable_replay_snapshot_holds_other_jobs_in_same_project():
    owner = _job("done", "generated")
    metadata = {"generated": _metadata("generated")}
    replay = _job("retryable", [], replay_snapshot={"artifact_id": "archived"})

    preview = _preview([("a", owner), ("a", replay)], metadata)
    assert [row.protection for row in preview.protected] == ["unverified_replay_reference"]

    preview = _preview([("a", owner), ("a", (replay[0], "different", *replay[2:]))], metadata)
    assert [row.artifact_id for row in preview.eligible] == ["generated"]


def test_opaque_external_replay_holds_matching_project_or_account():
    owner = _job("done", "generated")
    metadata = {"generated": _metadata("generated")}
    for scope in ("project", ""):
        preview = _preview([("a", owner)], metadata, opaque_replay_projects=(scope,))
        assert [row.protection for row in preview.protected] == ["unverified_replay_reference"]

    preview = _preview([("a", owner)], metadata, opaque_replay_projects=("unrelated",))
    assert [row.artifact_id for row in preview.eligible] == ["generated"]


def test_verified_replay_snapshot_protects_only_referenced_result(monkeypatch):
    from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
    from core.application.jobs.job_invocation_artifacts import capture_replay_snapshot
    from core.infrastructure.extension_runtime.object_storage import InMemoryObjectStorage
    from core.infrastructure.security import secret_codec

    monkeypatch.setattr(secret_codec, "runtime_env", {"ENCRYPTION_KEY": "cleanup-test-key"})
    plane = ArtifactDatasetPlane(storage=InMemoryObjectStorage())
    inputs = {"document": {"artifact_id": "used"}}
    snapshot = {
        "workflow_id": "workflow",
        "inputs": inputs,
        "files": [],
        "test_mode": False,
        "input_contract": "direct_inputs",
        "task_envelope": {"inputs": inputs, "files": []},
        "_workflow_secret_ref_fingerprints": [],
    }
    pointer = capture_replay_snapshot(
        artifact_plane=plane, project_id="project", job_id="retryable", snapshot=snapshot
    )
    jobs = [
        ("a", _job("done", ["used", "unrelated"])),
        ("a", _job("retryable", [], replay_snapshot=pointer)),
    ]
    metadata = {name: _metadata(name) for name in ("used", "unrelated")}

    preview = _preview(jobs, metadata, artifact_plane=plane)

    assert [row.artifact_id for row in preview.eligible] == ["unrelated"]
    assert [(row.artifact_id, row.protection) for row in preview.protected] == [
        ("used", "input_or_other_reference")
    ]
