"""Account-scoped storage for the explicitly selected embedding provider."""

import json
from collections.abc import Mapping
from typing import Any

from core.infrastructure.db.system_settings_store import get_system_setting, save_system_setting

_PROVIDER_SETTING_KEY = "embedding_settings"

#: The one model the vector columns and both consumers are built for.
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536


def get_embedding_provider(*, account_id: str, conn: Any) -> str | None:
    """Read only the provider field, failing closed on invalid or unavailable storage."""
    try:
        row = get_system_setting(
            conn=conn, setting_key=_PROVIDER_SETTING_KEY, account_id=account_id
        )
        if not isinstance(row, Mapping) or str(row.get("account_id") or "") != account_id:
            return None
        settings = row.get("setting_value_jsonb")
        if isinstance(settings, str):
            settings = json.loads(settings)
        if not isinstance(settings, Mapping):
            return None
        return str(settings.get("provider") or "").strip() or None
    except Exception:
        return None


def save_embedding_provider(*, account_id: str, conn: Any, provider: str, actor: str) -> None:
    """Store the selection for one account; an empty provider turns embeddings off."""
    save_system_setting(
        conn=conn,
        account_id=account_id,
        setting_key=_PROVIDER_SETTING_KEY,
        value={"provider": provider},
        updated_by=actor,
    )
