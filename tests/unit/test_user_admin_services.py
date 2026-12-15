"""Focused tests for reusable local-auth user admin services."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.auth.password import password_hash
from core.application.auth.password_history import PasswordReuseError
from core.application.auth.user_admin import (
    UserAdminCommandService,
    UserAdminQueryService,
    UserAuditContext,
    UserCreateInput,
    UserDeleteInput,
    UserMutationResultView,
    UserPasswordUpdateInput,
    UserSelectorInput,
    UserUpdateInput,
)


@pytest.fixture(autouse=True)
def _no_company_owners(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scripted cursors here answer no owner query (ADR 0085, "Company owner")."""
    from core.application.auth import account_owner

    monkeypatch.setattr(account_owner, "owned_account_ids", lambda *_args, **_kwargs: [])


def _clear_user_login_failures(_username: str, *, bl: Any = None) -> None:
    _ = bl


class _AccountLogger:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def list_accounts(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(dict(kwargs))
        return [
            {
                "account_id": "acc.prod",
                "display_name": "Production",
                "is_active": True,
            },
            {
                "account_id": "acc.disabled",
                "display_name": "Disabled",
                "is_active": False,
            },
            {
                "id": "legacy",
                "display_name": "",
                "is_active": True,
            },
        ]


class _UserListCursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def __enter__(self) -> _UserListCursor:
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.calls.append((str(sql), tuple(params or ())))

    def fetchone(self) -> dict[str, int]:
        return {"total": 3}

    def fetchall(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "u_3",
                "username": "third@example.com",
                "display_name": "Third",
                "is_active": True,
                "must_change_password": False,
                "deleted_at": None,
                "account_id": "default",
                "roles": ["viewer"],
            }
        ]


class _UserListLogger:
    def __init__(self) -> None:
        self.cursor_obj = _UserListCursor()
        self.conn = self

    def cursor(self, *_args: Any, **_kwargs: Any) -> _UserListCursor:
        return self.cursor_obj


class _RecordingUserAdminRepository:
    def __init__(self) -> None:
        self.list_calls: list[dict[str, Any]] = []
        self.create_calls: list[dict[str, Any]] = []
        self.update_calls: list[dict[str, Any]] = []
        self.force_reset_calls: list[dict[str, Any]] = []
        self.delete_calls: list[dict[str, Any]] = []

    def list_auth_users(self, _bl: Any, **kwargs: Any):
        self.list_calls.append(dict(kwargs))
        return (
            [
                {
                    "id": "u_repo",
                    "username": "repo@example.com",
                    "roles": ["viewer"],
                }
            ],
            1,
            int(kwargs["limit"]),
            int(kwargs["offset"]),
        )

    def create_auth_user(self, _bl: Any, **kwargs: Any) -> str:
        self.create_calls.append(dict(kwargs))
        return "u_repo"

    def update_auth_user(self, _bl: Any, **kwargs: Any) -> int:
        self.update_calls.append(dict(kwargs))
        return 2

    def force_password_reset(self, _bl: Any, **kwargs: Any) -> int:
        self.force_reset_calls.append(dict(kwargs))
        return 4

    def delete_auth_user(self, _bl: Any, **kwargs: Any) -> int:
        self.delete_calls.append(dict(kwargs))
        return 3


def test_user_command_service_rejects_self_delete_before_persistence() -> None:
    repository = _RecordingUserAdminRepository()
    user = {
        "id": "u_admin",
        "username": "admin@example.com",
        "roles": ["admin"],
        "account_id": DEFAULT_ACCOUNT_ID,
    }
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: dict(user),
        log_auth_audit_event_fn=lambda *_args, **_kwargs: None,
        repository=repository,
    )
    delete_input = UserDeleteInput(
        user_id="u_admin",
        actor_user_id="u_admin",
        actor="admin@example.com",
    )

    with pytest.raises(Exception, match="own user"):
        service.delete_user(delete_input)

    assert repository.delete_calls == []


