"""An open job stream ends when its session or its project access does (CWE-613).

The job WebSocket checked the session and the project membership once, before
accepting, and then streamed logs, events and messages until the job finished.
A stream opened before a logout, a revoked or expired session, a disabled user
or a removed membership kept receiving new data.
"""

from __future__ import annotations

from collections.abc import Callable
from threading import get_ident
from typing import Any, ClassVar

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from core.entrypoints.ws import jobs as ws_jobs


class _Store:
    def __init__(self, polls_until_done: int = 1_000) -> None:
        self.log_reads = 0
        self.job_reads = 0
        self.polls_until_done = polls_until_done

    def get_job(self, job_id: str) -> dict[str, Any]:
        self.job_reads += 1
        status = "completed" if self.job_reads > self.polls_until_done else "running"
        return {"id": job_id, "project_id": "project-1", "status": status}

    def get_job_stream_state(self, job_id: str) -> dict[str, Any]:
        self.stream_job = self.get_job(job_id)
        meta = self.stream_job.get("meta") or {}
        snapshot = (meta.get("public_progress_v1") or {}).get("snapshot") or {}
        return {
            "project_id": self.stream_job["project_id"],
            "status": self.stream_job["status"],
            "state_approval_id": meta.get("state_approval_id"),
            "projected_approval_id": (snapshot.get("approval") or {}).get("approval_id"),
            "approval_history_size": len(meta.get("approvals") or []),
        }

    def get_job_stream_runtime(self, _job_id: str) -> dict[str, Any]:
        return self.stream_job

    def get_job_stream_approval_history(self, _job_id: str) -> list[dict[str, Any]]:
        return (self.stream_job.get("meta") or {}).get("approvals") or []

    def get_project(self, project_id: str) -> dict[str, Any]:
        return {"id": project_id, "account_id": "acc_default"}

    def get_logs(self, job_id: str, since_id: str = "") -> list:
        self.log_reads += 1
        return []

    def get_events(self, job_id: str, since_id: str = "") -> list:
        return []

    def get_agent_messages(self, job_id: str, since_id: str = "") -> list:
        return []

    def get_job_usage_summary(self, job_id: str) -> dict:
        return {}


