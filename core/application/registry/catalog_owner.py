"""Which row an agent, skill or tool id names (ADR 0084, section 11).

An agent, skill or tool is keyed by ``(owner_key, id)``: ``owner_key`` is the owning
account as text, empty for a platform object. Two accounts may use the same id, so
an id alone does not name a row. Every read and write resolves the id within the
acting account:

- the acting account is the one the caller names, else the account bound to the
  current request or job (:mod:`core.application.registry.workflow_account`);
- within an account, the id names that account's own row, else a platform row. An
  id is never both (``registry_catalog_id_scope``), so at most one row qualifies.
  Another account's row is never returned;
- with no account at all (bootstrap, seed and maintenance code that predates
  account-qualified ids) the id names the platform row, else the installation
  account's row, else the one row that uses it. When several accounts use it and
  none of the above applies, it names nothing.

A platform row is shared by every account and is changed only from the
installation account (:func:`require_catalog_row_writable`).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from core.application.auth.config import DEFAULT_ACCOUNT_ID

PLATFORM_OWNER = ""

#: kind -> (table, id column)
CATALOG_TABLES: dict[str, tuple[str, str]] = {
    "agent": ("registry_agents", "agent_id"),
    "skill": ("registry_skills", "skill_id"),
    "tool": ("registry_tools", "tool_id"),
}

PLATFORM_CATALOG_WRITE_MESSAGE = (
    "Platform objects are shared by every account and are changed only from the "
    "installation account"
)


class PlatformCatalogWriteError(PermissionError):
    """An account other than the installation's tried to change a platform row."""

    def __init__(self, kind: str, object_id: str) -> None:
        super().__init__(f"{PLATFORM_CATALOG_WRITE_MESSAGE} ({kind} '{object_id}')")
        self.kind = kind
        self.object_id = object_id


def _clean(value: Any) -> str:
    return str(value or "").strip()


def acting_account(account_id: Any = None) -> str:
    """The account a catalog read or write acts for: explicit, else bound, else ``''``."""
    explicit = _clean(account_id)
    if explicit:
        return explicit
    from core.application.registry.workflow_account import bound_workflow_account

    return _clean(bound_workflow_account())


def owner_account_id(owner_key: Any) -> str | None:
    """The ``account_id`` column value for *owner_key* (``None`` for a platform row)."""
    return _clean(owner_key) or None


def row_owner_key(row: Any) -> str:
    """The owner key of a catalog row read with or without the ``owner_key`` column."""
    if not isinstance(row, dict):
        return PLATFORM_OWNER
    if "owner_key" in row and row.get("owner_key") is not None:
        return _clean(row.get("owner_key"))
    return _clean(row.get("account_id"))


def choose_owner(owners: Iterable[Any], acting: str) -> str | None:
    """Pick the owner an id names for *acting* among the owners that use it."""
    present = {_clean(owner) for owner in owners}
    if acting:
        if acting in present:
            return acting
        return PLATFORM_OWNER if PLATFORM_OWNER in present else None
    if PLATFORM_OWNER in present:
        return PLATFORM_OWNER
    if DEFAULT_ACCOUNT_ID in present:
        return DEFAULT_ACCOUNT_ID
    if len(present) == 1:
        return next(iter(present))
    return None


def _owner_value(row: Any) -> str:
    if isinstance(row, dict):
        return _clean(row.get("owner_key"))
    if isinstance(row, (tuple, list)) and row:
        return _clean(row[0])
    return _clean(row)


def resolve_catalog_owner(
    cur: Any,
    kind: str,
    object_id: Any,
    *,
    account_id: Any = None,
    live_only: bool = False,
) -> str | None:
    """The owner key of the row *object_id* names for the acting account, or ``None``.

    *live_only* ignores rows in Trash; otherwise a row in Trash still names its id
    (its key stays taken until it is purged).
    """
    table, id_column = CATALOG_TABLES[kind]
    oid = _clean(object_id)
    if not oid:
        return None
    live_sql = " AND deleted_at IS NULL" if live_only else ""
    cur.execute(
        f"SELECT owner_key FROM {table} WHERE {id_column} = %s{live_sql}",  # nosec B608 - fixed identifiers
        (oid,),
    )
    rows = cur.fetchall() or []
    return choose_owner((_owner_value(row) for row in rows), acting_account(account_id))


