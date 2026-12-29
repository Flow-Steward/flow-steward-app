"""Job WebSocket stream endpoint extracted from serve.py."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from core.application.jobs.public_approval_serializer import serialize_approval_history_entry
from core.application.knowledge_base.restricted_run import FAILED_MESSAGE, is_hidden
from core.application.management.errors import ServiceForbiddenError
from core.application.management.guards import require_project_access
from core.application.management.scope import scope_from_principal

_MESSAGE_ACCESS_DENIED = "Access denied"

_SEND_AFTER_CLOSE_FRAGMENT = 'Cannot call "send" once a close message has been sent.'

# How often an open stream checks again that its session is live and still has
# access to the job's project. Logout, revocation, expiry, a disabled user or a
# removed membership end the stream within this time.
REVALIDATE_SECONDS = 10.0


def _project_access_denied(bl: Any, principal: Any, job: dict[str, Any]) -> bool:
    """Whether ``principal`` may not read ``job``'s project."""
    if not isinstance(principal, dict):
        return False
    project_id = str(job.get("project_id") or "").strip()
    if not project_id:
        return True
    project = bl.get_project(project_id) if hasattr(bl, "get_project") else None
    if not project:
        return True
    try:
        require_project_access(scope_from_principal(principal, project_id=project_id), project)
    except ServiceForbiddenError:
        return True
    return False


def _hidden(bl: Any, principal: Any, job: dict[str, Any], job_id: str) -> bool:
    """Whether ``principal`` sees only the state of ``job`` (a restricted run). The row of a
    stream poll does not carry the id of its run."""
    project_id = str(job.get("project_id") or "").strip()
    scope = scope_from_principal(
        principal if isinstance(principal, dict) else None, project_id=project_id
    )
    return is_hidden(bl, scope, job_id)


async def _send_frame(websocket: WebSocket, payload: dict[str, Any]) -> bool:
    """Send one frame unless the client has already closed the socket."""
    try:
        await websocket.send_json(payload)
        return True
    except WebSocketDisconnect:
        return False
    except RuntimeError as exc:
        if _SEND_AFTER_CLOSE_FRAGMENT in str(exc):
            return False
        raise


def _status_frame_data(
    job: dict[str, Any], status: str, ws_terminal: set[str], hidden: bool
) -> dict[str, Any]:
    status_data: dict[str, Any] = {"status": status}
    if status in ws_terminal and job.get("error"):
        status_data["error"] = FAILED_MESSAGE if hidden else job["error"]
    return status_data