def test_user_command_service_delegates_soft_delete_and_audits_revocation() -> None:
    repository = _RecordingUserAdminRepository()
    audits: list[dict[str, Any]] = []
    user = {
        "id": "u_target",
        "username": "target@example.com",
        "roles": ["viewer"],
        "account_id": DEFAULT_ACCOUNT_ID,
    }
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: dict(user),
        log_auth_audit_event_fn=lambda _bl, **kwargs: audits.append(dict(kwargs)),
        auth_login_clear_user_failures_fn=_clear_user_login_failures,
        repository=repository,
    )

    result = service.delete_user(
        UserDeleteInput(
            user_id="u_target",
            actor_user_id="u_admin",
            actor="admin@example.com",
        ),
        audit_context=UserAuditContext(actor="admin@example.com", source="api"),
    )

    assert result.status == "deleted"
    assert result.user_id == "u_target"
    assert result.revoked_sessions == 3
    assert repository.delete_calls == [{"user_id": "u_target", "deleted_by": "admin@example.com"}]
    assert audits == [
        {
            "action": "user_delete",
            "username": "target@example.com",
            "actor": "admin@example.com",
            "status": "ok",
            "detail": {"source": "api", "revoked_sessions": 3},
        }
    ]


class _DeleteCursor:
    def __init__(self, *, total_users: int, active_admins: int, target_admin: bool) -> None:
        self.total_users = total_users
        self.active_admins = active_admins
        self.target_admin = target_admin
        self.rowcount = 0
        self.current: dict[str, Any] | None = None
        self.rows: list[dict[str, Any]] = []
        self.queries: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql: str, _params=()) -> None:
        normalized = " ".join(sql.split())
        self.queries.append(normalized)
        self.current = None
        self.rows = []
        self.rowcount = 0
        if "SELECT u.id::text AS id, u.is_active" in normalized:
            self.current = {"id": "u_target", "is_active": True}
        elif "SELECT COUNT(*) AS total FROM users WHERE deleted_at IS NULL" in normalized:
            self.current = {"total": self.total_users}
        elif "r.key AS role FROM user_account_memberships" in normalized:
            # The target's role per account (ADR 0085).
            self.rows = [{"account_id": "acc-1", "role": "admin"}] if self.target_admin else []
        elif "COUNT(*) AS total" in normalized and "AND ar.key = 'admin'" in normalized:
            # The other active administrators of the account.
            self.current = {"total": self.active_admins - 1}
        elif "UPDATE auth_sessions" in normalized:
            self.rowcount = 2

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.current


class _DeleteLogger:
    def __init__(self, cursor: _DeleteCursor) -> None:
        self.cursor_obj = cursor
        self.commits = 0
        self.rollbacks = 0
        self.autocommit = True
        self.conn = self

    def cursor(self, **_kwargs):
        return self.cursor_obj

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def _table_exists(self, _name: str) -> bool:
        return True


def test_delete_repository_rejects_last_user_without_mutation() -> None:
    from core.application.auth.user_admin.repository import delete_auth_user
    from core.application.management.errors import ServiceConflictError

    logger = _DeleteLogger(_DeleteCursor(total_users=1, active_admins=1, target_admin=True))

    with pytest.raises(ServiceConflictError, match="last user"):
        delete_auth_user(logger, user_id="u_target", deleted_by="admin@example.com")

    assert logger.commits == 0
    assert logger.rollbacks == 1
    assert not any(
        "UPDATE users SET is_active = false" in query for query in logger.cursor_obj.queries
    )


def test_delete_repository_rejects_last_active_admin() -> None:
    from core.application.auth.user_admin.repository import delete_auth_user
    from core.application.management.errors import ServiceConflictError

    logger = _DeleteLogger(_DeleteCursor(total_users=2, active_admins=1, target_admin=True))

    with pytest.raises(ServiceConflictError, match="last active administrator of an account"):
        delete_auth_user(logger, user_id="u_target", deleted_by="admin@example.com")

    assert logger.rollbacks == 1


