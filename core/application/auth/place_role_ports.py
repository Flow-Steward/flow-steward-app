"""An account's place roles, for Core's scoped roles port (ADR 0076 section 8c).

A place role is a named set of place-level permissions that belongs to one account:
a row in ``roles`` with ``account_id`` set and ``is_system`` false, and its keys in
``role_permissions``. It is held only through a grant on a place or as the role a
scope limit gives the whole account; never as a person's own role in the account.

These helpers run inside the port's transaction (``cur``). A refusal is raised as
:class:`LookupError` (a role of another account or one that does not exist) or
:class:`ValueError` (an empty or duplicate name, an unknown permission, a permission
that acts on the whole account, a role still granted). Every change records an auth
audit entry in the same transaction.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from core.application.auth.permissions import (
    ALL_PERMISSION_KEYS,
    PERMISSIONS,
    PLACE_LEVEL_PERMISSION_KEYS,
)

#: The key Core gives a place role: never a system role key, never chosen by a caller.
PLACE_ROLE_KEY_RE = re.compile(r"^place_[0-9a-f]{32}$")
MAX_LABEL_LENGTH = 80
MAX_DESCRIPTION_LENGTH = 500
#: Auth audit actions of place role changes (stored as ``auth_<action>``).
PLACE_ROLE_SAVE_AUDIT_ACTION = "place_role_save"
PLACE_ROLE_DELETE_AUDIT_ACTION = "place_role_delete"


class PlaceRoleNotFoundError(LookupError):
    """The place role does not exist or belongs to another account."""


class PlaceRoleInvalidError(ValueError):
    """The place role cannot be stored as asked."""


def _rows(cur: Any) -> list[dict[str, Any]]:
    rows = cur.fetchall() or []
    names = [column[0] for column in (cur.description or [])]
    return [
        dict(row) if isinstance(row, Mapping) else dict(zip(names, row, strict=False))
        for row in rows
    ]


def _text(value: Any) -> str:
    return str(value or "").strip()


def is_place_role_key(value: Any) -> bool:
    return bool(PLACE_ROLE_KEY_RE.match(_text(value)))


def permission_catalogue() -> list[dict[str, Any]]:
    """Every catalogue permission with its area and whether a place can hold it."""
    return [
        {
            "key": permission.key,
            "area": permission.key.split(".", 1)[0],
            "description": permission.description,
            "place_level": permission.place_level,
        }
        for permission in PERMISSIONS.values()
    ]


def place_role_permission_keys(permissions: Iterable[Any]) -> list[str]:
    """The keys a place role may hold, sorted; refuses unknown and account-level keys."""
    keys = sorted({_text(key) for key in permissions or ()} - {""})
    unknown = [key for key in keys if key not in ALL_PERMISSION_KEYS]
    if unknown:
        raise PlaceRoleInvalidError("Unknown permission: " + ", ".join(unknown))
    account_level = [key for key in keys if key not in PLACE_LEVEL_PERMISSION_KEYS]
    if account_level:
        raise PlaceRoleInvalidError(
            "These permissions act on the whole account or on what several places share, "
            "and cannot be held in a place: " + ", ".join(account_level)
        )
    return keys


def _label(value: Any) -> str:
    label = " ".join(_text(value).split())
    if not label:
        raise PlaceRoleInvalidError("A role needs a name")
    if len(label) > MAX_LABEL_LENGTH:
        raise PlaceRoleInvalidError(f"A role name has at most {MAX_LABEL_LENGTH} characters")
    return label


def _description(value: Any) -> str:
    description = _text(value)
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise PlaceRoleInvalidError(
            f"A role description has at most {MAX_DESCRIPTION_LENGTH} characters"
        )
    return description


_ROLE_HOLDERS_SQL = """(SELECT count(DISTINCT x.user_id) FROM (
                            SELECT ur.user_id FROM public.user_roles ur WHERE ur.role_id = r.id
                            UNION ALL
                            SELECT s.user_id FROM public.scoped_role_users s
                             WHERE s.account_role_id = r.id) AS x)"""


def list_place_roles(cur: Any, account_id: str) -> list[dict[str, Any]]:
    """The account's place roles: ``{"key", "label", "description", "permissions", "holders"}``."""
    cur.execute(
        f"""SELECT r.key, r.label, r.description,
                   COALESCE(array_agg(rp.permission_key ORDER BY rp.permission_key)
                            FILTER (WHERE rp.permission_key IS NOT NULL), '{{}}') AS permissions,
                   {_ROLE_HOLDERS_SQL} AS holders
              FROM public.roles r
              LEFT JOIN public.role_permissions rp ON rp.role_id = r.id
             WHERE CAST(r.account_id AS TEXT) = %s
             GROUP BY r.id, r.key, r.label, r.description
             ORDER BY lower(r.label), r.key""",  # nosec B608 - a constant fragment.
        (account_id,),
    )
    return [
        {
            "key": _text(row.get("key")),
            "label": _text(row.get("label")),
            "description": _text(row.get("description")),
            "permissions": sorted(_text(key) for key in row.get("permissions") or () if _text(key)),
            "holders": int(row.get("holders") or 0),
        }
        for row in _rows(cur)
    ]


