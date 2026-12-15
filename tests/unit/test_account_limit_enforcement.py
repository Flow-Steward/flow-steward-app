"""A lowered ``accounts`` limit disables the accounts over it (ADR 0082 section 13).

The installation account always keeps its place, then the oldest other active
accounts; the rest are disabled (never deleted) and audited with the actor
``system``. Only a limit the entitlement source defines counts: an ended grant
(no limit), a failing source or no source disables nothing and refuses nobody.
Every way to create or enable an account stays refused while the active accounts
fill the limit, also when they are already over it.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from core.application.auth.account_lifecycle import (
    AccountsPort,
    InstallationAdminRequiredError,
    create_account_within_limit,
    enable_account_within_limit,
)
from core.application.auth.account_limit import (
    ACCOUNT_LIMIT_REACHED_CODE,
    AccountLimitError,
    accounts_over_limit,
    defined_account_limit,
)
from core.application.auth.account_limit_enforcement import (
    ACCOUNT_LIMIT_ACTOR,
    ACCOUNT_LIMIT_DISABLE_REASON,
    account_within_limit,
    disable_accounts_over_limit,
)
from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.settings.platform_contracts import CoreEntitlementService

INSTALLATION_ADMIN: dict[str, Any] = {
    "id": 1,
    "username": "root-admin",
    "roles": ["admin"],
    "account_id": DEFAULT_ACCOUNT_ID,
}
ACCOUNT_ADMIN: dict[str, Any] = {
    "id": 2,
    "username": "acme-admin",
    "roles": ["admin"],
    "account_id": "acme-oldest",
}
START = datetime(2026, 1, 1, tzinfo=UTC)


class _Source:
    """An entitlement source whose ``accounts`` limit a test sets; ``None`` defines none."""

    def __init__(self, limit: int | None) -> None:
        self.accounts_limit = limit
        self.fail = False

    def features_for(self, account_id: str) -> set[str]:
        return set()

    def limits_for(self, account_id: str) -> dict[str, int]:
        if self.fail:
            raise RuntimeError("source store down")
        return {} if self.accounts_limit is None else {"accounts": self.accounts_limit}


def _service(limit: int | None) -> tuple[CoreEntitlementService, _Source]:
    service = CoreEntitlementService()
    source = _Source(limit)
    service.register_entitlement_source(source)
    return service, source


class _Store:
    """An account store with creation times, a lifecycle lock and an audit trail."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.audit: list[dict[str, Any]] = []
        self.transactions = 0
        self.in_transaction = False
        self._lock = threading.Lock()
        self.add(DEFAULT_ACCOUNT_ID, days=10)  # the installation account is not the oldest

    def add(self, account_id: str, *, days: int, active: bool = True) -> None:
        self.rows[account_id] = {
            "account_id": account_id,
            "display_name": account_id,
            "is_active": active,
            "created_at": START + timedelta(days=days),
        }

    @contextmanager
    def account_lifecycle_transaction(self) -> Iterator[None]:
        with self._lock:
            self.transactions += 1
            self.in_transaction = True
            try:
                yield None
            finally:
                self.in_transaction = False

    def list_accounts(
        self, *, include_inactive: bool = True, limit: int = 200, offset: int = 0, **_: Any
    ) -> list[dict[str, Any]]:
        rows = [dict(row) for row in self.rows.values() if include_inactive or row["is_active"]]
        return rows[offset : offset + limit]

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        row = self.rows.get(account_id)
        return dict(row) if row else None

    def create_account(
        self, *, account_id: str, display_name: str = "", is_active: bool = True
    ) -> dict[str, Any]:
        self.add(account_id, days=100, active=is_active)
        return dict(self.rows[account_id])

    def set_account_active(self, account_id: str, *, is_active: bool) -> dict[str, Any] | None:
        assert self.in_transaction, "account changes run in the lifecycle transaction"
        if account_id == DEFAULT_ACCOUNT_ID and not is_active:
            raise ValueError("Default account cannot be disabled")
        row = self.rows.get(account_id)
        if row is None:
            return None
        row["is_active"] = bool(is_active)
        return dict(row)

    def count_older_active_accounts(
        self, account_id: str, *, excluded_account_id: str = ""
    ) -> int | None:
        row = self.rows.get(account_id)
        if row is None or not row["is_active"]:
            return None
        key = (row["created_at"], account_id)
        return sum(
            1
            for other_id, other in self.rows.items()
            if other["is_active"]
            and other_id != excluded_account_id
            and (other["created_at"], other_id) < key
        )

    def log_action(self, **kwargs: Any) -> None:
        self.audit.append(kwargs)

    def active_ids(self) -> list[str]:
        return sorted(key for key, row in self.rows.items() if row["is_active"])