def test_delete_repository_soft_deletes_and_revokes_auth_material() -> None:
    from core.application.auth.user_admin.repository import delete_auth_user

    logger = _DeleteLogger(_DeleteCursor(total_users=3, active_admins=2, target_admin=True))

    revoked = delete_auth_user(
        logger,
        user_id="u_target",
        deleted_by="admin@example.com",
    )

    assert revoked == 2
    assert logger.commits == 1
    sql = "\n".join(logger.cursor_obj.queries)
    assert "pg_advisory_xact_lock" in sql
    assert "UPDATE auth_sessions" in sql
    assert "UPDATE personal_access_tokens" in sql
    assert "UPDATE users SET is_active = false, deleted_at = now()" in sql
    # Soft deletion never fires the row's ON DELETE CASCADE: the assignments go here.
    assert "DELETE FROM approval_step_approvers WHERE user_id::text = %s" in sql


def test_user_update_input_rejects_blank_display_name() -> None:
    with pytest.raises(ValueError, match="display_name is required"):
        UserUpdateInput(user_id="u_repo", display_name="   ")


def test_user_query_service_lists_bounded_active_account_choices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.application.auth.user_admin.query_service as services

    logger = _AccountLogger()
    monkeypatch.setattr(services, "auth_tables_available", lambda _logger: True)

    result = UserAdminQueryService(get_logger=lambda: logger).list_accounts(limit=999)

    assert logger.calls == [{"include_inactive": False, "search": "", "limit": 200, "offset": 0}]
    assert result.total == 2
    assert [account.id for account in result.accounts] == ["acc.prod", "legacy"]
    assert result.accounts[0].display_name == "Production"
    assert result.accounts[1].display_name == "legacy"


def test_user_query_service_reports_missing_logger_as_unavailable() -> None:
    from core.application.management.errors import ServiceUnavailableError

    service = UserAdminQueryService(get_logger=lambda: None)

    with pytest.raises(ServiceUnavailableError):
        service.list_accounts()