def require_account_place_roles(cur: Any, account_id: str, keys: Iterable[str]) -> None:
    """Every key names a place role of the account; another account's never counts."""
    wanted = sorted({_text(key) for key in keys} - {""})
    if not wanted:
        return
    cur.execute(
        """SELECT key FROM public.roles
            WHERE key = ANY(%s::text[]) AND CAST(account_id AS TEXT) = %s""",
        (wanted, account_id),
    )
    found = {_text(row.get("key")) for row in _rows(cur)}
    missing = [key for key in wanted if key not in found]
    if missing:
        raise PlaceRoleNotFoundError("Role not found in this account: " + ", ".join(missing))


def _refuse_duplicate_label(cur: Any, account_id: str, label: str, key: str | None) -> None:
    cur.execute(
        """SELECT key FROM public.roles
            WHERE CAST(account_id AS TEXT) = %s AND lower(label) = lower(%s)
              AND key IS DISTINCT FROM %s
            LIMIT 1""",
        (account_id, label, key),
    )
    if _rows(cur):
        raise PlaceRoleInvalidError(f"A role named {label!r} already exists")


def save_place_role(
    cur: Any,
    account_id: str,
    key: str | None,
    *,
    label: Any,
    description: Any,
    permissions: Iterable[Any],
) -> dict[str, Any]:
    """Create (``key`` ``None``) or change a place role of the account; returns its view."""
    name = _label(label)
    text = _description(description)
    keys = place_role_permission_keys(permissions)
    if key is not None and not is_place_role_key(key):
        raise PlaceRoleNotFoundError(f"Role {key!r} was not found")
    _refuse_duplicate_label(cur, account_id, name, key)
    if key is None:
        key = f"place_{uuid.uuid4().hex}"
        cur.execute(
            """INSERT INTO public.roles (key, label, description, is_system, account_id)
               VALUES (%s, %s, %s, false, %s)
            RETURNING id::text AS id""",
            (key, name, text, account_id),
        )
    else:
        cur.execute(
            """UPDATE public.roles SET label = %s, description = %s
                WHERE key = %s AND CAST(account_id AS TEXT) = %s
            RETURNING id::text AS id""",
            (name, text, key, account_id),
        )
    rows = _rows(cur)
    if not rows:
        raise PlaceRoleNotFoundError(f"Role {key!r} was not found")
    role_id = _text(rows[0].get("id"))
    cur.execute("DELETE FROM public.role_permissions WHERE role_id::text = %s", (role_id,))
    for permission in keys:
        cur.execute(
            "INSERT INTO public.role_permissions (role_id, permission_key) VALUES (%s, %s)",
            (role_id, permission),
        )
    return {"key": key, "label": name, "description": text, "permissions": keys}


def delete_place_role(cur: Any, account_id: str, key: str) -> dict[str, Any]:
    """Delete an unused place role of the account; a role still granted is refused."""
    if not is_place_role_key(key):
        raise PlaceRoleNotFoundError(f"Role {key!r} was not found")
    cur.execute(
        f"""SELECT r.id::text AS id, r.label, {_ROLE_HOLDERS_SQL} AS holders
              FROM public.roles r
             WHERE r.key = %s AND CAST(r.account_id AS TEXT) = %s
             FOR UPDATE OF r""",  # nosec B608 - a constant fragment.
        (key, account_id),
    )
    rows = _rows(cur)
    if not rows:
        raise PlaceRoleNotFoundError(f"Role {key!r} was not found")
    holders = int(rows[0].get("holders") or 0)
    if holders:
        raise PlaceRoleInvalidError(
            f"The role is still given to {holders} people; change their access first"
        )
    cur.execute("DELETE FROM public.roles WHERE id::text = %s", (_text(rows[0].get("id")),))
    return {"key": key, "label": _text(rows[0].get("label"))}


__all__ = [
    "MAX_DESCRIPTION_LENGTH",
    "MAX_LABEL_LENGTH",
    "PLACE_ROLE_DELETE_AUDIT_ACTION",
    "PLACE_ROLE_KEY_RE",
    "PLACE_ROLE_SAVE_AUDIT_ACTION",
    "PlaceRoleInvalidError",
    "PlaceRoleNotFoundError",
    "delete_place_role",
    "is_place_role_key",
    "list_place_roles",
    "permission_catalogue",
    "place_role_permission_keys",
    "require_account_place_roles",
    "save_place_role",
]
