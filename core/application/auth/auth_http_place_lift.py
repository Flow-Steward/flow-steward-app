"""The place check of a request a role of a place lifts (ADR 0076 section 8c).

The auth middleware decides with :func:`core.application.auth.project_scope_limit.
place_only_route_allowed` whether a listed route may go on above the person's own
role. Project-path and service-checked routes are then checked like any limited
request; the kinds below are checked here.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from typing import Any

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from core.application.auth.project_scope_limit import (
    BODY_WORKFLOW_MAX_BYTES,
    LIMIT_UNAVAILABLE_MESSAGE,
    ScopedPlaces,
)
from core.application.auth.workflow_places import WORKFLOW_SHARED_MESSAGE, projects_holding

logger = logging.getLogger(__name__)

#: Lifted kinds whose place is decided here rather than by the project-path check.
PLACE_KINDS_CHECKED_HERE = frozenset({"workflow", "create", "catalogue", "list", "company"})
#: The refusal of a lifted request whose place is not the person's.
PLACE_NOT_HELD_MESSAGE = "Your role in this place does not allow this action"
#: ``request.state`` attribute naming the workflow a lifted request was let through for,
#: within its places and under its places lock (set only here, by the middleware).
PLACE_WORKFLOW_STATE = "place_lifted_workflow_id"
#: ``request.state`` attribute set on a lifted ``catalogue`` or ``list`` read: the
#: route answers only what lies within the person's places (set only here).
PLACE_CATALOGUE_STATE = "place_lifted_catalogue"
#: ``request.state`` attribute set on a lifted ``company`` request: the person's role
#: opens this section of the company's registry (set only here).
PLACE_COMPANY_STATE = "place_lifted_company"


async def lifted_place_request(
    request: Any,
    call_next: Any,
    lifted: Any,
    places: ScopedPlaces | None,
    *,
    decoded_path: str,
    account_id: str,
    place_workflow_guard_fn: Callable[..., Any] | None,
    own_role_fallback: Callable[[], Any] | None = None,
) -> Any:
    """Check the place of a lifted workflow, create or catalogue request, then run it.

    * ``catalogue``: the read goes on (``lifted_by`` is held in some place).
    * ``company``: a section of the company's registry goes on (``lifted_by`` is held
      in some place); the route holds it to the company.
    * ``list``: the list goes on; the route lists only the workflows whose every
      place holds ``lifted_by`` beside what the person's own role shows.
    * ``create``: the JSON body must name a project holding ``lifted_by``; the route
      creates the workflow and links it to that project in one transaction.
    * ``workflow``: every project the workflow is linked to must hold ``lifted_by``.
      The check runs under the workflow's places lock, which stays held until the
      request has run, so no new place is linked in between. Fails closed: no guard,
      a failing guard or a workflow linked to no project is refused.

    ``own_role_fallback``: the person's own role already allows this ``workflow``
    read. The workflow is still checked within their places, so the route serves a
    workflow a role of a place lets them change exactly as for a lifted request (the
    narrowest grant decides, as for a change); a workflow not within their places
    goes on under their own role (the fallback) instead of being refused.
    """
    if places is None:
        return JSONResponse({"error": PLACE_NOT_HELD_MESSAGE}, status_code=403)
    if lifted.kind in {"catalogue", "list", "company"}:
        state = getattr(request, "state", None)
        if state is not None:
            mark = PLACE_COMPANY_STATE if lifted.kind == "company" else PLACE_CATALOGUE_STATE
            setattr(state, mark, True)
        return await call_next(request)
    if lifted.kind == "create":
        project_id = await request_body_text(request, "project_id")
        held = places.project_permissions.get(project_id or "", frozenset())
        if not project_id or lifted.lifted_by not in held:
            return JSONResponse({"error": PLACE_NOT_HELD_MESSAGE}, status_code=403)
        return await call_next(request)
    workflow_id = lifted.workflow_id(decoded_path) or ""
    allowed = projects_holding(
        places.project_permissions,
        places.workflow_permissions,
        places.project_workflow_ids,
        workflow_id,
        lifted.lifted_by,
    )
    if place_workflow_guard_fn is None or not workflow_id or not allowed:
        if own_role_fallback is not None:
            return await own_role_fallback()
        return JSONResponse({"error": WORKFLOW_SHARED_MESSAGE}, status_code=403)
    try:
        holder = _HeldPlaces(place_workflow_guard_fn(request, account_id, workflow_id, allowed))
        within = await holder.enter()
    except Exception:
        return JSONResponse({"error": LIMIT_UNAVAILABLE_MESSAGE}, status_code=503)
    try:
        if not within:
            if own_role_fallback is not None:
                return await own_role_fallback()
            return JSONResponse({"error": WORKFLOW_SHARED_MESSAGE}, status_code=403)
        # The route may then serve the workflow without asking for a project in its
        # path: its places were just checked and stay locked until it has run.
        state = getattr(request, "state", None)
        if state is not None:
            setattr(state, PLACE_WORKFLOW_STATE, workflow_id)
        return await call_next(request)
    finally:
        # The lock transaction only read; ending it releases the places lock.
        await holder.leave()


class _HeldPlaces:
    """Hold a places guard for the length of a request, on one thread of its own.

    The guard is a database transaction bound to the thread (and context) that opened
    it, so it is entered and left on the same dedicated thread; the request runs on
    the event loop meanwhile. The thread ends as soon as :meth:`leave` is called, even
    when the request was cancelled.
    """

    def __init__(self, guard: Any) -> None:
        self._guard = guard
        self._entered = threading.Event()
        self._release = threading.Event()
        self._within = False
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="workflow-places", daemon=True)

    def _run(self) -> None:
        try:
            with self._guard as within:
                self._within = within is True
                self._entered.set()
                self._release.wait()
        except BaseException as exc:
            if self._entered.is_set():
                # The request already ran; a read-only lock transaction that fails to
                # end is rolled back by its connection and changes nothing.
                logger.warning("The workflow places lock did not end cleanly", exc_info=True)
            else:
                self._error = exc
        finally:
            self._entered.set()

    async def enter(self) -> bool:
        self._thread.start()
        try:
            await run_in_threadpool(self._entered.wait)
        except BaseException:
            # Cancelled while waiting: the thread still ends once it has the guard.
            self._release.set()
            raise
        if self._error is not None:
            raise RuntimeError("The workflow places lock is unavailable") from self._error
        return self._within

    async def leave(self) -> None:
        self._release.set()
        await run_in_threadpool(self._thread.join)


async def request_body_text(request: Any, key: str) -> str | None:
    """A top-level string of a JSON request body (read once, replayed to the route).

    Starlette keeps the body it read and replays it to the route, which parses the
    same bytes with the same parser (a repeated key: the last one, for both). Only
    ``application/json`` (or a ``+json`` type) is read, never more than
    :data:`BODY_WORKFLOW_MAX_BYTES`; a value with surrounding blanks is not taken,
    because the route would use it untrimmed. Anything else is ``None``, which the
    caller refuses.
    """
    headers = getattr(request, "headers", None) or {}
    media_type = str(headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if media_type != "application/json" and not (
        media_type.startswith("application/") and media_type.endswith("+json")
    ):
        return None
    if str(headers.get("content-encoding") or "").strip().lower() not in {"", "identity"}:
        return None
    try:
        declared = int(headers.get("content-length") or 0)
    except ValueError:
        return None
    if declared > BODY_WORKFLOW_MAX_BYTES:
        return None
    body_reader = getattr(request, "body", None)
    if not callable(body_reader):
        return None
    try:
        body = await body_reader()
        if len(body) > BODY_WORKFLOW_MAX_BYTES:
            return None
        payload = json.loads(body)
    except Exception:
        return None
    value = payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(value, str) or not value or value != value.strip():
        return None
    return value


def workflow_lifted_within_places(request: Any, workflow_id: str) -> bool:
    """Whether the middleware let this request through for exactly this workflow.

    True only for a request a role of a place lifted on a ``workflow`` route of
    :data:`core.application.auth.place_routes.PLACE_ROUTES` after every project the
    workflow is linked to was found among the person's places for the route's
    ``lifted_by`` permission, under the places lock held until the request ends.
    A route that otherwise needs a project-qualified path for a person limited to
    places may serve that workflow then; every other request keeps its refusal.
    """
    state = getattr(request, "state", None)
    lifted = getattr(state, PLACE_WORKFLOW_STATE, None) if state is not None else None
    return isinstance(lifted, str) and bool(lifted) and lifted == str(workflow_id or "")


def place_catalogue_lifted(request: Any) -> bool:
    """Whether a role of a place let this read through as a ``catalogue`` or ``list``.

    The person's own role does not allow the read: the route then answers only what
    lies within the person's places, and a pick list only the fields a choice needs.
    """
    state = getattr(request, "state", None)
    return getattr(state, PLACE_CATALOGUE_STATE, None) is True if state is not None else False


def place_company_lifted(request: Any) -> bool:
    """Whether a role of a place opened this section of the company's registry."""
    state = getattr(request, "state", None)
    return getattr(state, PLACE_COMPANY_STATE, None) is True if state is not None else False


def container_workflow_places_guard(
    request: Any, account_id: str, workflow_id: str, allowed: frozenset[str]
) -> Any:
    """The production guard: Core's scoped roles port on the app's runtime container."""
    app = getattr(request, "app", None)
    container = getattr(getattr(app, "state", None), "runtime_container", None)
    port = getattr(container, "scoped_roles", None)
    hold = getattr(port, "hold_workflow_places", None)
    if not callable(hold):
        raise RuntimeError("The workflow places lock is unavailable")
    return hold(account_id, workflow_id, allowed)


__all__ = [
    "PLACE_CATALOGUE_STATE",
    "PLACE_COMPANY_STATE",
    "PLACE_KINDS_CHECKED_HERE",
    "PLACE_NOT_HELD_MESSAGE",
    "PLACE_WORKFLOW_STATE",
    "container_workflow_places_guard",
    "lifted_place_request",
    "place_catalogue_lifted",
    "place_company_lifted",
    "request_body_text",
    "workflow_lifted_within_places",
]