def _client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sessions: list[Any],
    access: list[bool],
    store: _Store,
    approval_payload: Callable[[dict], dict | None] = lambda _job: None,
    runtime_payload: Callable[[dict, Any], dict] = lambda _job, _bl: {},
    auth_threads: list[int] | None = None,
) -> TestClient:
    """A stream whose session lookups and access checks answer in turn."""

    async def _authenticate(_websocket: Any) -> dict[str, Any]:
        if auth_threads is not None:
            auth_threads.append(get_ident())
        answer = sessions.pop(0) if len(sessions) > 1 else sessions[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _denied(_bl: Any, _principal: Any, _job: dict[str, Any]) -> bool:
        return not (access.pop(0) if len(access) > 1 else access[0])

    async def _no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(ws_jobs, "REVALIDATE_SECONDS", 0.0)
    monkeypatch.setattr(ws_jobs, "_project_access_denied", _denied)
    monkeypatch.setattr(ws_jobs.asyncio, "sleep", _no_wait)
    app = FastAPI()
    app.include_router(
        ws_jobs.create_jobs_websocket_router(
            ws_authenticate=_authenticate,
            get_logger_only=lambda: store,
            serialize_log_row=lambda row, _job_id: row,
            serialize_event_row=lambda row: row,
            serialize_agent_message_row=lambda row: row,
            ws_terminal={"completed", "failed"},
            ws_get_approval_payload=approval_payload,
            approval_fallback_payload=lambda _job: {},
            build_runtime_payload=runtime_payload,
            logger=type("L", (), {"warning": staticmethod(lambda *a, **k: None)})(),
        )
    )
    return TestClient(app)


def _close_code(client: TestClient) -> int:
    with (
        client.websocket_connect("/ws/jobs/job-1") as websocket,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        while True:
            websocket.receive_json()
    return closed.value.code


def test_a_revoked_session_closes_the_open_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store()
    user = {"user_id": "u1", "account_id": "acc_default"}
    client = _client(
        monkeypatch,
        sessions=[user, PermissionError("Invalid or expired session")],
        access=[True],
        store=store,
    )

    assert _close_code(client) == 4401


def test_a_removed_membership_closes_the_open_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store()
    user = {"user_id": "u1", "account_id": "acc_default"}
    client = _client(monkeypatch, sessions=[user], access=[True, False], store=store)

    assert _close_code(client) == 4403


def test_a_live_session_keeps_its_stream_to_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store(polls_until_done=4)
    user = {"user_id": "u1", "account_id": "acc_default"}
    client = _client(monkeypatch, sessions=[user], access=[True], store=store)

    frames = []
    with client.websocket_connect("/ws/jobs/job-1") as websocket:
        while not frames or frames[-1]["type"] != "done":
            frames.append(websocket.receive_json())
    # Checked again on every poll here (REVALIDATE_SECONDS = 0) and still open.
    assert store.log_reads >= 3
    assert frames[-1] == {"type": "done", "data": {"status": "completed"}}


def test_access_is_checked_before_the_stream_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _Store()
    user = {"user_id": "u1", "account_id": "acc_default"}
    client = _client(monkeypatch, sessions=[user], access=[False], store=store)

    with (
        pytest.raises(WebSocketDisconnect) as refused,
        client.websocket_connect("/ws/jobs/job-1") as websocket,
    ):
        websocket.receive_json()
    assert refused.value.code == 4403
    assert store.log_reads == 0


def test_approval_history_frame_omits_private_retry_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public_entry = {
        "approval_id": "gate-42",
        "stage": "Release review",
        "question": "Retry this publication?",
        "approved": False,
        "action": "reject",
        "comment": "Retry the same publication after checking the destination.",
        "actor": "release-operator",
        "actor_type": "user",
        "timestamp": "2026-10-18T19:00:00+00:00",
        "retry_ordinal": 1,
    }
    private_context = {
        "external_effect_resolution_ref": {
            "command_id": "private-command",
            "effect_id": "private-effect",
            "fenced_version": 4,
            "approval_id": "gate-42",
        },
        "source_ref": {"step_execution_id": "private-execution"},
        "claim_version": 3,
        "pinned_definition": {"digest": "private-definition-pin"},
    }
    stored_entry = {**public_entry, **private_context}

    class HistoryStore(_Store):
        def get_job(self, job_id: str) -> dict[str, Any]:
            return {**super().get_job(job_id), "meta": {"approvals": [stored_entry]}}

    store = HistoryStore(polls_until_done=2)
    user = {"user_id": "u1", "account_id": "acc_default"}
    client = _client(monkeypatch, sessions=[user], access=[True], store=store)

    frames = []
    with client.websocket_connect("/ws/jobs/job-1") as websocket:
        for _ in range(20):
            frames.append(websocket.receive_json())
            if frames[-1]["type"] == "done":
                break

    history_frames = [frame for frame in frames if frame["type"] == "approval_history"]
    assert history_frames == [{"type": "approval_history", "data": [public_entry]}]
    assert frames[-1] == {"type": "done", "data": {"status": "completed"}}
    assert stored_entry == {**public_entry, **private_context}


def test_job_stream_reads_approval_details_only_for_new_gates_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class ApprovalStore(_Store):
        def get_job(self, job_id: str) -> dict[str, Any]:
            self.job_reads += 1
            status, gate_meta = schedule[min(self.job_reads - 1, len(schedule) - 1)]
            return {"id": job_id, "project_id": "project-1", "status": status, "meta": gate_meta}

    first = {"state_approval_id": "gate-1"}
    second = {
        "public_progress_v1": {
            "snapshot": {
                "status": "awaiting_approval",
                "approval": {"approval_id": "gate-2"},
            }
        }
    }
    schedule = [
        ("awaiting_approval", first),
        ("awaiting_approval", first),
        ("awaiting_approval", first),
        ("awaiting_approval", second),
        ("awaiting_approval", second),
        ("running", {}),
        ("awaiting_approval", second),
        ("completed", {}),
    ]
    auth_threads: list[int] = []
    approval_reads: list[tuple[str, int]] = []
    waiting_runtime_reads: list[int] = []

    def approval_payload(job: dict) -> dict:
        gate = "gate-1" if job["meta"] == first else "gate-2"
        approval_reads.append((gate, get_ident()))
        return {"approval_id": gate, "message": "Review the report"}

    def runtime_payload(job: dict, _store: Any) -> dict:
        if job["status"] == "awaiting_approval":
            waiting_runtime_reads.append(get_ident())
        return {"status": job["status"]}

    client = _client(
        monkeypatch,
        sessions=[{"user_id": "u1", "account_id": "acc_default"}],
        access=[True],
        store=ApprovalStore(),
        approval_payload=approval_payload,
        runtime_payload=runtime_payload,
        auth_threads=auth_threads,
    )
    frames = []
    with client.websocket_connect("/ws/jobs/job-1") as websocket:
        for _ in range(30):
            frames.append(websocket.receive_json())
            if frames[-1]["type"] == "done":
                break

    assert [frame["data"]["approval_id"] for frame in frames if frame["type"] == "approval"] == [
        "gate-1",
        "gate-2",
        "gate-2",
    ]
    assert [gate for gate, _thread_id in approval_reads] == ["gate-1", "gate-2", "gate-2"]
    assert len(waiting_runtime_reads) == 3
    assert not set(auth_threads).intersection([thread_id for _gate, thread_id in approval_reads])
    assert not set(auth_threads).intersection(waiting_runtime_reads)
    assert frames[-1] == {"type": "done", "data": {"status": "completed"}}


def test_unchanged_approval_polls_do_not_read_the_full_job(monkeypatch: pytest.MonkeyPatch) -> None:
    class LargeApprovalStore(_Store):
        def __init__(self) -> None:
            super().__init__()
            self.polls = 0
            self.large_state = "x" * (2 * 1024 * 1024)

        def get_job_stream_state(self, job_id: str) -> dict[str, Any]:
            self.polls += 1
            status = "completed" if self.polls == 5 else "awaiting_approval"
            return {
                "id": job_id,
                "project_id": "project-1",
                "status": status,
                "state_approval_id": "review-1",
                "approval_history_size": 0,
            }

        def get_job_stream_runtime(self, job_id: str) -> dict[str, Any]:
            status = "completed" if self.polls == 5 else "awaiting_approval"
            return {"id": job_id, "project_id": "project-1", "status": status}

        def get_job(self, job_id: str) -> dict[str, Any]:
            self.job_reads += 1
            # Let the old implementation reach the same terminal frame.
            status = "completed" if self.job_reads == 5 else "awaiting_approval"
            return {
                "id": job_id,
                "project_id": "project-1",
                "status": status,
                "meta": {"state_approval_id": "review-1", "report": self.large_state},
            }

    store = LargeApprovalStore()
    client = _client(
        monkeypatch,
        sessions=[{"user_id": "u1"}],
        access=[True],
        store=store,
        approval_payload=lambda _job: {"approval_id": "review-1"},
    )
    frames = []
    with client.websocket_connect("/ws/jobs/job-1") as websocket:
        while not frames or frames[-1]["type"] != "done":
            frames.append(websocket.receive_json())

    assert store.job_reads == 0
    assert store.polls == 5
    assert [frame["data"] for frame in frames if frame["type"] == "approval"] == [
        {"approval_id": "review-1"}
    ]


@pytest.mark.parametrize("marked_by", ["logs", "runtime", "approval", "progress", "history"])
def test_a_run_that_becomes_restricted_sends_nothing_it_read_since(
    monkeypatch: pytest.MonkeyPatch, marked_by: str
) -> None:
    """The run may be marked between any two reads of one poll (ADR 0086 §4), and the row of a
    poll does not name its run: the mark is asked for by the id of the stream."""
    secret = "PRIVATE-SUPPLIER"

    class MarkedStore(_Store):
        marked = False
        reached: ClassVar[list[str]] = []

        def read(self, what: str) -> str:
            self.reached.append(what)
            self.marked = self.marked or what == marked_by
            return secret if self.marked else "open"

        def restricted_job_ids(self, ids: list[str]) -> frozenset[str]:
            return frozenset(ids) if self.marked else frozenset()

        def get_job(self, job_id: str) -> dict[str, Any]:
            self.job_reads += 1
            status = "failed" if self.job_reads > 3 else "awaiting_approval"
            meta = {"state_approval_id": "gate-1", "approvals": [{"comment": "x"}]}
            return {"id": job_id, "project_id": "project-1", "status": status, "meta": meta}

        def get_logs(self, job_id: str, since_id: str = "") -> list:
            return [{"id": "1", "message": self.read("logs")}]

        def get_job_stream_runtime(self, job_id: str) -> dict[str, Any]:
            return {**self.stream_job, "error": self.read("runtime")}

        def get_job_stream_approval_history(self, _job_id: str) -> list[dict[str, Any]]:
            return [{"comment": self.read("history")}]

    MarkedStore.reached.clear()
    store = MarkedStore()
    monkeypatch.setattr(ws_jobs, "serialize_approval_history_entry", dict)
    client = _client(
        monkeypatch,
        sessions=[{"user_id": "u1", "role": "operator", "account_id": "acc_default"}],
        access=[True],
        store=store,
        approval_payload=lambda _job: {"message": store.read("approval")},
        runtime_payload=lambda _job, _bl: {"output": store.read("progress")},
    )
    frames = []
    with client.websocket_connect("/ws/jobs/job-1") as websocket:
        while not frames or frames[-1]["type"] != "done":
            frames.append(websocket.receive_json())

    assert marked_by in store.reached
    assert secret not in str(frames)
    ended = [frame["data"] for frame in frames if frame["type"] == "status"][-1]
    assert ended == {"status": "failed", "error": ws_jobs.FAILED_MESSAGE}