def visible_owner_sql(alias: str, placeholder: str = "%s") -> str:
    """SQL limiting *alias* to rows an account sees: its own and platform rows."""
    prefix = f"{alias}." if alias else ""
    return f"({prefix}owner_key = {placeholder} OR {prefix}owner_key = '')"


def is_platform_write_allowed(acting: str) -> bool:
    """Whether *acting* may change a platform row: the installation or no account."""
    return not acting or acting == DEFAULT_ACCOUNT_ID


def require_catalog_row_writable(kind: str, object_id: Any, owner_key: Any, acting: str) -> None:
    """Refuse a change to a platform row from an account other than the installation's."""
    if _clean(owner_key) == PLATFORM_OWNER and not is_platform_write_allowed(acting):
        raise PlatformCatalogWriteError(kind, _clean(object_id))


class OwnerKeyedManifests:
    """A process-wide manifest cache keyed by ``(owner_key, id)``.

    A lookup by id resolves the owner like the store does: the acting account's
    own entry, else a platform entry; with no account, the platform entry, else
    the installation account's, else the only entry. Another account's entry
    with the same id is never returned. A listing in an account holds its own and
    platform entries; with no account, every entry.
    """

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str], Any] = {}
        self._owners: dict[str, set[str]] = {}

    def clear(self) -> None:
        self._entries.clear()
        self._owners.clear()

    def put(self, owner_key: Any, object_id: Any, manifest: Any) -> None:
        owner = _clean(owner_key)
        oid = _clean(object_id)
        if not oid:
            return
        self._entries[(owner, oid)] = manifest
        self._owners.setdefault(oid, set()).add(owner)

    def get(self, object_id: Any, account_id: Any = None) -> Any:
        oid = _clean(object_id)
        owner = choose_owner(self._owners.get(oid, ()), acting_account(account_id))
        if owner is None:
            return None
        return self._entries.get((owner, oid))

    def values(self, account_id: Any = None) -> list[Any]:
        acting = acting_account(account_id)
        if not acting:
            return list(self._entries.values())
        return [
            manifest
            for (owner, _oid), manifest in self._entries.items()
            if owner in {acting, PLATFORM_OWNER}
        ]

    def ids(self, account_id: Any = None) -> list[str]:
        acting = acting_account(account_id)
        return list(
            dict.fromkeys(
                oid
                for (owner, oid) in self._entries
                if not acting or owner in {acting, PLATFORM_OWNER}
            )
        )

    def items(self) -> list[tuple[tuple[str, str], Any]]:
        """Every ``((owner_key, id), value)`` entry, whatever the acting account."""
        return list(self._entries.items())

    def __len__(self) -> int:
        return len(self._entries)


def is_catalog_id_conflict(exc: BaseException) -> bool:
    """Whether *exc* is a unique violation on an agent, skill or tool id.

    While ids stay unique across the installation (``registry_*_id_key``), a
    save of an id another account already uses fails on that key; it is the
    same conflict as an id taken in the account, never a reason to touch the
    other account's row.
    """
    if str(getattr(exc, "pgcode", "") or getattr(exc, "sqlstate", "") or "") != "23505":
        return False
    diag = getattr(exc, "diag", None)
    constraint = str(getattr(diag, "constraint_name", "") or "")
    if not constraint:
        return "registry_" in str(exc) and "_id_key" in str(exc)
    return constraint in {
        "registry_agents_agent_id_key",
        "registry_skills_skill_id_key",
        "registry_tools_tool_id_key",
        "registry_agents_pkey",
        "registry_skills_pkey",
        "registry_tools_pkey",
    }


@contextmanager
def catalog_id_conflicts_as_create_conflict(kind: str, object_id: Any) -> Iterator[None]:
    """Report an id conflict on a catalog write as a create conflict (HTTP 409)."""
    try:
        yield
    except Exception as exc:
        if not is_catalog_id_conflict(exc):
            raise
        from core.application.registry.db_store_common import RegistryCreateConflictError

        raise RegistryCreateConflictError(kind, _clean(object_id)) from exc


__all__ = [
    "CATALOG_TABLES",
    "PLATFORM_CATALOG_WRITE_MESSAGE",
    "PLATFORM_OWNER",
    "PlatformCatalogWriteError",
    "acting_account",
    "catalog_id_conflicts_as_create_conflict",
    "choose_owner",
    "is_catalog_id_conflict",
    "is_platform_write_allowed",
    "owner_account_id",
    "require_catalog_row_writable",
    "resolve_catalog_owner",
    "row_owner_key",
    "visible_owner_sql",
]