def test_user_query_service_delegates_list_persistence_to_repository(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.application.auth.user_admin.query_service as services

    repository = _RecordingUserAdminRepository()
    logger = object()
    monkeypatch.setattr(services, "get_user_membership_map", lambda *_args, **_kwargs: {})
    service = UserAdminQueryService(
        get_logger=lambda: logger,
        auth_tables_available_fn=lambda _logger: True,
        repository=repository,
    )

    result = service.list_users(limit=7, offset=3)

    assert result.total == 1
    assert result.users[0].username == "repo@example.com"
    assert repository.list_calls == [
        {
            "search": "",
            "include_inactive": False,
            "include_deleted": False,
            "limit": 7,
            "offset": 3,
            "role": "",
            "active_filter": None,
            "managed_account_ids": None,
            "role_account_id": None,
            "member_account_id": None,
        }
    ]


def test_user_command_service_delegates_create_persistence_to_repository() -> None:
    repository = _RecordingUserAdminRepository()
    logger = object()
    resolved = {
        "id": "u_repo",
        "username": "repo@example.com",
        "password_hash": "private",
        "roles": ["viewer"],
    }
    service = UserAdminCommandService(
        get_logger=lambda: logger,
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_username_fn=lambda *_args: None,
        get_user_by_id_fn=lambda *_args: dict(resolved),
        normalize_requested_roles_fn=lambda roles: list(roles or []),
        seed_default_roles_fn=lambda _logger: None,
        password_hash_fn=lambda value: f"hash:{value}",
        log_auth_audit_event_fn=lambda *_args, **_kwargs: None,
        repository=repository,
    )

    result = service.create_user(
        UserCreateInput(
            email="repo@example.com",
            password="Password123!",
            role="viewer",
        )
    )

    assert result.user.id == "u_repo"
    assert "password_hash" not in result.user.model_dump(mode="json")
    assert repository.create_calls[0]["email"] == "repo@example.com"
    assert repository.create_calls[0]["password_hash_value"] == "hash:Password123!"
    assert repository.create_calls[0]["primary_account_id"] == DEFAULT_ACCOUNT_ID
    assert repository.create_calls[0]["requested_account_ids"] == [DEFAULT_ACCOUNT_ID]
    assert not any(key.startswith("sql_") for key in repository.create_calls[0])


@pytest.mark.parametrize("failure_mode", ("raised", "explicit"))
def test_user_creation_logs_redacted_notification_failures_without_failing_creation(
    failure_mode: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository = _RecordingUserAdminRepository()
    resolved = {
        "id": "u_repo",
        "username": "private-recipient@example.com",
        "roles": ["viewer"],
    }

    def notifier(**_kwargs: Any) -> dict[str, Any]:
        if failure_mode == "raised":
            raise RuntimeError("smtp-password=must-not-be-logged")
        return {"ok": False, "reason": "private-delivery-detail"}

    service = UserAdminCommandService(
        get_logger=lambda: object(),
        signup_notifier=notifier,
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_username_fn=lambda *_args: None,
        get_user_by_id_fn=lambda *_args: dict(resolved),
        normalize_requested_roles_fn=lambda roles: list(roles or []),
        seed_default_roles_fn=lambda _logger: None,
        password_hash_fn=lambda value: f"hash:{value}",
        log_auth_audit_event_fn=lambda *_args, **_kwargs: None,
        repository=repository,
    )

    with caplog.at_level("WARNING"):
        result = service.create_user(
            UserCreateInput(
                email="private-recipient@example.com",
                password="Password123!",
                role="viewer",
            )
        )

    assert result.status == "created"
    assert result.user.id == "u_repo"
    assert result.warnings == [
        "User created, but the welcome email was not delivered. "
        "Check the email extension's connection."
    ]
    assert "user_id=u_repo" in caplog.text
    assert "private-recipient@example.com" not in caplog.text
    assert "smtp-password" not in caplog.text
    assert "private-delivery-detail" not in caplog.text


@pytest.mark.parametrize("is_active", [True, False, None])
def test_update_user_audit_records_explicit_active_state(is_active: bool | None) -> None:
    audits: list[dict[str, Any]] = []
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: {
            "id": "u_repo",
            "username": "repo@example.com",
            "roles": ["viewer"],
        },
        log_auth_audit_event_fn=lambda _bl, **kwargs: audits.append(dict(kwargs)),
        auth_login_clear_user_failures_fn=_clear_user_login_failures,
        repository=_RecordingUserAdminRepository(),
    )

    service.update_user(
        UserUpdateInput(user_id="u_repo", display_name="Example", is_active=is_active)
    )

    detail = audits[0]["detail"]
    assert detail["changed_is_active"] is (is_active is not None)
    if is_active is None:
        assert "is_active" not in detail
    else:
        assert detail["is_active"] is is_active


def test_set_password_delegates_persistence_and_preserves_audit_semantics() -> None:
    repository = _RecordingUserAdminRepository()
    audits: list[dict[str, Any]] = []
    user = {
        "id": "u_repo",
        "username": "repo@example.com",
        "password_hash": "private",
        "roles": ["viewer"],
    }
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: dict(user),
        password_hash_fn=lambda value: f"hash:{value}",
        log_auth_audit_event_fn=lambda _bl, **kwargs: audits.append(dict(kwargs)),
        auth_login_clear_user_failures_fn=_clear_user_login_failures,
        repository=repository,
    )

    result = service.set_password(
        UserPasswordUpdateInput(
            user_id="u_repo",
            password="Password123!",
            must_change_password=True,
            revoke_sessions=True,
            actor="admin@example.com",
        ),
        audit_context=UserAuditContext(actor="admin@example.com", source="api"),
    )

    assert result.status == "password_updated"
    assert result.revoked_sessions == 2
    update = repository.update_calls[0]
    assert update["password"] == "Password123!"
    assert update["password_hasher"](update["password"]) == "hash:Password123!"
    assert repository.update_calls[0]["revoke_sessions"] is True
    assert not any(key.startswith("sql_") for key in repository.update_calls[0])
    assert audits == [
        {
            "action": "user_password_set",
            "username": "repo@example.com",
            "actor": "admin@example.com",
            "status": "ok",
            "detail": {
                "source": "api",
                "revoked_sessions": 2,
                "must_change_password": True,
            },
        }
    ]