def _five_companies() -> _Store:
    """The installation account and four companies, created a day apart."""
    store = _Store()
    for index, name in enumerate(("acme-oldest", "acme-second", "acme-third", "acme-newest")):
        store.add(name, days=index)
    return store


# --- which accounts keep their place ------------------------------------------------


def test_the_installation_account_and_the_oldest_others_keep_their_places() -> None:
    rows = list(_five_companies().rows.values())

    over = [row["account_id"] for row in accounts_over_limit(rows, 3)]

    assert over == ["acme-third", "acme-newest"]


@pytest.mark.parametrize("limit", [1, 0])
def test_a_limit_of_one_or_zero_keeps_only_the_installation_account(limit: int) -> None:
    rows = list(_five_companies().rows.values())

    over = [row["account_id"] for row in accounts_over_limit(rows, limit)]

    assert over == ["acme-oldest", "acme-second", "acme-third", "acme-newest"]


def test_equal_creation_times_keep_the_lower_account_id() -> None:
    same = START
    rows = [
        {"account_id": "b-company", "created_at": same},
        {"account_id": "a-company", "created_at": same},
        {"account_id": DEFAULT_ACCOUNT_ID, "created_at": same},
    ]

    assert [row["account_id"] for row in accounts_over_limit(rows, 2)] == ["b-company"]


# --- the limit that counts ----------------------------------------------------------


def test_only_a_limit_a_source_defines_counts() -> None:
    defined, _ = _service(3)
    undefined, _ = _service(None)
    failing, source = _service(3)
    source.fail = True

    assert defined_account_limit(defined) == 3
    # No limit (an ended grant, or no source): not a reason to disable anything.
    assert defined_account_limit(undefined) is None
    assert defined_account_limit(CoreEntitlementService()) is None
    # A failing source is unknown, never zero.
    assert defined_account_limit(failing) is None
    assert defined_account_limit(None) is None


def test_a_service_that_cannot_tell_a_failure_from_zero_is_unknown() -> None:
    class _OldService:
        def limit(self, _account_id: str, _name: str) -> int:
            return 0

    assert defined_account_limit(_OldService()) is None


# --- disabling the accounts over a lowered limit ------------------------------------


def test_a_lowered_limit_disables_the_newest_companies_and_audits_each() -> None:
    store = _five_companies()
    service, _ = _service(3)

    disabled = disable_accounts_over_limit(store, service, trigger="periodic_check")

    assert [row["account_id"] for row in disabled] == ["acme-third", "acme-newest"]
    assert store.active_ids() == sorted([DEFAULT_ACCOUNT_ID, "acme-oldest", "acme-second"])
    # Disabled, never deleted: the data stays.
    assert set(store.rows) == {
        DEFAULT_ACCOUNT_ID,
        "acme-oldest",
        "acme-second",
        "acme-third",
        "acme-newest",
    }
    assert store.transactions == 1
    assert [entry["action_type"] for entry in store.audit] == [
        "auth_account_disable",
        "auth_account_disable",
    ]
    for entry, account_id in zip(store.audit, ("acme-third", "acme-newest"), strict=True):
        assert entry["agent"] == ACCOUNT_LIMIT_ACTOR == "system"
        assert entry["payload"] == {"username": account_id}
        assert entry["result"] == {
            "account_id": account_id,
            "reason": ACCOUNT_LIMIT_DISABLE_REASON,
            "limit": 3,
            "trigger": "periodic_check",
        }


