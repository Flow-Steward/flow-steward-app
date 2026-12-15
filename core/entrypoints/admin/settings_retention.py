"""System retention settings page and API routes."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from core.application.auth.installation_admin import (
    acting_account_id,
    installation_admin_refusal,
    is_installation_admin,
)
from core.application.management.approval_journal import (
    APPROVAL_JOURNAL_FEATURE,
    APPROVAL_JOURNAL_RETENTION_SETTING,
    require_journal_retention_entitled,
)
from core.application.settings.platform_contracts import FeatureNotEntitledError
from core.application.settings.retention_policy import (
    RetentionPolicySource,
    RetentionPolicyUnavailable,
    resolve_retention_policy_source,
)
from core.infrastructure.config.runtime_env import runtime_env as _runtime_env
from core.infrastructure.runtime.entrypoint_db_adapters import (
    MAX_RETENTION_DAYS,
    MAX_REVISIONS_KEEP,
)

logger = logging.getLogger(__name__)


def _int_env(name: str, default: int, *, maximum: int = MAX_RETENTION_DAYS) -> int:
    raw = _runtime_env.get(name)
    try:
        value = int(raw) if raw is not None else int(default)
    except (TypeError, ValueError):
        value = int(default)
    return max(1, min(maximum, value))


def _retention_defaults() -> dict[str, int]:
    return {
        "action_logs_days": _int_env("FS_RETENTION_LOGS_DAYS", 30),
        "job_logs_days": _int_env("FS_RETENTION_MESSAGES_DAYS", 30),
        "trash_days": _int_env("FS_RETENTION_TRASH_DAYS", 30),
        "terminal_job_checkpoints_days": _int_env(
            "FS_RETENTION_TERMINAL_JOB_CHECKPOINTS_DAYS",
            30,
        ),
        "revisions_keep": _int_env("FS_RETENTION_REVISIONS_KEEP", 5, maximum=MAX_REVISIONS_KEEP),
    }


def _json_safe_retention_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return jsonable_encoder(
        payload,
        custom_encoder={datetime: lambda value: value.isoformat()},
    )


def create_settings_retention_router(
    *,
    require_authenticated_user: Callable[..., dict[str, Any]],
    auth_admin_roles: set[str],
    get_logger_only: Callable[[], Any],
    request_scope: Callable[..., Any],
    resolve_actor_username: Callable[..., str],
    entitlement_service: Callable[[], Any] | None = None,
) -> APIRouter:
    router = APIRouter(tags=["settings-retention"])

    def _account_id_for_request(request: Request, auth_user: dict[str, Any]) -> str:
        authenticated_account = acting_account_id(auth_user)
        try:
            scoped_account = acting_account_id(request_scope(request))
        except Exception:
            return ""
        if authenticated_account and scoped_account and authenticated_account != scoped_account:
            return ""
        return scoped_account or authenticated_account

    def _resolve_payload(account_id: str) -> tuple[dict[str, Any], bool]:
        defaults = _retention_defaults()
        bl = get_logger_only()
        if bl and hasattr(bl, "get_retention_settings"):
            try:
                settings = bl.get_retention_settings(defaults=defaults, account_id=account_id)
                return dict(settings), True
            except Exception:
                return {**defaults, "account_id": account_id}, False
        return {**defaults, "account_id": account_id}, False

    def _policy_source(account_id: str, entitlements: Any) -> RetentionPolicySource:
        return resolve_retention_policy_source(
            account_id,
            entitlements,
            required_source=_runtime_env.get("FS_REQUIRED_ENTITLEMENT_SOURCE") or "",
        )

    def _managed_values(source: RetentionPolicySource) -> dict[str, int]:
        if source.operator_values:
            return source.values_from({})
        settings, available = _resolve_payload(source.settings_account_id)
        if not available:
            raise RetentionPolicyUnavailable
        return source.values_from(settings)

    def _operator_settings(
        managed_values: dict[str, int], stored_settings: dict[str, Any]
    ) -> dict[str, Any]:
        effective = dict(managed_values)
        if APPROVAL_JOURNAL_RETENTION_SETTING in stored_settings:
            effective[APPROVAL_JOURNAL_RETENTION_SETTING] = stored_settings[
                APPROVAL_JOURNAL_RETENTION_SETTING
            ]
        return effective

    def _stored_journal_days(bl: Any, account_id: str) -> Any:
        """The account's saved journal retention, or ``None`` when it cannot be read."""
        if not hasattr(bl, "get_retention_settings"):
            return None
        try:
            settings = bl.get_retention_settings(
                defaults=_retention_defaults(), account_id=account_id
            )
        except Exception:
            logger.warning("Could not read the saved retention settings of %s", account_id)
            return None
        if not isinstance(settings, dict):
            return None
        return settings.get(APPROVAL_JOURNAL_RETENTION_SETTING)

    def _visible_settings(
        settings: dict[str, Any], account_id: str, entitlements: Any
    ) -> dict[str, Any]:
        check = getattr(entitlements, "is_entitled", None)
        if callable(check) and check(account_id, APPROVAL_JOURNAL_FEATURE):
            return dict(settings)
        return {
            key: value
            for key, value in settings.items()
            if key != APPROVAL_JOURNAL_RETENTION_SETTING
        }

    def _ensure_admin_api(request: Request) -> dict[str, Any] | None:
        try:
            return require_authenticated_user(request, required_roles=auth_admin_roles)
        except PermissionError:
            return None

    @router.get("/api/settings/retention")
    def api_retention_settings(request: Request):
        auth_user = _ensure_admin_api(request)
        if auth_user is None:
            return JSONResponse({"error": "Admin role required."}, status_code=403)
        account_id = _account_id_for_request(request, auth_user)
        if not account_id:
            return JSONResponse({"error": "Account scope is unavailable."}, status_code=403)
        entitlements = entitlement_service() if callable(entitlement_service) else None
        try:
            source = _policy_source(account_id, entitlements)
            settings, available = _resolve_payload(account_id)
            if source.managed:
                settings = _operator_settings(_managed_values(source), settings)
                available = True
        except RetentionPolicyUnavailable:
            return JSONResponse(
                {"settings": {}, "available": False, "managed": True}, status_code=503
            )

        status_code = 200 if available else 503
        return JSONResponse(
            _json_safe_retention_payload(
                {
                    "settings": _visible_settings(settings, account_id, entitlements),
                    "available": available,
                    "managed": source.managed,
                    "defaults": _retention_defaults(),
                }
            ),
            status_code=status_code,
        )

    @router.post("/api/settings/retention")
    async def api_save_retention_settings(request: Request):
        auth_user = _ensure_admin_api(request)
        if auth_user is None:
            return JSONResponse({"error": "Admin role required."}, status_code=403)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

        if not isinstance(body, dict):
            return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

        account_id = _account_id_for_request(request, auth_user)
        if not account_id:
            return JSONResponse({"error": "Account scope is unavailable."}, status_code=403)
        entitlements = entitlement_service() if callable(entitlement_service) else None
        journal_only = body.keys() == {APPROVAL_JOURNAL_RETENTION_SETTING}
        try:
            source = _policy_source(account_id, entitlements)
            if source.managed and not journal_only:
                return JSONResponse(
                    {"error": "Retention policy is managed centrally for this account."},
                    status_code=403,
                )
            managed_values = _managed_values(source) if source.managed else {}
        except RetentionPolicyUnavailable:
            return JSONResponse({"error": "Retention policy is unavailable."}, status_code=503)
        if source.installation_owned and not journal_only and not is_installation_admin(auth_user):
            return JSONResponse(installation_admin_refusal(), status_code=403)

        bl = get_logger_only()
        if not bl or not hasattr(bl, "save_retention_settings"):
            return JSONResponse({"error": "Database not configured."}, status_code=503)

        try:
            require_journal_retention_entitled(
                body,
                account_id=account_id,
                entitlement_service=entitlements,
                stored_days=_stored_journal_days(bl, account_id)
                if APPROVAL_JOURNAL_RETENTION_SETTING in body
                else None,
            )
        except FeatureNotEntitledError as exc:
            return JSONResponse(
                {"error": "Retention setting is unavailable."}, status_code=exc.status_code
            )
        actor = resolve_actor_username(request, "", default="system")
        try:
            saved = bl.save_retention_settings(body, actor=actor, account_id=account_id)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except Exception:
            logger.exception("Saving retention settings failed")
            return JSONResponse({"error": "Failed to save retention settings"}, status_code=500)

        if managed_values:
            saved = _operator_settings(managed_values, saved)
        return JSONResponse(
            _json_safe_retention_payload(
                {
                    "status": "saved",
                    "settings": _visible_settings(saved, account_id, entitlements),
                }
            )
        )

    return router


__all__ = ["create_settings_retention_router"]