@pytest.mark.parametrize("reuse_current", [True, False], ids=["current", "history"])
def test_admin_repository_rejects_reused_password_before_any_user_mutation(
    reuse_current: bool,
) -> None:
    from core.application.auth.user_admin.repository import update_auth_user

    # pragma: allowlist nextline secret
    new_password = "ReusedPwd-123!"
    current_hash = password_hash(new_password if reuse_current else "CurrentPwd-345!")
    older_hash = password_hash("OlderPwd-345!" if reuse_current else new_password)
    cursor = MagicMock()
    cursor.__enter__.return_value = cursor
    cursor.fetchone.return_value = (current_hash,)
    cursor.fetchall.return_value = [(older_hash,)]
    conn = MagicMock(conn=None, transaction=None, autocommit=True)
    conn.cursor.return_value = cursor
    logger = MagicMock(conn=conn)
    hasher = MagicMock()

    with pytest.raises(PasswordReuseError):
        update_auth_user(
            logger,
            user_id="u_target",
            existing_user={"username": "target@example.com", "is_active": False},
            display_name="New display name",
            is_active=True,
            password=new_password,
            password_hasher=hasher,
            must_change_password=True,
            roles=["viewer"],
            requested_account_ids=None,
            primary_account_id=None,
            revoke_sessions=True,
        )

    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    hasher.assert_not_called()
    sql = [" ".join(call.args[0].split()) for call in cursor.execute.call_args_list]
    assert (
        sql[1] == "SELECT password_hash FROM users WHERE id = %s AND deleted_at IS NULL FOR UPDATE"
    )
    assert all(not query.startswith(("UPDATE", "INSERT", "DELETE")) for query in sql)


_RELEASED_STEP = {
    "account_id": "acc-b",
    "workflow_id": "wf-invoices",
    "step_id": "review",
    "handed_to_admins": ["admin-b"],
}


def test_update_reports_released_steps_and_counts_each_revoked_session_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A removed membership ends that account's sessions; the rest end once, too."""
    from core.application.auth.user_admin import repository

    # session id -> [account, revoked]
    sessions = {"s-a": ["acc-a", False], "s-b1": ["acc-b", False], "s-b2": ["acc-b", False]}

    class _Cursor:
        rowcount = 0

        def __enter__(self) -> _Cursor:
            return self

        def __exit__(self, *_exc: object) -> bool:
            return False

        def execute(self, sql: str, _params: Any = ()) -> None:
            self.rowcount = 0
            if " ".join(sql.split()).startswith(
                "UPDATE auth_sessions SET revoked = true, updated_at = now() WHERE user_id = %s"
            ):
                active = [key for key, (_account, revoked) in sessions.items() if not revoked]
                for key in active:
                    sessions[key][1] = True
                self.rowcount = len(active)

        def fetchone(self) -> Any:
            return None

        def fetchall(self) -> list[Any]:
            return []

    cursor = _Cursor()
    conn = MagicMock(conn=None, transaction=None, autocommit=True)
    conn.cursor.return_value = cursor

    def cleanup(_cur: Any, _user: str, account: str) -> tuple[int, list[dict[str, Any]]]:
        ended = [
            key for key, (owner, revoked) in sessions.items() if owner == account and not revoked
        ]
        for key in ended:
            sessions[key][1] = True
        return len(ended), [dict(_RELEASED_STEP)]

    def sync(_bl: Any, *, user_id: str, on_membership_removed: Any, **_kwargs: Any) -> list[str]:
        on_membership_removed(cursor, user_id, "acc-b")
        return ["acc-a"]

    monkeypatch.setattr(repository, "cleanup_removed_membership", cleanup)
    monkeypatch.setattr(repository, "sync_user_account_memberships", sync)
    released: list[list[dict[str, Any]]] = []

    revoked = repository.update_auth_user(
        MagicMock(conn=conn, _table_exists=lambda _name: False),
        user_id="u_target",
        existing_user={"username": "target@example.com", "account_id": "acc-a"},
        display_name=None,
        is_active=None,
        password=None,
        must_change_password=None,
        roles=None,
        requested_account_ids=["acc-a"],
        primary_account_id="acc-a",
        revoke_sessions=True,
        on_approval_steps_released=released.append,
    )

    assert revoked == 3
    assert all(revoked_flag for _account, revoked_flag in sessions.values())
    assert released == [[_RELEASED_STEP]]