def test_a_limit_of_one_keeps_only_the_installation_account_active() -> None:
    store = _five_companies()
    service, _ = _service(1)

    disable_accounts_over_limit(store, service)

    assert store.active_ids() == [DEFAULT_ACCOUNT_ID]
    assert len(store.audit) == 4


def test_already_disabled_companies_do_not_take_a_place() -> None:
    store = _five_companies()
    store.rows["acme-oldest"]["is_active"] = False
    service, _ = _service(3)

    disabled = disable_accounts_over_limit(store, service)

    assert [row["account_id"] for row in disabled] == ["acme-newest"]
    assert store.active_ids() == sorted([DEFAULT_ACCOUNT_ID, "acme-second", "acme-third"])


def test_a_limit_with_room_for_every_company_changes_nothing() -> None:
    store = _five_companies()
    service, _ = _service(5)

    assert disable_accounts_over_limit(store, service) == []
    assert len(store.active_ids()) == 5
    assert store.audit == []


@pytest.mark.parametrize("state", ["expired", "failing", "no_source"])
def test_an_ended_grant_or_an_unknown_limit_disables_nothing(state: str) -> None:
    store = _five_companies()
    if state == "no_source":
        service = CoreEntitlementService()
    else:
        service, source = _service(None if state == "expired" else 1)
        source.fail = state == "failing"

    assert disable_accounts_over_limit(store, service) == []
    assert len(store.active_ids()) == 5
    assert store.audit == []


def test_a_higher_limit_later_enables_nothing() -> None:
    store = _five_companies()
    service, source = _service(1)
    disable_accounts_over_limit(store, service)

    source.accounts_limit = 10
    assert disable_accounts_over_limit(store, service) == []

    # The installation administrator enables the companies they want.
    assert store.active_ids() == [DEFAULT_ACCOUNT_ID]


# --- the request-time check ---------------------------------------------------------


def test_an_active_company_over_the_limit_has_no_place() -> None:
    store = _five_companies()  # five active: the limit was lowered behind Core's back
    service, _ = _service(3)

    assert account_within_limit(store, service, DEFAULT_ACCOUNT_ID) is True
    assert account_within_limit(store, service, "acme-oldest") is True
    assert account_within_limit(store, service, "acme-second") is True
    assert account_within_limit(store, service, "acme-third") is False
    assert account_within_limit(store, service, "acme-newest") is False


def test_with_a_limit_of_one_only_the_installation_account_has_a_place() -> None:
    store = _five_companies()
    service, _ = _service(1)

    assert account_within_limit(store, service, DEFAULT_ACCOUNT_ID) is True
    assert account_within_limit(store, service, "acme-oldest") is False


@pytest.mark.parametrize("state", ["expired", "failing", "no_source", "store_fails"])
def test_an_unknown_limit_or_store_failure_keeps_every_company_working(state: str) -> None:
    store = _five_companies()
    if state == "no_source":
        service = CoreEntitlementService()
    else:
        service, source = _service(None if state == "expired" else 1)
        source.fail = state == "failing"
    if state == "store_fails":

        def broken(*_args: Any, **_kwargs: Any) -> int:
            raise RuntimeError("database down")

        store.count_older_active_accounts = broken  # type: ignore[method-assign]

    assert account_within_limit(store, service, "acme-newest") is True


def test_a_disabled_company_is_left_to_the_disabled_account_check() -> None:
    store = _five_companies()
    store.rows["acme-newest"]["is_active"] = False
    service, _ = _service(1)

    assert account_within_limit(store, service, "acme-newest") is True


