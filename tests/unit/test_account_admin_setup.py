"""A company's administrator created by the installation administrator.

``AccountsPort.create_account_admin`` creates the person in the company with the
admin role and no usable password, stores a single-use password-setup token like a
password reset, audits it in the same transaction and answers the link once; the
link is emailed only when the installation can send email to a public URL.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from core.application.auth import account_admin_setup as setup
from core.application.auth.account_lifecycle import (
    AccountNotFoundError,
    AccountsPort,
    InstallationAdminRequiredError,
)
from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.external_sign_in_repository import UNUSABLE_PASSWORD_MARKER
from core.application.auth.password import password_reset_token_hash
from core.application.extensions.system_email import render_system_email

COMPANY = "11111111-1111-1111-1111-111111111111"
PARKED = "22222222-2222-2222-2222-222222222222"
TOKEN = "setup-token-value"
INSTALLATION_ADMIN: dict[str, Any] = {
    "id": 1,
    "username": "root-admin",
    "roles": ["admin"],
    "account_id": DEFAULT_ACCOUNT_ID,
}
COMPANY_ADMIN: dict[str, Any] = {
    "id": 2,
    "username": "acme-admin",
    "roles": ["admin"],
    "account_id": COMPANY,
}
INSTALLATION_OPERATOR: dict[str, Any] = {
    "id": 3,
    "username": "operator",
    "roles": ["operator"],
    "account_id": DEFAULT_ACCOUNT_ID,
}


class _Cursor:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn
        self._next: Any = None

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self._conn.statements.append((" ".join(sql.split()), params, self._conn.store.in_tx))
        text = " ".join(sql.split())
        if text.startswith("SELECT 1 FROM users"):
            self._next = (1,) if params[0] in self._conn.existing else None
        elif text.startswith("INSERT INTO users"):
            self._next = ("33333333-3333-3333-3333-333333333333",)
        elif text.startswith("INSERT INTO user_account_memberships"):
            self._next = (None if self._conn.missing_role else 7,)
        elif text.startswith("INSERT INTO auth_password_resets"):
            self._next = ("2026-12-27T10:00:00+00:00",)
        else:
            self._next = None

    def fetchone(self) -> Any:
        return self._next


class _Conn:
    def __init__(self, store: _Store) -> None:
        self.store = store
        self.statements: list[tuple[str, tuple[Any, ...], bool]] = []
        self.existing: set[str] = set()
        self.missing_role = False

    def cursor(self) -> _Cursor:
        return _Cursor(self)


class _Store:
    def __init__(self) -> None:
        self.rows = {
            DEFAULT_ACCOUNT_ID: {"account_id": DEFAULT_ACCOUNT_ID, "is_active": True},
            COMPANY: {"account_id": COMPANY, "display_name": "Acme Sales", "is_active": True},
            PARKED: {"account_id": PARKED, "display_name": "Parked", "is_active": False},
        }
        self.keys = {"acme-sales": COMPANY}
        self.conn = _Conn(self)
        self.in_tx = False
        self.transactions = 0
        self.audit: list[tuple[dict[str, Any], bool]] = []
        self._lock = threading.Lock()

    @contextmanager
    def account_lifecycle_transaction(self) -> Iterator[None]:
        self.transactions += 1
        with self._lock:
            self.in_tx = True
            try:
                yield
            finally:
                self.in_tx = False

    def get_account(self, account_id: str) -> dict[str, Any] | None:
        row = self.rows.get(self.keys.get(account_id, account_id))
        return dict(row) if row else None

    def log_action(self, **kwargs: Any) -> None:
        self.audit.append((kwargs, self.in_tx))


def _port(
    store: _Store,
    *,
    base: str = "https://fs.example.test",
    enabled: bool = True,
    sent: dict[str, Any] | None = None,
    outbox: list[dict[str, Any]] | None = None,
) -> AccountsPort:
    def send(**kwargs: Any) -> dict[str, Any]:
        if outbox is not None:
            outbox.append(kwargs)
        return sent if sent is not None else {"ok": True, "reason": "sent"}

    return AccountsPort(
        store=lambda: store,
        entitlement_service=lambda: None,
        public_base_url=lambda: base,
        password_setup_enabled=lambda: enabled,
        send_setup_email=send,
        new_setup_token=lambda: TOKEN,
    )


@pytest.mark.parametrize("caller", [COMPANY_ADMIN, INSTALLATION_OPERATOR, None])
def test_only_the_installation_admin_creates_a_company_admin(caller: Any) -> None:
    store = _Store()
    with pytest.raises(InstallationAdminRequiredError):
        _port(store).create_account_admin(
            COMPANY, email="new@example.com", actor="root-admin", caller=caller
        )
    assert store.transactions == 0
    assert store.conn.statements == []
    assert store.audit == []


def test_the_admin_is_created_without_a_password_with_a_setup_link() -> None:
    store = _Store()
    outbox: list[dict[str, Any]] = []

    answer = _port(store, outbox=outbox).create_account_admin(
        "acme-sales",
        email=" New.Admin@Example.com ",
        actor="root-admin",
        caller=INSTALLATION_ADMIN,
        locale="lt",
    )

    assert answer == {
        "status": "created",
        "account_id": COMPANY,
        "user_id": "33333333-3333-3333-3333-333333333333",
        "email": "new.admin@example.com",
        "role": "admin",
        "expires_at": "2026-12-27T10:00:00+00:00",
        "delivery": "email",
        "setup_link": f"https://fs.example.test/reset-password?token={TOKEN}",
    }
    statements = store.conn.statements
    assert all(in_tx for _sql, _params, in_tx in statements)
    sqls = [sql for sql, _params, _in_tx in statements]
    assert "pg_advisory_xact_lock" in sqls[0]
    users = next(params for sql, params, _ in statements if sql.startswith("INSERT INTO users"))
    assert users == (
        "new.admin@example.com",
        UNUSABLE_PASSWORD_MARKER,
        "new.admin@example.com",
        COMPANY,
    )
    membership = next(params for sql, params, _ in statements if "user_account_memberships" in sql)
    assert membership[1:] == (COMPANY, "admin")
    reset_sql, reset, _ = next(s for s in statements if "auth_password_resets" in s[0])
    assert reset[1] == password_reset_token_hash(TOKEN)
    assert TOKEN not in str(reset)
    assert reset[2] == setup.ACCOUNT_ADMIN_SETUP_LIFETIME_DAYS
    assert "account_admin_setup" in reset[4]
    assert "make_interval(days" in reset_sql
    [(event, in_tx)] = store.audit
    assert in_tx is True
    assert event["action_type"] == "auth_account_admin_create"
    assert event["agent"] == "root-admin"
    assert event["result"]["account_id"] == COMPANY
    assert event["result"]["role"] == "admin"
    assert TOKEN not in str(event)
    [mail] = outbox
    assert mail["recipient"] == "new.admin@example.com"
    assert mail["company"] == "Acme Sales"
    assert mail["setup_url"] == answer["setup_link"]
    assert mail["locale"] == "lt"


def test_without_email_the_link_is_answered_for_the_administrator() -> None:
    answer = _port(
        _Store(), sent={"ok": False, "reason": "disabled_or_unconfigured"}
    ).create_account_admin(
        COMPANY, email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
    )
    assert answer["delivery"] == "link"
    assert answer["setup_link"].endswith(f"/reset-password?token={TOKEN}")


def test_without_a_public_url_the_link_is_relative_and_not_emailed() -> None:
    outbox: list[dict[str, Any]] = []
    answer = _port(_Store(), base="", outbox=outbox).create_account_admin(
        COMPANY, email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
    )
    assert answer["setup_link"] == f"/reset-password?token={TOKEN}"
    assert answer["delivery"] == "link"
    assert outbox == []


def test_a_failing_sender_still_answers_the_link() -> None:
    store = _Store()
    port = _port(store)

    def broken(**_: Any) -> dict[str, Any]:
        raise RuntimeError("smtp down")

    port._send_setup_email = broken
    answer = port.create_account_admin(
        COMPANY, email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
    )
    assert answer["delivery"] == "link"
    assert len(store.audit) == 1


def test_an_existing_address_is_refused_as_already_existing() -> None:
    store = _Store()
    store.conn.existing.add("taken@example.com")
    with pytest.raises(setup.AccountAdminExistsError, match="already exists"):
        _port(store).create_account_admin(
            COMPANY, email="Taken@Example.com", actor="root-admin", caller=INSTALLATION_ADMIN
        )
    assert not any(sql.startswith("INSERT") for sql, _p, _t in store.conn.statements)
    assert store.audit == []


def test_a_missing_admin_role_aborts_the_creation() -> None:
    store = _Store()
    store.conn.missing_role = True
    with pytest.raises(RuntimeError):
        _port(store).create_account_admin(
            COMPANY, email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
        )
    assert store.audit == []


@pytest.mark.parametrize(
    "email", ["", "not-an-email", "ķ@example.com", "a@b", "x" * 400 + "@example.com"]
)
def test_an_invalid_address_is_refused_before_any_write(email: str) -> None:
    store = _Store()
    with pytest.raises(ValueError):
        _port(store).create_account_admin(
            COMPANY, email=email, actor="root-admin", caller=INSTALLATION_ADMIN
        )
    assert store.transactions == 0


def test_unknown_and_disabled_accounts_are_refused() -> None:
    store = _Store()
    port = _port(store)
    with pytest.raises(AccountNotFoundError):
        port.create_account_admin(
            "nope", email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
        )
    with pytest.raises(ValueError, match="disabled"):
        port.create_account_admin(
            PARKED, email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
        )
    assert store.conn.statements == []
    assert store.audit == []


def test_an_actor_is_required_and_password_setup_must_be_on() -> None:
    store = _Store()
    with pytest.raises(ValueError, match="actor"):
        _port(store).create_account_admin(
            COMPANY, email="new@example.com", actor=" ", caller=INSTALLATION_ADMIN
        )
    with pytest.raises(ValueError, match="turned off"):
        _port(store, enabled=False).create_account_admin(
            COMPANY, email="new@example.com", actor="root-admin", caller=INSTALLATION_ADMIN
        )
    assert store.transactions == 0


def test_the_setup_email_names_the_company_and_the_link() -> None:
    for locale in ("en", "lt"):
        subject, body = render_system_email(
            "account_admin_setup",
            locale=locale,
            company="Acme\nSales",
            setup_url="https://fs.example.test/reset-password?token=t",
            expires_in_days=14,
        )
        assert "\n" not in subject
        assert "Acme Sales" in subject
        assert "https://fs.example.test/reset-password?token=t" in body
        assert "14" in body
