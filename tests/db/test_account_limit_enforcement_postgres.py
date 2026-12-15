"""A lowered ``accounts`` limit on the disposable audit database (ADR 0082 section 13).

Core's own account queries (``PlatformLoggerAccountsMixin``) run in one rolled-back
transaction: the installation account and four companies created a day apart. A
lowered limit keeps the installation account and the oldest companies active,
disables the rest (rows kept) and audits each; the request-time check answers from
the same order (``count_older_active_accounts``); an ended grant changes nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest

from core.application.auth.account_lifecycle import (
    create_account_within_limit,
    enable_account_within_limit,
)
from core.application.auth.account_limit import AccountLimitError
from core.application.auth.account_limit_enforcement import (
    account_within_limit,
    disable_accounts_over_limit,
)
from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.settings.platform_contracts import CoreEntitlementService
from core.infrastructure.db.logger_extensions_accounts_accounts_mixin import (
    ACCOUNT_LIFECYCLE_LOCK_KEY,
    PlatformLoggerAccountsMixin,
)
from core.infrastructure.db.logger_extensions_accounts_common import (
    PlatformLoggerExtensionsAccountsCommonMixin,
)
from tests.db._companies import TxConnection

TENANT_ID = "00000000-0000-0000-0000-000000000001"


class _Store(PlatformLoggerAccountsMixin, PlatformLoggerExtensionsAccountsCommonMixin):
    """Core's account queries on the test transaction; audit entries are recorded."""

    def __init__(self, conn: Any) -> None:
        self.conn = TxConnection(conn)
        self._raw = conn
        self.audit: list[dict[str, Any]] = []

    def _column_exists(self, table: str, column: str) -> bool:
        return bool(
            self._raw.execute(
                """SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = %s AND column_name = %s""",
                (table, column),
            ).fetchone()
        )

    def _table_exists(self, table: str) -> bool:
        return bool(self._raw.execute("SELECT to_regclass(%s)", (f"public.{table}",)).fetchone()[0])

    @contextmanager
    def account_lifecycle_transaction(self) -> Iterator[Any]:
        # The same advisory lock as Core's, inside the rolled-back test transaction.
        self._raw.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (ACCOUNT_LIFECYCLE_LOCK_KEY,)
        )
        yield self.conn

    def log_action(self, **kwargs: Any) -> None:
        self.audit.append(kwargs)


class _Source:
    def __init__(self, limit: int | None) -> None:
        self.accounts_limit = limit

    def features_for(self, account_id: str) -> set[str]:
        return set()

    def limits_for(self, account_id: str) -> dict[str, int]:
        return {} if self.accounts_limit is None else {"accounts": self.accounts_limit}


def _service(limit: int | None) -> CoreEntitlementService:
    service = CoreEntitlementService()
    service.register_entitlement_source(_Source(limit))
    return service


@dataclass
class World:
    conn: Any
    store: _Store
    oldest: str
    second: str
    third: str
    newest: str

    def active(self) -> set[str]:
        rows = self.conn.execute("SELECT id::text FROM accounts WHERE is_active").fetchall()
        return {row[0] for row in rows}

    def exists(self, account_id: str) -> bool:
        return bool(
            self.conn.execute("SELECT 1 FROM accounts WHERE id = %s", (account_id,)).fetchone()
        )