def _approval_gate_version(state: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    """The resume revision and step also distinguish older gates without an ID."""
    return (
        str(state.get("state_approval_id") or ""),
        str(state.get("wait_approval_id") or ""),
        str(state.get("projected_approval_id") or ""),
        str(state.get("resume_revision") or ""),
        str(state.get("current_step_id") or ""),
    )


def create_jobs_websocket_router(
    *,
    ws_authenticate: Callable[..., Any],
    get_logger_only: Callable[[], Any],
    serialize_log_row: Callable[[dict, Any], dict],
    serialize_event_row: Callable[[dict], dict],
    serialize_agent_message_row: Callable[[dict], dict],
    ws_terminal: set[str],
    ws_get_approval_payload: Callable[[dict], dict | None],
    approval_fallback_payload: Callable[[dict], dict],
    build_runtime_payload: Callable[[dict, Any], dict],
    logger: Any,
) -> APIRouter:
    router = APIRouter(tags=["ws-jobs"])

    def read_job(job_id: str) -> tuple[Any, dict | None]:
        store = get_logger_only()
        return store, store.get_job_stream_state(job_id) if store else None

    def read_approval(job: dict) -> dict:
        return ws_get_approval_payload(job) or approval_fallback_payload(job)

    @router.websocket("/ws/jobs/{job_id}")
    async def job_websocket(websocket: WebSocket, job_id: str):
        """WebSocket endpoint for live job updates."""
        try:
            principal = await ws_authenticate(websocket)
        except PermissionError as exc:
            await websocket.close(code=4401, reason=str(exc))
            return

        bl, job = await run_in_threadpool(read_job, job_id)
        if not bl:
            await websocket.close(code=1011, reason="Database not configured")
            return
        if not job:
            await websocket.close(code=4404, reason="Job not found")
            return
        if await run_in_threadpool(_project_access_denied, bl, principal, job):
            await websocket.close(code=4403, reason=_MESSAGE_ACCESS_DENIED)
            return

        await websocket.accept()
        last_authorized = time.monotonic()

        last_log_id = ""
        last_event_id = ""
        last_message_id = ""
        last_status = None
        last_usage_key = None
        last_hist_size = -1
        last_runtime_key = None
        last_approval_key = None
        first_poll = True

        try:
            while True:
                if not first_poll:
                    bl, job = await run_in_threadpool(read_job, job_id)
                    if not job:
                        break
                if time.monotonic() - last_authorized >= REVALIDATE_SECONDS:
                    # The session and the membership are checked again, not
                    # remembered from the moment the stream opened.
                    try:
                        principal = await ws_authenticate(websocket)
                    except PermissionError as exc:
                        await websocket.close(code=4401, reason=str(exc))
                        return
                    if await run_in_threadpool(_project_access_denied, bl, principal, job):
                        await websocket.close(code=4403, reason=_MESSAGE_ACCESS_DENIED)
                        return
                    last_authorized = time.monotonic()

                status = str(job.get("status") or "unknown")
                if first_poll and status in ws_terminal:
                    terminal_job = await run_in_threadpool(bl.get_job_stream_runtime, job_id)
                    hidden = await run_in_threadpool(_hidden, bl, principal, job, job_id)
                    status_data = _status_frame_data(
                        terminal_job or {}, status, ws_terminal, hidden
                    )
                    last_status = status
                    if not await _send_frame(websocket, {"type": "status", "data": status_data}):
                        return
                    await _send_frame(websocket, {"type": "done", "data": {"status": status}})
                    break

                new_logs = await run_in_threadpool(bl.get_logs, job_id, since_id=last_log_id)
                new_events = await run_in_threadpool(bl.get_events, job_id, since_id=last_event_id)
                new_messages = await run_in_threadpool(
                    bl.get_agent_messages, job_id, since_id=last_message_id
                )
                # Asked after the rows were read: the run is marked before it reads what not
                # everybody may see, so rows of an unmarked run hold none of it.
                if await run_in_threadpool(_hidden, bl, principal, job, job_id):
                    # Its page reads the review and the result where they are reduced.
                    if status != last_status:
                        last_status = status
                        ended = (
                            await run_in_threadpool(bl.get_job_stream_runtime, job_id)
                            if status in ws_terminal
                            else None
                        )
                        status_data = _status_frame_data(ended or {}, status, ws_terminal, True)
                        if not await _send_frame(
                            websocket, {"type": "status", "data": status_data}
                        ):
                            return
                    if status in ws_terminal:
                        await _send_frame(websocket, {"type": "done", "data": {"status": status}})
                        break
                    first_poll = False
                    await asyncio.sleep(2)
                    continue
                for row in new_logs:
                    row_data = serialize_log_row(dict(row), job_id)
                    if not await _send_frame(websocket, {"type": "log", "data": row_data}):
                        return
                    last_log_id = str(row_data.get("id") or last_log_id)

                for ev in new_events:
                    ev_data = serialize_event_row(dict(ev))
                    if not await _send_frame(websocket, {"type": "event", "data": ev_data}):
                        return
                    last_event_id = str(ev_data.get("id") or last_event_id)

                for msg in new_messages:
                    msg_data = serialize_agent_message_row(dict(msg))
                    if not await _send_frame(websocket, {"type": "message", "data": msg_data}):
                        return
                    last_message_id = str(msg_data.get("id") or last_message_id)

                approval_key = (
                    _approval_gate_version(job) if status == "awaiting_approval" else None
                )
                gate_changed = approval_key != last_approval_key
                runtime_job = None
                # The runtime builder loads the checkpoint. Reuse its last frame
                # while the gate is stable and read only the fields it needs otherwise.
                if approval_key is None or gate_changed or last_runtime_key is None:
                    runtime_job = await run_in_threadpool(bl.get_job_stream_runtime, job_id)
                    if runtime_job is None:
                        break
                    if runtime_job.get("status") != status:
                        # A state transition committed between the two projections.
                        first_poll = False
                        await asyncio.sleep(2)
                        continue
                    if await run_in_threadpool(_hidden, bl, principal, job, job_id):
                        # Marked since the rows were read: the next poll shows its state only.
                        first_poll = False
                        continue

                if status != last_status:
                    last_status = status
                    status_data = _status_frame_data(runtime_job or {}, status, ws_terminal, False)
                    if not await _send_frame(websocket, {"type": "status", "data": status_data}):
                        return

                if gate_changed:
                    last_approval_key = approval_key
                    last_runtime_key = None
                    if approval_key is not None and runtime_job is not None:
                        payload = await run_in_threadpool(read_approval, runtime_job)
                        if await run_in_threadpool(_hidden, bl, principal, job, job_id):
                            first_poll = False
                            continue
                        if not await _send_frame(websocket, {"type": "approval", "data": payload}):
                            return

                if runtime_job is not None:
                    try:
                        runtime_payload = await run_in_threadpool(
                            build_runtime_payload, runtime_job, bl
                        )
                        runtime_key = json.dumps(runtime_payload, sort_keys=True, default=str)
                        if runtime_key != last_runtime_key and not await run_in_threadpool(
                            _hidden, bl, principal, job, job_id
                        ):
                            last_runtime_key = runtime_key
                            if not await _send_frame(
                                websocket, {"type": "runtime", "data": runtime_payload}
                            ):
                                return
                    except Exception:
                        pass

                history_size = job.get("approval_history_size", 0)
                if history_size != last_hist_size:
                    entries = (
                        await run_in_threadpool(bl.get_job_stream_approval_history, job_id)
                        if history_size
                        else []
                    )
                    if entries and await run_in_threadpool(_hidden, bl, principal, job, job_id):
                        first_poll = False
                        continue
                    last_hist_size = history_size
                    hist = [
                        serialize_approval_history_entry(entry)
                        for entry in entries
                        if isinstance(entry, Mapping)
                    ]
                    if not await _send_frame(websocket, {"type": "approval_history", "data": hist}):
                        return

                try:
                    usage = await run_in_threadpool(bl.get_job_usage_summary, job_id)
                    usage_key = (usage.get("tokens_total"), usage.get("llm_calls"))
                    if usage_key != last_usage_key and usage.get("tokens_total"):
                        last_usage_key = usage_key
                        if not await _send_frame(websocket, {"type": "usage", "data": usage}):
                            return
                except Exception:
                    pass

                if status in ws_terminal:
                    await _send_frame(websocket, {"type": "done", "data": {"status": status}})
                    break

                first_poll = False
                await asyncio.sleep(2)

        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.warning("job_websocket job_id=%s: %s", job_id, e)
            with suppress(Exception):
                await websocket.close()

    return router
