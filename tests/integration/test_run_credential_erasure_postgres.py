"""A credential supplied with a run does not outlive it, on real PostgreSQL (ADR 0083).

The run is submitted for real; its checkpoint is written by the real saver. After
the erasure pass every text, JSON and binary column of the database is searched for
the value, so a copy nobody thought of fails the test too.
"""

from __future__ import annotations

import json

import pytest

from core.application.auth.secrets import decrypt_secret, encrypt_secret
from core.application.jobs.invoke_child_link_repository import link_child_in_transaction
from core.application.jobs.job_invocation_artifacts import (
    JobReplaySnapshotError,
    load_replay_snapshot,
)
from core.application.jobs.run_credential_erasure import erase_finished_run_credentials
from core.infrastructure.security.secret_reference import SecretReference
from tests.integration.test_secret_catalog_worker_path_postgres import (
    _http_step,
    create_database,  # noqa: F401 - the fixture ``stand`` builds on
    stand,  # noqa: F401 - the shared worker-path fixture
)

pytestmark = pytest.mark.integration


class _Artifacts:
    """Artifact storage that remembers what was deleted and can be unavailable."""

    def __init__(self) -> None:
        self.deleted: list[str] = []
        self.available = True

    def delete_artifact(self, artifact_id: str) -> bool:
        if not self.available:
            raise OSError("storage is down")
        self.deleted.append(artifact_id)
        return True

    def get_artifact(self, _artifact_id: str) -> None:
        return None


def _save(stand, workflow_id: str, *, maps_credential: bool) -> None:  # noqa: F811
    step = _http_step()
    if maps_credential:
        # The pin reads only the mapping; the step itself is not executed here.
        step["connection_binding_jsonb"] = {"secret_inputs": {"user_token": "api_key"}}
    stand.save(workflow_id, step=step)


def _start(stand, workflow_id: str, value: str, **kwargs) -> tuple[str, str]:  # noqa: F811
    ciphertext = encrypt_secret(value)
    reference = SecretReference(name="api_key", ciphertext=ciphertext).to_wire()
    job_id = stand.enqueue(workflow_id, {"api_key": reference}, **kwargs)
    _checkpoint(stand, job_id, {"inputs": {"api_key": reference}, "kept": "other data"})
    with stand.conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET meta = meta || %s::jsonb WHERE id = %s",
            (json.dumps({"replay_snapshot": {"artifact_id": f"art_{job_id}"}}), job_id),
        )
    return job_id, ciphertext


def _checkpoint(stand, job_id: str, state: dict) -> None:  # noqa: F811
    from langgraph.checkpoint.base import empty_checkpoint
    from langgraph.checkpoint.postgres import PostgresSaver

    thread_id = _one(stand, "SELECT thread_id FROM jobs WHERE id = %s", job_id)
    saver = PostgresSaver(_dict_connection(stand))
    config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"state": state, "scalar": json.dumps(state)}
    checkpoint["channel_versions"] = {"state": "1", "scalar": "1"}
    saved = saver.put(config, checkpoint, {"source": "loop"}, {"state": "1", "scalar": "1"})
    saver.put_writes(saved, [("state", state)], "task")


def _dict_connection(stand):  # noqa: F811
    import psycopg
    from psycopg.rows import dict_row

    return psycopg.connect(stand.registry.dsn, autocommit=True, row_factory=dict_row)


def _one(stand, sql: str, *params):  # noqa: F811
    with stand.conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def _finish(stand, job_id: str, status: str = "completed", minutes: int = 10) -> None:  # noqa: F811
    with stand.conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET status = %s, finished_at = now() - %s * interval '1 minute' "
            "WHERE id = %s",
            (status, minutes, job_id),
        )


def _columns_holding(stand, ciphertext: str) -> set[str]:  # noqa: F811
    """Every column of the database where the value can still be found."""
    found: set[str] = set()
    with stand.conn.cursor() as cur:
        cur.execute(
            """SELECT c.table_name, c.column_name, c.data_type
                 FROM information_schema.columns c
                 JOIN information_schema.tables t USING (table_schema, table_name)
                WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
                  AND c.data_type IN ('text', 'json', 'jsonb', 'bytea', 'character varying')"""
        )
        for table, column, kind in cur.fetchall():
            target = f'"{column}"' if kind == "bytea" else f'"{column}"::text'
            needle = ciphertext.encode() if kind == "bytea" else ciphertext
            cast = "bytea" if kind == "bytea" else "text"
            cur.execute(
                f'SELECT count(*) FROM "{table}" WHERE position(%s::{cast} IN {target}) > 0',
                (needle,),
            )
            if cur.fetchone()[0]:
                found.add(f"{table}.{column}")
        cur.execute("SELECT job_id::text, encrypted_envelope FROM job_dispatch_outbox")
        for _job_id, envelope in cur.fetchall():
            if ciphertext in decrypt_secret(envelope):
                found.add("job_dispatch_outbox.encrypted_envelope")
    return found


def _erase(stand, artifacts=None) -> dict:  # noqa: F811
    return erase_finished_run_credentials(stand.store, artifact_plane=artifacts or _Artifacts())