def _company(conn: Any, label: str, days_ago: int) -> str:
    account_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active, created_at)
           VALUES (%s, %s, %s, %s, true, now() - make_interval(days => %s))""",
        (account_id, TENANT_ID, f"{label}-{account_id[:8]}", label, days_ago),
    )
    return account_id


@pytest.fixture
def world(disposable_db_conn) -> Iterator[World]:
    conn = disposable_db_conn
    with conn.transaction(force_rollback=True):
        conn.execute(
            """INSERT INTO accounts (id, tenant_id, account_key, display_name, is_active, created_at)
               VALUES (%s, %s, 'default', 'Main', true, now())
               ON CONFLICT DO NOTHING""",
            (DEFAULT_ACCOUNT_ID, TENANT_ID),
        )
        # Only this test's companies compete for the places.
        conn.execute("UPDATE accounts SET is_active = false WHERE id <> %s", (DEFAULT_ACCOUNT_ID,))
        conn.execute("UPDATE accounts SET is_active = true WHERE id = %s", (DEFAULT_ACCOUNT_ID,))
        yield World(
            conn=conn,
            store=_Store(conn),
            oldest=_company(conn, "oldest", 40),
            second=_company(conn, "second", 30),
            third=_company(conn, "third", 20),
            newest=_company(conn, "newest", 10),
        )


def test_a_lowered_limit_keeps_the_installation_and_the_oldest_companies(world: World) -> None:
    disabled = disable_accounts_over_limit(world.store, _service(3), trigger="periodic_check")

    assert [row["account_id"] for row in disabled] == [world.third, world.newest]
    assert world.active() == {DEFAULT_ACCOUNT_ID, world.oldest, world.second}
    # Disabled, never deleted.
    assert world.exists(world.third) and world.exists(world.newest)
    assert [entry["result"]["account_id"] for entry in world.store.audit] == [
        world.third,
        world.newest,
    ]
    assert {entry["agent"] for entry in world.store.audit} == {"system"}
    assert {entry["result"]["reason"] for entry in world.store.audit} == {"account_limit_exceeded"}


def test_a_limit_of_one_keeps_only_the_installation_account(world: World) -> None:
    disable_accounts_over_limit(world.store, _service(1))

    assert world.active() == {DEFAULT_ACCOUNT_ID}
    assert len(world.store.audit) == 4


def test_an_ended_grant_disables_nothing(world: World) -> None:
    assert disable_accounts_over_limit(world.store, _service(None)) == []
    assert disable_accounts_over_limit(world.store, CoreEntitlementService()) == []

    assert world.active() == {
        DEFAULT_ACCOUNT_ID,
        world.oldest,
        world.second,
        world.third,
        world.newest,
    }
    assert world.store.audit == []


def test_the_request_check_follows_the_same_order(world: World) -> None:
    service = _service(3)

    assert (
        world.store.count_older_active_accounts(
            world.newest, excluded_account_id=DEFAULT_ACCOUNT_ID
        )
        == 3
    )
    assert (
        world.store.count_older_active_accounts(
            world.oldest, excluded_account_id=DEFAULT_ACCOUNT_ID
        )
        == 0
    )
    assert account_within_limit(world.store, service, DEFAULT_ACCOUNT_ID) is True
    assert account_within_limit(world.store, service, world.oldest) is True
    assert account_within_limit(world.store, service, world.second) is True
    assert account_within_limit(world.store, service, world.third) is False
    assert account_within_limit(world.store, service, world.newest) is False
    # Without a defined limit every active company keeps working.
    assert account_within_limit(world.store, _service(None), world.newest) is True


def test_a_disabled_company_is_not_counted_and_has_no_rank(world: World) -> None:
    world.conn.execute("UPDATE accounts SET is_active = false WHERE id = %s", (world.oldest,))

    assert (
        world.store.count_older_active_accounts(
            world.oldest, excluded_account_id=DEFAULT_ACCOUNT_ID
        )
        is None
    )
    assert (
        world.store.count_older_active_accounts(
            world.newest, excluded_account_id=DEFAULT_ACCOUNT_ID
        )
        == 2
    )


def test_no_company_is_created_or_enabled_past_the_limit(world: World) -> None:
    disable_accounts_over_limit(world.store, _service(1))

    with pytest.raises(AccountLimitError) as created:
        create_account_within_limit(world.store, _service(1), account_id="acme-new")
    with pytest.raises(AccountLimitError) as enabled:
        enable_account_within_limit(world.store, _service(1), world.oldest)

    assert created.value.status_code == enabled.value.status_code == 409
    assert world.active() == {DEFAULT_ACCOUNT_ID}
    # A higher limit later enables nothing by itself.
    assert disable_accounts_over_limit(world.store, _service(5)) == []
    assert world.active() == {DEFAULT_ACCOUNT_ID}