def test_update_user_audits_the_approval_steps_a_removed_membership_released() -> None:
    class _ReleasingRepository(_RecordingUserAdminRepository):
        def update_auth_user(self, _bl: Any, **kwargs: Any) -> int:
            kwargs["on_approval_steps_released"]([dict(_RELEASED_STEP)])
            return super().update_auth_user(_bl, **kwargs)

    audits: list[dict[str, Any]] = []
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: {
            "id": "u_repo",
            "username": "repo@example.com",
            "roles": ["viewer"],
        },
        log_auth_audit_event_fn=lambda _bl, **kwargs: audits.append(dict(kwargs)),
        auth_login_clear_user_failures_fn=_clear_user_login_failures,
        repository=_ReleasingRepository(),
    )

    service.update_user(UserUpdateInput(user_id="u_repo", display_name="Example"))

    assert audits[0]["detail"]["released_approval_steps"] == [_RELEASED_STEP]


def test_force_password_reset_delegates_persistence_to_repository() -> None:
    repository = _RecordingUserAdminRepository()
    user = {
        "id": "u_repo",
        "username": "repo@example.com",
        "roles": ["viewer"],
    }
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: dict(user),
        log_auth_audit_event_fn=lambda *_args, **_kwargs: None,
        auth_login_clear_user_failures_fn=_clear_user_login_failures,
        repository=repository,
    )

    result = service.force_password_reset(UserSelectorInput(user_id="u_repo"))

    assert result.revoked_sessions == 4
    assert repository.force_reset_calls == [{"user_id": "u_repo", "actor_user_id": None}]


def test_unlock_clears_shared_login_rate_limit_state() -> None:
    logger = object()
    clear_calls: list[tuple[str, Any]] = []
    user = {
        "id": "u_repo",
        "username": "repo@example.com",
        "roles": ["viewer"],
    }

    def clear_failures(username: str, *, bl: Any = None) -> None:
        clear_calls.append((username, bl))

    service = UserAdminCommandService(
        get_logger=lambda: logger,
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_id_fn=lambda *_args: dict(user),
        log_auth_audit_event_fn=lambda *_args, **_kwargs: None,
        auth_login_clear_user_failures_fn=clear_failures,
    )

    result = service.unlock_user(UserSelectorInput(user_id="u_repo"))

    assert result.status == "unlocked"
    assert clear_calls == [("repo@example.com", logger)]


def test_user_mutation_result_drops_private_authentication_fields() -> None:
    result = UserMutationResultView(
        status="updated",
        user={
            "id": "u_1",
            "username": "user@example.com",
            "password_hash": "$argon2id$must-never-leave-application",
            "roles": ["viewer"],
        },
    )

    payload = result.model_dump(mode="json")["user"]

    assert payload["id"] == "u_1"
    assert payload["username"] == "user@example.com"
    assert "password_hash" not in payload