def test_the_value_is_gone_everywhere_once_the_run_has_ended(stand) -> None:  # noqa: F811
    _save(stand, "wf_run_key", maps_credential=True)
    job_id, ciphertext = _start(stand, "wf_run_key", "token-anna")
    other_id, other = _start(stand, "wf_run_key", "token-boris")
    assert "job_dispatch_outbox.encrypted_envelope" in _columns_holding(stand, ciphertext)
    assert {"checkpoint_blobs.blob", "checkpoint_writes.blob"} <= _columns_holding(
        stand, ciphertext
    )
    artifacts = _Artifacts()
    assert _erase(stand, artifacts) == {"erased": 0, "failed": 0}  # both still run

    _finish(stand, job_id)
    assert _erase(stand, artifacts) == {"erased": 1, "failed": 0}

    assert _columns_holding(stand, ciphertext) == set()
    assert artifacts.deleted == [f"art_{job_id}"]
    # The checkpoint is still readable, and the other run still has its own value.
    thread_id = _one(stand, "SELECT thread_id FROM jobs WHERE id = %s", job_id)
    from langgraph.checkpoint.postgres import PostgresSaver

    restored = PostgresSaver(_dict_connection(stand)).get_tuple(
        {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    )
    assert restored.checkpoint["channel_values"]["state"]["kept"] == "other data"
    assert _columns_holding(stand, other)
    assert _one(stand, "SELECT status FROM jobs WHERE id = %s", other_id) != "completed"
    # A restart explains itself instead of running with another account's credential.
    pointer = _one(stand, "SELECT meta->'replay_snapshot' FROM jobs WHERE id = %s", job_id)
    with pytest.raises(JobReplaySnapshotError, match="supply the credential again") as refused:
        load_replay_snapshot(
            artifact_plane=None, pointer=pointer, project_id=stand.project_id, job_id=job_id
        )
    assert refused.value.code == "job.run_credential_erased"
    assert _erase(stand, artifacts) == {"erased": 0, "failed": 0}


def test_other_runs_keep_their_value_and_their_restart(stand) -> None:  # noqa: F811
    _save(stand, "wf_plain", maps_credential=False)
    job_id, ciphertext = _start(stand, "wf_plain", "token-anna")
    before = _columns_holding(stand, ciphertext)
    _finish(stand, job_id)

    assert _erase(stand) == {"erased": 0, "failed": 0}
    assert _columns_holding(stand, ciphertext) == before


@pytest.mark.parametrize(
    ("status", "minutes"), [("completed", 1), ("retryable_interrupted_step", 60), ("stuck", 60)]
)
def test_a_run_that_may_still_continue_keeps_its_value(stand, status, minutes) -> None:  # noqa: F811
    _save(stand, "wf_run_key", maps_credential=True)
    job_id, _ciphertext = _start(stand, "wf_run_key", "token-anna")
    _finish(stand, job_id, status=status, minutes=minutes)

    assert _erase(stand) == {"erased": 0, "failed": 0}


def test_a_parent_waits_for_its_child_and_loses_its_copy_too(stand) -> None:  # noqa: F811
    _save(stand, "wf_parent", maps_credential=False)
    _save(stand, "wf_child", maps_credential=True)
    parent, parent_value = _start(stand, "wf_parent", "token-anna")
    child, child_value = _start(stand, "wf_child", "token-anna")
    link_child_in_transaction(
        stand.conn, parent_job_id=parent, child_job_id=child, entry={"invocation_key": "k"}
    )
    _finish(stand, parent)
    assert _erase(stand) == {"erased": 0, "failed": 0}

    _finish(stand, child)
    assert _erase(stand)["erased"] == 1  # the child first: its authority came from the parent
    assert _erase(stand)["erased"] == 1
    assert _columns_holding(stand, parent_value) == set()
    assert _columns_holding(stand, child_value) == set()
    assert _erase(stand) == {"erased": 0, "failed": 0}


def test_a_child_that_only_received_the_value_is_erased_after_its_parent(stand) -> None:  # noqa: F811
    _save(stand, "wf_parent", maps_credential=True)
    _save(stand, "wf_child", maps_credential=False)
    parent, _value = _start(stand, "wf_parent", "token-anna")
    child, child_value = _start(stand, "wf_child", "token-anna")
    link_child_in_transaction(
        stand.conn, parent_job_id=parent, child_job_id=child, entry={"invocation_key": "k"}
    )
    _finish(stand, parent)
    _finish(stand, child)

    assert _erase(stand)["erased"] == 1
    assert _erase(stand)["erased"] == 1
    assert _columns_holding(stand, child_value) == set()


def test_a_storage_failure_changes_nothing_and_is_tried_again(stand) -> None:  # noqa: F811
    _save(stand, "wf_run_key", maps_credential=True)
    job_id, ciphertext = _start(stand, "wf_run_key", "token-anna")
    before = _columns_holding(stand, ciphertext)
    _finish(stand, job_id)
    artifacts = _Artifacts()
    artifacts.available = False

    assert _erase(stand, artifacts) == {"erased": 0, "failed": 1}
    assert _columns_holding(stand, ciphertext) == before

    artifacts.available = True
    assert _erase(stand, artifacts) == {"erased": 1, "failed": 0}
    assert _columns_holding(stand, ciphertext) == set()