# --- no way around the limit --------------------------------------------------------


def test_creating_or_enabling_is_refused_while_the_companies_are_over_the_limit() -> None:
    store = _five_companies()
    store.add("acme-parked", days=-5, active=False)
    service, _ = _service(3)  # five active, three allowed

    with pytest.raises(AccountLimitError) as created:
        create_account_within_limit(store, service, account_id="acme-new")
    with pytest.raises(AccountLimitError) as enabled:
        enable_account_within_limit(store, service, "acme-parked")

    for refusal in (created.value, enabled.value):
        assert refusal.status_code == 409
        assert refusal.code == ACCOUNT_LIMIT_REACHED_CODE
        assert refusal.limit == 3 and refusal.active == 5
    assert "acme-new" not in store.rows
    assert store.rows["acme-parked"]["is_active"] is False


def test_at_a_limit_of_one_no_second_company_can_be_created_or_enabled() -> None:
    store = _Store()
    store.add("acme-parked", days=1, active=False)
    service, _ = _service(1)

    with pytest.raises(AccountLimitError):
        create_account_within_limit(store, service, account_id="acme-new")
    with pytest.raises(AccountLimitError):
        enable_account_within_limit(store, service, "acme-parked")
    assert store.active_ids() == [DEFAULT_ACCOUNT_ID]


# --- the port a module calls when its entitlement source changed --------------------


def _port(store: _Store, service: CoreEntitlementService) -> AccountsPort:
    return AccountsPort(store=lambda: store, entitlement_service=lambda: service)


def test_the_port_disables_the_companies_over_a_lowered_limit() -> None:
    store = _five_companies()
    service, _ = _service(2)

    disabled = _port(store, service).disable_accounts_over_limit(caller=INSTALLATION_ADMIN)

    assert [row["account_id"] for row in disabled] == [
        "acme-second",
        "acme-third",
        "acme-newest",
    ]
    assert store.active_ids() == sorted([DEFAULT_ACCOUNT_ID, "acme-oldest"])
    assert {entry["result"]["trigger"] for entry in store.audit} == {"entitlement_change"}
    assert {entry["agent"] for entry in store.audit} == {"system"}


def test_the_port_refuses_anyone_but_the_installation_administrator() -> None:
    store = _five_companies()
    service, _ = _service(1)

    with pytest.raises(InstallationAdminRequiredError):
        _port(store, service).disable_accounts_over_limit(caller=ACCOUNT_ADMIN)

    assert len(store.active_ids()) == 5
    assert store.audit == []


# --- the control role's pass ----------------------------------------------------------


def test_the_control_role_checks_the_limit_with_its_identity_store(monkeypatch) -> None:
    from unittest.mock import MagicMock

    from core.application.auth import account_limit_enforcement
    from core.entrypoints.cli import control_process
    from core.infrastructure.runtime.control.config import ControlConfig

    store = _five_companies()
    service, _ = _service(1)
    monkeypatch.setattr(control_process, "_CONTROL_ENTITLEMENT_SERVICE", service)
    calls: list[tuple[Any, Any, str]] = []
    real = account_limit_enforcement.disable_accounts_over_limit

    def recording(bl: Any, entitlement_service: Any, *, trigger: str = "") -> Any:
        calls.append((bl, entitlement_service, trigger))
        return real(bl, entitlement_service, trigger=trigger)

    monkeypatch.setattr(account_limit_enforcement, "disable_accounts_over_limit", recording)
    scan_fns = control_process._build_control_scan_fns(
        stores={"identity": store, "connection": MagicMock()},
        cfg=ControlConfig.from_env(),
        artifact_plane=object(),
    )

    assert scan_fns["account_limit"]() == {"disabled_accounts": 4}
    assert calls == [(store, service, "periodic_check")]
    assert store.active_ids() == [DEFAULT_ACCOUNT_ID]