def test_user_query_service_list_users_applies_limit_offset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.application.auth.user_admin.query_service as services

    logger = _UserListLogger()
    monkeypatch.setattr(services, "auth_tables_available", lambda _logger: True)
    monkeypatch.setattr(services, "get_user_membership_map", lambda *_args, **_kwargs: {})

    result = UserAdminQueryService(get_logger=lambda: logger).list_users(limit=1, offset=2)

    assert result.total == 3
    assert result.limit == 1
    assert result.offset == 2
    assert result.has_more is False
    sql = "\n".join(call[0] for call in logger.cursor_obj.calls)
    assert "COUNT(*)" in sql
    assert "LIMIT %s OFFSET %s" in sql
    assert logger.cursor_obj.calls[-1][1][-2:] == (1, 2)


def test_user_query_service_uses_canonical_projection_and_membership_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import core.application.auth.user_admin.query_service as services

    logger = _UserListLogger()
    monkeypatch.setattr(services, "auth_tables_available", lambda _logger: True)
    monkeypatch.setattr(services, "get_user_membership_map", lambda *_args, **_kwargs: {})

    UserAdminQueryService(get_logger=lambda: logger).list_users(managed_account_ids=["acc.prod"])

    sql = "\n".join(call[0] for call in logger.cursor_obj.calls)
    assert "u.must_change_password AS must_change_password" in sql
    assert "u.deleted_at AS deleted_at" in sql
    assert "u.account_id AS account_id" in sql
    assert "u.account_id = ANY(%s)" in sql
    assert "FROM user_account_memberships uam_scope" in sql
    # The first two parameters leave out people waiting for an invitation.
    assert logger.cursor_obj.calls[0][1][2:] == (["acc.prod"], ["acc.prod"])


def test_user_query_service_lists_only_members_of_the_named_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0085: the users page lists the people of the acting account."""
    import core.application.auth.user_admin.query_service as services

    logger = _UserListLogger()
    monkeypatch.setattr(services, "auth_tables_available", lambda _logger: True)
    monkeypatch.setattr(services, "get_user_membership_map", lambda *_args, **_kwargs: {})

    UserAdminQueryService(get_logger=lambda: logger).list_users(
        managed_account_ids=["acc.prod"], role_account_id="acc.prod", member_account_id="acc.prod"
    )

    count_sql, count_params = logger.cursor_obj.calls[0]
    assert "uam_member.account_id::text = %s" in count_sql
    assert count_params[2:] == (["acc.prod"], ["acc.prod"], "acc.prod")


def test_user_command_service_uses_fixed_canonical_repository_contract() -> None:
    repository = _RecordingUserAdminRepository()
    resolved = {
        "id": "u_repo",
        "username": "repo@example.com",
        "roles": ["viewer"],
        "account_id": "00000000-0000-0000-0000-000000000002",
        "account_ids": ["00000000-0000-0000-0000-000000000002"],
    }
    service = UserAdminCommandService(
        get_logger=lambda: object(),
        auth_tables_available_fn=lambda _logger: True,
        get_user_by_username_fn=lambda *_args: None,
        get_user_by_id_fn=lambda *_args: dict(resolved),
        normalize_requested_roles_fn=lambda roles: list(roles or []),
        seed_default_roles_fn=lambda _logger: None,
        password_hash_fn=lambda value: f"hash:{value}",
        log_auth_audit_event_fn=lambda *_args, **_kwargs: None,
        auth_login_clear_user_failures_fn=_clear_user_login_failures,
        repository=repository,
    )

    service.create_user(
        UserCreateInput(
            email="create@example.com",
            password="Password123!",
            must_change_password=True,
        )
    )
    service.set_password(
        UserPasswordUpdateInput(
            user_id="u_repo",
            password="Password456!",
            must_change_password=True,
        )
    )

    assert "auth_user_column_exists" not in repository.create_calls[0]
    assert "auth_user_column_exists" not in repository.update_calls[0]
    assert repository.update_calls[0]["requested_account_ids"] is None
    assert repository.update_calls[0]["primary_account_id"] is None
