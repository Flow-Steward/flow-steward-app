"""Deliver the notification dispatches an operator asked to redrive.

An operator's redrive marks a failed dispatch ``queued``. The worker's event sweep
calls :func:`deliver_redriven_dispatches`, which sends the recorded message through
the same path as the first delivery. That path claims the external effect of the
event, route and connection, so a message that was sent, or may have been, is not
sent again. A route that has another connection by now is checked here.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from core.application.notifications import sensitive_payload
from core.application.notifications.contracts import _as_dict, _as_str, _is_test_mode_dispatch
from core.application.notifications.delivery_support import _NOT_SENT_AGAIN
from core.application.notifications.dispatch import deliver_through_route

logger = logging.getLogger(__name__)

#: A redrive nobody picked up for this long is ended instead of sent out of the blue.
QUEUED_EXPIRES_AFTER_SECONDS = 60 * 60
#: Longer than one extension delivery may run (600 s).
INTERRUPTED_AFTER_SECONDS = 15 * 60
#: One sweep stops taking new dispatches after this long.
SWEEP_BUDGET_SECONDS = 60


class _NotDeliverable(Exception):
    """This dispatch cannot be sent, now or by pressing redrive again."""

    def __init__(self, reason_code: str, reason_detail: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.reason_detail = reason_detail


def _recorded_request(bl: Any, dispatch: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The event and route of the latest attempt: exactly what was being sent."""
    attempts = bl.list_event_delivery_attempts(dispatch_id=dispatch["dispatch_id"], limit=1)
    request = _as_dict(attempts[0].get("request")) if attempts else {}
    event, route = _as_dict(request.get("event")), _as_dict(request.get("route"))
    if not event or not route:
        raise _NotDeliverable(
            "delivery_request_missing", "The message of this delivery was not recorded."
        )
    if sensitive_payload.is_payload_sensitive(event):
        raise _NotDeliverable(
            "delivery_content_not_kept",
            "The message was sensitive and its text was not kept, so it cannot be sent again.",
        )
    for key in ("project_id", "workflow_id", "job_id"):
        if _as_str(event.get(key)) and not _as_str(dispatch.get(key)):
            raise _NotDeliverable(
                "event_context_deleted",
                "The project, workflow or run of this event was deleted.",
            )
    return event, route


def _current_route(
    bl: Any, dispatch: dict[str, Any], recorded_route: dict[str, Any]
) -> dict[str, Any]:
    """The configured route as it is now, or the recorded one of a direct delivery."""
    route_id = _as_str(_as_dict(dispatch.get("metadata")).get("route_id"))
    if not route_id:
        label = _as_str(dispatch.get("target_label"))
        return {
            **recorded_route,
            "route_id": None,
            "display_name": "" if label == _as_str(recorded_route.get("route_key")) else label,
            "implementation_kind": "extension",
            "enabled": True,
        }
    routes = bl.list_notification_routes(
        project_id=_as_str(dispatch.get("project_id")), enabled_only=False
    )
    route = next((row for row in routes or [] if _as_str(row.get("route_id")) == route_id), None)
    if route is None:
        raise _NotDeliverable("notification_route_missing", "The notification route was deleted.")
    if route.get("enabled") is False:
        raise _NotDeliverable(
            "notification_route_disabled",
            "The notification route is turned off. Turn it on, then redrive again.",
        )
    return dict(route)


def _deliver(bl: Any, dispatch: dict[str, Any]) -> None:
    event, recorded_route = _recorded_request(bl, dispatch)
    route = _current_route(bl, dispatch, recorded_route)
    earlier = bl.notification_sent_elsewhere(
        project_id=_as_str(event.get("project_id")),
        event_id=_as_str(event.get("event_id")),
        route=route,
    )
    if earlier == "succeeded":
        _end(bl, dispatch, "succeeded", "", "")
        return
    if earlier:
        _end(bl, dispatch, "failed", *_NOT_SENT_AGAIN["timeout_unknown"])
        return
    deliver_through_route(
        bl,
        event=event,
        route=route,
        dispatch=dispatch,
        project_id=_as_str(event.get("project_id")),
        test_mode=_is_test_mode_dispatch(bl, event),
    )


def _end(bl: Any, dispatch: dict[str, Any], status: str, reason_code: str, detail: str) -> None:
    bl.update_event_dispatch_status(
        dispatch["dispatch_id"], status=status, reason_code=reason_code, reason_detail=detail
    )


def deliver_redriven_dispatches(bl: Any, *, budget_seconds: float = SWEEP_BUDGET_SECONDS) -> int:
    """Deliver every queued dispatch and leave each in a final status.

    Returns how many were taken. Every worker may call this at the same time.
    """
    bl.fail_abandoned_event_dispatches(
        status="queued",
        older_than_seconds=QUEUED_EXPIRES_AFTER_SECONDS,
        reason_code="redrive_expired",
        reason_detail="No worker delivered this redrive within an hour. Redrive it again.",
    )
    bl.fail_abandoned_event_dispatches(
        status="dispatching",
        older_than_seconds=INTERRUPTED_AFTER_SECONDS,
        reason_code="redrive_interrupted",
        reason_detail="The worker stopped during this delivery, so its result is unknown.",
    )
    taken = 0
    deadline = time.monotonic() + budget_seconds
    while time.monotonic() < deadline:
        dispatch = bl.claim_queued_event_dispatch()
        if not dispatch:
            break
        taken += 1
        try:
            _deliver(bl, dispatch)
        except _NotDeliverable as refusal:
            _end(bl, dispatch, "dead_lettered", refusal.reason_code, refusal.reason_detail)
        except Exception as exc:
            logger.exception("Redriven dispatch %s failed", dispatch["dispatch_id"])
            _end(bl, dispatch, "failed", "redrive_failed", type(exc).__name__)
    return taken


__all__ = ["deliver_redriven_dispatches"]
