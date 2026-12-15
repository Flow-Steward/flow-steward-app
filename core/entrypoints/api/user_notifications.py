"""Routes for a person's own in-app notifications.

Controllers only: every rule lives in
``core.application.notifications.user_notifications``. Every signed-in person reaches
them; the service answers only the caller's own notifications of the account the
caller works in now, and another person's or another account's notification is
missing (404).

Plain ``def`` handlers: the store work is synchronous database access.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Query, Request

from core.application.management.errors import ServiceError
from core.application.notifications.user_notifications import (
    DEFAULT_LIST_LIMIT,
    MAX_LIST_LIMIT,
    UserNotificationService,
)


def create_user_notifications_router(
    *,
    user_notification_service: Callable[[], UserNotificationService],
    request_scope: Callable[[Request], Any],
    service_error_response: Callable[..., Any],
    api_error_response: Callable[..., Any],
) -> APIRouter:
    router = APIRouter(tags=["notifications"])

    def _answer(request: Request, call: Callable[[], Any]) -> Any:
        try:
            return call()
        except ServiceError as e:
            return service_error_response(e, request)
        except Exception as e:
            return api_error_response(e, request=request)

    @router.get("/api/notifications/mine")
    def api_user_notifications_mine(
        request: Request,
        unread_only: bool = False,
        limit: int = Query(default=DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
    ):
        return _answer(
            request,
            lambda: user_notification_service().list_mine(
                scope=request_scope(request), unread_only=unread_only, limit=limit
            ),
        )

    @router.post("/api/notifications/read-all")
    def api_user_notifications_read_all(request: Request):
        return _answer(
            request,
            lambda: user_notification_service().mark_all_read(scope=request_scope(request)),
        )

    @router.post("/api/notifications/{notification_id}/read")
    def api_user_notification_read(request: Request, notification_id: str):
        return _answer(
            request,
            lambda: user_notification_service().mark_read(
                notification_id, scope=request_scope(request)
            ),
        )

    return router


__all__ = ["create_user_notifications_router"]
