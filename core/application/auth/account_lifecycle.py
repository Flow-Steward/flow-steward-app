"""Creating, enabling, disabling and listing accounts (ADR 0082 section 8).

Accounts are installation-wide: only an installation administrator
(:mod:`core.application.auth.installation_admin`) manages them. Creating an
account and enabling a disabled one both take a place under the ``accounts``
limit (:mod:`core.application.auth.account_limit`).

Counting the active accounts and writing the new or enabled one is a single
decision. Each write runs inside the store's ``account_lifecycle_transaction()``:
one database transaction that holds an advisory lock until it commits, so two
requests racing for the last place are serialized and the second one sees the
first one's account. A store without that transaction cannot serialize the
decision, so the write is refused as if the limit could not be read.

The same functions serve Core's account routes and :class:`AccountsPort`, the
port platform modules receive as ``container.accounts``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

from core.application.auth.account_limit import (
    account_limit_unavailable,
    require_account_creation_allowed,
)
from core.application.auth.audit import log_auth_audit_event
from core.application.auth.external_session_revocation import (
    revoke_external_sign_in_grants_of_account,
)
from core.application.auth.installation_admin import (
    INSTALLATION_ACCOUNT_ID,
    INSTALLATION_ADMIN_REQUIRED_MESSAGE,
    acting_account_id,
    is_installation_admin,
)

#: Page size used to count the active accounts.
ACCOUNT_COUNT_PAGE = 2000


class InstallationAdminRequiredError(PermissionError):
    """The caller is not an installation administrator."""


class AccountNotFoundError(LookupError):
    """No account has this id."""


class AccountAlreadyExistsError(ValueError):
    """An account with this id already exists."""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _uuid_text(value: Any) -> str | None:
    try:
        return str(UUID(_text(value)))
    except ValueError:
        return None


def count_active_accounts(store: Any) -> int:
    """How many active accounts exist; raises when they cannot be listed."""
    list_accounts = getattr(store, "list_accounts", None)
    if not callable(list_accounts):
        raise RuntimeError("accounts cannot be listed")
    total = 0
    offset = 0
    while True:
        page = list_accounts(
            include_inactive=False, search="", limit=ACCOUNT_COUNT_PAGE, offset=offset
        )
        if not isinstance(page, list):
            raise RuntimeError("accounts cannot be listed")
        total += len(page)
        if len(page) < ACCOUNT_COUNT_PAGE:
            return total
        offset += ACCOUNT_COUNT_PAGE


def _lifecycle(store: Any) -> AbstractContextManager[Any]:
    begin = getattr(store, "account_lifecycle_transaction", None)
    if not callable(begin):
        raise account_limit_unavailable("account changes cannot be serialized")
    return begin()


def _require_place(store: Any, entitlement_service: Any, acting_account: str) -> None:
    require_account_creation_allowed(
        entitlement_service,
        lambda: count_active_accounts(store),
        account_id=acting_account or INSTALLATION_ACCOUNT_ID,
    )


#: Called inside the lifecycle transaction with the written account, e.g. to audit it.
OnWritten = Callable[[dict[str, Any]], None]
#: Called with the pinned connection only when a new account id was generated.
OnAccountCreated = Callable[[Any, Any, str], None]


def create_account_within_limit(
    store: Any,
    entitlement_service: Any,
    *,
    account_id: str,
    display_name: str = "",
    is_active: bool = True,
    acting_account: str = INSTALLATION_ACCOUNT_ID,
    on_written: OnWritten | None = None,
    on_account_created: OnAccountCreated | None = None,
) -> dict[str, Any] | None:
    """Create an account if the limit leaves a place; count and insert are one decision.

    Raises :class:`~core.application.auth.account_limit.AccountLimitError` (409 at the
    limit, 503 when it cannot be checked), :class:`AccountAlreadyExistsError`, or
    ``ValueError`` for an invalid id. ``None`` means the store has no accounts table.
    """
    with _lifecycle(store) as conn:
        _require_place(store, entitlement_service, acting_account)
        try:
            account = store.create_account(
                account_id=account_id,
                display_name=display_name,
                is_active=bool(is_active),
            )
        except ValueError as exc:
            if "already exists" in str(exc).lower():
                raise AccountAlreadyExistsError(str(exc)) from exc
            raise
        if account:
            if on_account_created is not None and _uuid_text(account_id) is None:
                generated_id = _uuid_text(account.get("account_id"))
                if generated_id is not None:
                    on_account_created(conn, entitlement_service, generated_id)
            if on_written is not None:
                on_written(dict(account))
        return account


def enable_account_within_limit(
    store: Any,
    entitlement_service: Any,
    account_id: str,
    *,
    acting_account: str = INSTALLATION_ACCOUNT_ID,
    on_written: OnWritten | None = None,
) -> dict[str, Any] | None:
    """Enable a disabled account if the limit leaves a place.

    An account that is already active is returned unchanged, without a limit check
    and without ``on_written``. ``None`` means no such account.
    """
    with _lifecycle(store):
        current = store.get_account(account_id)
        if not current:
            return None
        if bool(dict(current).get("is_active")):
            return dict(current)
        _require_place(store, entitlement_service, acting_account)
        account = store.set_account_active(account_id, is_active=True)
        if account and on_written is not None:
            on_written(dict(account))
        return account


def disable_account(
    store: Any, account_id: str, *, on_written: OnWritten | None = None
) -> dict[str, Any] | None:
    """Disable an account, freeing its place; ``None`` means no such account.

    The installation account cannot be disabled (``ValueError`` from the store).
    """
    with _lifecycle(store):
        account = store.set_account_active(account_id, is_active=False)
        if account:
            _revoke_external_sign_in(store, dict(account).get("account_id") or account_id)
        if account and on_written is not None:
            on_written(dict(account))
        return account


def _revoke_external_sign_in(store: Any, account_id: Any) -> None:
    """A disabled account's external sessions and their people's tokens end with it
    (ADR 0083), in the lifecycle transaction. A store without a connection has none."""
    conn = getattr(store, "conn", None)
    if conn is None:
        return
    with conn.cursor() as cur:
        revoke_external_sign_in_grants_of_account(cur, account_id)


def rename_account(
    store: Any, account_id: str, *, display_name: str, on_written: OnWritten | None = None
) -> dict[str, Any] | None:
    """Change an account's display name; ``None`` means no such account."""
    with _lifecycle(store):
        account = store.update_account(account_id, display_name=display_name)
        if account and on_written is not None:
            on_written(dict(account))
        return account


def _user_counts(store: Any) -> dict[str, int] | None:
    count = getattr(store, "count_users_by_account", None)
    if not callable(count):
        return None
    return {str(key): int(value) for key, value in (count() or {}).items()}


StoreFactory = Callable[[], Any]


class AccountsPort:
    """Core's accounts port for platform modules (``container.accounts``, ADR 0082).

    Accounts are installation-wide, so every call takes the module route's
    authenticated principal as the keyword ``caller`` and refuses, with
    :class:`InstallationAdminRequiredError` (a ``PermissionError``; the module
    answers 403), anyone who is not an installation administrator, whatever rule
    guards the module route. ``remove_member`` and ``notify_access_granted`` act on
    one person of one account and follow Users & access's rules instead: the caller
    must manage that account (the installation administrator manages every one).

    Writes go through the same functions as Core's account routes, so the
    ``accounts`` limit and the lifecycle lock are the same. The port writes the
    audit event itself, inside the same transaction as the change (category
    ``auth``; actions ``account_create``, ``account_update``, ``account_disable``,
    ``account_enable``, ``account_admin_create``); ``created_by`` or ``actor`` names
    who made it. A module does not write a second one.

    ``disable_accounts_over_limit`` enforces a limit the entitlement source lowered
    (ADR 0082 section 13).

    Refusals: :class:`~core.application.auth.account_limit.AccountLimitError`
    (``status_code`` 409 or 503, ``payload()`` for the body); ``LookupError``
    (:class:`AccountNotFoundError`) for an unknown account; ``ValueError`` for an
    invalid id or name, an empty ``created_by`` or ``actor``, disabling the
    installation account, and a duplicate id (:class:`AccountAlreadyExistsError`,
    whose message says "already exists").
    """

    def __init__(
        self,
        store: StoreFactory,
        entitlement_service: Callable[[], Any],
        *,
        on_account_created: OnAccountCreated | None = None,
        public_base_url: Callable[[], str] | None = None,
        password_setup_enabled: Callable[[], bool] | None = None,
        send_setup_email: Callable[..., Mapping[str, Any]] | None = None,
        new_setup_token: Callable[[], str] | None = None,
        set_member_role: Callable[..., Mapping[str, Any]] | None = None,
        remove_member: Callable[..., Mapping[str, Any]] | None = None,
        notify_access_granted: Callable[..., int] | None = None,
    ) -> None:
        self._store = store
        self._set_member_role = set_member_role
        self._remove_member = remove_member
        self._notify_access_granted = notify_access_granted
        self._entitlement_service = entitlement_service
        self._on_account_created = on_account_created
        self._public_base_url = public_base_url
        self._password_setup_enabled = password_setup_enabled
        self._send_setup_email = send_setup_email
        self._new_setup_token = new_setup_token

    @staticmethod
    def _require_installation_admin(caller: Any) -> None:
        if not is_installation_admin(caller):
            raise InstallationAdminRequiredError(INSTALLATION_ADMIN_REQUIRED_MESSAGE)

    @staticmethod
    def _actor(actor: Any, name: str) -> str:
        text = _text(actor)
        if not text:
            raise ValueError(f"{name} is required")
        return text

    @staticmethod
    def _account_id(account_id: Any) -> str:
        text = _text(account_id)
        if not text:
            raise ValueError("account_id is required")
        return text

    def _store_or_fail(self) -> Any:
        store = self._store()
        if store is None:
            raise RuntimeError("the account store is not available")
        return store

    @staticmethod
    def _audit(store: Any, action: str, account_id: str, actor: str, **detail: Any) -> OnWritten:
        def write(account: dict[str, Any]) -> None:
            log_auth_audit_event(
                store,
                action=action,
                username=account_id,
                actor=actor,
                detail={"account_id": _text(account.get("account_id")) or account_id, **detail},
            )

        return write

    def list_accounts(self, *, include_inactive: bool = True, caller: Any) -> list[dict[str, Any]]:
        """Every account: ``account_id``, ``display_name``, ``is_active``, ``user_count``,
        ``created_at``, ``updated_at``. ``user_count`` is ``None`` when it cannot be read.
        """
        self._require_installation_admin(caller)
        store = self._store_or_fail()
        rows: list[dict[str, Any]] = []
        offset = 0
        while True:
            page = store.list_accounts(
                include_inactive=bool(include_inactive),
                search="",
                limit=ACCOUNT_COUNT_PAGE,
                offset=offset,
            )
            page = [dict(row) for row in page or () if isinstance(row, Mapping)]
            rows.extend(page)
            if len(page) < ACCOUNT_COUNT_PAGE:
                break
            offset += ACCOUNT_COUNT_PAGE
        counts = _user_counts(store)
        for row in rows:
            row["user_count"] = (
                None if counts is None else counts.get(_text(row.get("account_id")), 0)
            )
        return rows

    def create_account(
        self,
        account_id: str,
        /,
        *,
        display_name: str = "",
        is_active: bool = True,
        created_by: str,
        caller: Any,
    ) -> dict[str, Any]:
        """Create an account within the ``accounts`` limit."""
        self._require_installation_admin(caller)
        actor = self._actor(created_by, "created_by")
        normalized = self._account_id(account_id)
        store = self._store_or_fail()
        account = create_account_within_limit(
            store,
            self._entitlement_service(),
            account_id=normalized,
            display_name=_text(display_name),
            is_active=bool(is_active),
            acting_account=acting_account_id(caller),
            on_account_created=self._on_account_created,
            on_written=self._audit(
                store, "account_create", normalized, actor, is_active=bool(is_active)
            ),
        )
        if not account:
            raise RuntimeError("the account could not be created")
        return dict(account)

    def rename_account(
        self, account_id: str, /, *, display_name: str, actor: str, caller: Any
    ) -> dict[str, Any]:
        """Change an account's display name."""
        self._require_installation_admin(caller)
        who = self._actor(actor, "actor")
        normalized = self._account_id(account_id)
        name = _text(display_name)
        if not name:
            raise ValueError("display_name is required")
        store = self._store_or_fail()
        account = rename_account(
            store,
            normalized,
            display_name=name,
            on_written=self._audit(store, "account_update", normalized, who, display_name=name),
        )
        if not account:
            raise AccountNotFoundError(f"Account {normalized!r} was not found")
        return dict(account)

    def enable_account(self, account_id: str, /, *, actor: str, caller: Any) -> dict[str, Any]:
        """Enable a disabled account within the ``accounts`` limit; no-op when active."""
        self._require_installation_admin(caller)
        who = self._actor(actor, "actor")
        normalized = self._account_id(account_id)
        store = self._store_or_fail()
        account = enable_account_within_limit(
            store,
            self._entitlement_service(),
            normalized,
            acting_account=acting_account_id(caller),
            on_written=self._audit(store, "account_enable", normalized, who),
        )
        if not account:
            raise AccountNotFoundError(f"Account {normalized!r} was not found")
        return dict(account)

    def disable_account(
        self, account_id: str, /, *, actor: str, reason: str = "", caller: Any
    ) -> dict[str, Any]:
        """Disable an account; its place under the limit is freed."""
        self._require_installation_admin(caller)
        who = self._actor(actor, "actor")
        normalized = self._account_id(account_id)
        store = self._store_or_fail()
        account = disable_account(
            store,
            normalized,
            on_written=self._audit(store, "account_disable", normalized, who, reason=_text(reason)),
        )
        if not account:
            raise AccountNotFoundError(f"Account {normalized!r} was not found")
        return dict(account)

    def disable_accounts_over_limit(self, *, caller: Any) -> list[dict[str, Any]]:
        """Disable the active accounts a lowered ``accounts`` limit leaves no place for.

        For the module whose entitlement source just changed (a new grant stored), so
        the change is enforced at once instead of at the control role's next pass.
        The installation account and the oldest other active accounts keep their
        places; each disabled account is audited with the actor ``system``
        (:mod:`core.application.auth.account_limit_enforcement`). Only a limit the
        source defines counts: without one nothing is disabled. Returns the
        disabled accounts.
        """
        from core.application.auth.account_limit_enforcement import (
            disable_accounts_over_limit,
        )

        self._require_installation_admin(caller)
        return disable_accounts_over_limit(
            self._store_or_fail(),
            self._entitlement_service(),
            trigger="entitlement_change",
        )

    def create_account_admin(
        self,
        account_id: str,
        /,
        *,
        email: str,
        actor: str,
        caller: Any,
        locale: str = "",
    ) -> dict[str, Any]:
        """Make ``email`` a new administrator of an active account, with a setup link.

        The person is created in the account with the ``admin`` role and no usable
        password, and gets a single-use link to Core's password page, where they
        choose their own password (:mod:`core.application.auth.account_admin_setup`).
        Nobody else sets or sees a password.

        The answer carries ``setup_link`` once, for the installation administrator to
        deliver; it is also sent by system email when the installation can send email
        and has a public URL (``delivery`` is then ``"email"``, else ``"link"``). A
        relative ``setup_link`` means no public URL is configured: the caller resolves
        it against the origin it serves.

        Refusals: ``ValueError`` for an invalid email address, a disabled account, an
        installation where local password sign-in or password reset is turned off,
        and an address that belongs to someone already
        (:class:`~core.application.auth.account_admin_setup.AccountAdminExistsError`,
        "already exists"); ``LookupError`` for an unknown account. The audit entry
        ``account_admin_create`` is written in the change's transaction.
        """
        from core.application.auth import account_admin_setup as setup
        from core.application.auth.user_admin.account_invitations import invited_address
        from core.application.management.errors import ServiceValidationError

        self._require_installation_admin(caller)
        who = self._actor(actor, "actor")
        normalized = self._account_id(account_id)
        try:
            _typed, address = invited_address(email)
        except ServiceValidationError as exc:
            raise ValueError(str(exc)) from exc
        if self._password_setup_enabled is not None and not self._password_setup_enabled():
            raise ValueError(
                "Password sign-in or password reset is turned off in this installation, "
                "so a new administrator cannot choose a password"
            )
        store = self._store_or_fail()
        token = (self._new_setup_token or setup.new_setup_token)()
        with _lifecycle(store):
            current = store.get_account(normalized)
            if not current:
                raise AccountNotFoundError(f"Account {normalized!r} was not found")
            account = dict(current)
            if not bool(account.get("is_active")):
                raise ValueError("The account is disabled: enable it first")
            target = _text(account.get("account_id")) or normalized
            with store.conn.cursor() as cur:
                created = setup.insert_account_admin(
                    cur,
                    account_id=target,
                    email=address,
                    token_hash=setup.setup_token_hash(token),
                    requested_by=who,
                )
            log_auth_audit_event(
                store,
                action="account_admin_create",
                username=address,
                actor=who,
                detail={
                    "account_id": target,
                    "user_id": created["user_id"],
                    "role": "admin",
                    "expires_at": created["expires_at"],
                },
            )
        base = _text(self._public_base_url() if self._public_base_url is not None else "")
        link = setup.password_setup_link(base, token)
        emailed = False
        if base:
            sender = self._send_setup_email
            if sender is None:
                from core.application.extensions.system_email import (
                    send_account_admin_setup_email as sender,
                )
            try:
                delivery = sender(
                    recipient=address,
                    company=_text(account.get("display_name")) or target,
                    setup_url=link,
                    expires_in_days=setup.ACCOUNT_ADMIN_SETUP_LIFETIME_DAYS,
                    locale=locale,
                )
            except Exception:
                delivery = {"ok": False}
            emailed = bool((delivery or {}).get("ok"))
        return {
            "status": "created",
            "account_id": target,
            "user_id": created["user_id"],
            "email": address,
            "role": "admin",
            "expires_at": created["expires_at"],
            "delivery": "email" if emailed else "link",
            "setup_link": link,
        }

    def set_member_role(
        self,
        account_id: str,
        user_id: str,
        /,
        *,
        role: str,
        actor: str,
        caller: Any,
    ) -> dict[str, Any]:
        """Give a person a system role (``viewer``, ``operator`` or ``admin``) in an account.

        The change goes through Core's user administration, so every rule of Users &
        access applies (the caller's managed accounts, nobody changes their own role,
        the owner, the last administrator) and it is audited there. Refusals:
        ``PermissionError``, ``LookupError`` or ``ValueError`` as that service refuses.
        """
        self._require_installation_admin(caller)
        who = self._actor(actor, "actor")
        normalized = self._account_id(account_id)
        wanted = _text(role).lower()
        if wanted not in {"viewer", "operator", "admin"}:
            raise ValueError("The role must be viewer, operator or admin")
        if self._set_member_role is None:
            raise RuntimeError("user administration is not available")
        return dict(
            self._set_member_role(
                account_id=normalized,
                user_id=_text(user_id),
                role=wanted,
                actor=who,
                caller=caller,
            )
            or {}
        )

    def remove_member(
        self,
        account_id: str,
        user_id: str,
        /,
        *,
        actor: str,
        caller: Any,
        keep_only_membership: bool = False,
    ) -> dict[str, Any]:
        """Remove a person from an account as Users & access removes them.

        Unlike the other calls this one follows Users & access's own rules rather than
        requiring the installation administrator: the caller must manage the account
        (an administrator there, or the installation administrator),
        nobody removes themselves, the owner and the last administrator stay. What the
        person held there (place roles, approver assignments, tokens) goes; their
        sign-in sessions there move to their next company, where the bell tells them
        (ADR 0085 §4). With ``keep_only_membership`` the person's only membership stays
        without a role instead of being refused (the answer then carries
        ``"kept_without_role": true``). Refusals: ``PermissionError``,
        ``LookupError`` or ``ValueError`` as that service refuses.
        """
        who = self._actor(actor, "actor")
        normalized = self._account_id(account_id)
        if self._remove_member is None:
            raise RuntimeError("user administration is not available")
        return dict(
            self._remove_member(
                account_id=normalized,
                user_id=_text(user_id),
                actor=who,
                caller=caller,
                keep_only_membership=bool(keep_only_membership),
            )
            or {}
        )

    def notify_access_granted(
        self, account_id: str, user_id: str, /, *, role: str, caller: Any
    ) -> int:
        """Tell a person in the bell: "You now have access to <Company> as <Role>."

        For a module that gave the person a role in a company it manages through
        another port. The caller must manage the account (Users & access's rule);
        ``role`` is a system role key or a role's own name. Answers how many messages
        were written; a refusal is a ``PermissionError``.
        """
        normalized = self._account_id(account_id)
        if self._notify_access_granted is None:
            return 0
        return int(
            self._notify_access_granted(
                account_id=normalized, user_id=_text(user_id), role=_text(role), caller=caller
            )
            or 0
        )

    def _active_account(self, store: Any, account_id: Any) -> dict[str, Any]:
        normalized = self._account_id(account_id)
        current = store.get_account(normalized)
        if not current:
            raise AccountNotFoundError(f"Account {normalized!r} was not found")
        account = dict(current)
        if not bool(account.get("is_active")):
            raise ValueError("The account is disabled: enable it first")
        account["account_id"] = _text(account.get("account_id")) or normalized
        return account

    def invite_member(
        self,
        account_id: str,
        /,
        *,
        email: str,
        role: str,
        actor: str,
        caller: Any,
        link_base: str = "",
        locale: str = "",
    ) -> dict[str, Any]:
        """Invite ``email`` to an active account with the account role ``role``.

        The invitation is Core's own (ADR 0085, ``account_invitations``): the person
        joins only by accepting its single-use link, the answer never says whether the
        address belongs to someone, one pending invitation per company and address
        (a renewed one replaces the old link), and it expires. It names the caller as
        its inviter. The installation administrator, who already creates company
        administrators, invites into any active company without being an
        administrator there: Core keeps an invitation open while its inviter is an
        active administrator of the company or of the installation account (ADR 0085,
        2026-12-16 amendment). The company's administrators see and may cancel it like
        their own. ``role`` is ``admin``, ``operator`` or ``viewer``.

        The answer is the invitation service's: ``delivery`` is ``"email"`` when system
        email sent the link, else ``"link"`` with ``invitation_link`` shown once for the
        caller to deliver. ``link_base`` is the origin the link points to when no public
        URL is configured. Refusals: :class:`InstallationAdminRequiredError` for anyone
        but the installation administrator, ``LookupError`` for an unknown account,
        ``ValueError`` for a disabled account, an invalid address or role; the
        invitation service's own refusals (too many invitations, storage unavailable)
        keep its ``status_code``. The audit entry ``account_member_invite`` is written
        by the invitation service, naming the inviter.
        """
        from core.application.auth.user_admin.account_invitations import (
            AccountInvitationService,
        )
        from core.application.management.errors import ServiceValidationError

        self._require_installation_admin(caller)
        who = self._actor(actor, "actor")
        store = self._store_or_fail()
        account = self._active_account(store, account_id)
        target = account["account_id"]
        inviter = _text(caller.get("id")) if isinstance(caller, Mapping) else ""
        if not inviter:
            raise InstallationAdminRequiredError("The installation administrator has no id")
        base = _text(link_base) or _text(
            self._public_base_url() if self._public_base_url is not None else ""
        )
        try:
            return dict(
                AccountInvitationService(get_logger=lambda: store).invite(
                    email=email,
                    role=role,
                    account_id=target,
                    managed_account_ids=[target],
                    admin_user_id=inviter,
                    actor=who,
                    link_base=base,
                    locale=locale,
                )
            )
        except ServiceValidationError as exc:
            raise ValueError(exc.message) from exc

    def open_invitations(self, account_id: str, /, *, caller: Any) -> list[dict[str, Any]]:
        """The account's open invitations: ``id``, ``email``, ``role``, ``invited_by``,
        ``created_at``, ``expires_at`` (never a link). Installation administrators only."""
        from core.application.auth.user_admin.account_invitations import sent_invitations

        self._require_installation_admin(caller)
        store = self._store_or_fail()
        target = self._account_id(account_id)
        with store.conn.cursor() as cur:
            return [dict(row) for row in sent_invitations(cur, target)]


__all__ = [
    "ACCOUNT_COUNT_PAGE",
    "AccountAlreadyExistsError",
    "AccountNotFoundError",
    "AccountsPort",
    "InstallationAdminRequiredError",
    "count_active_accounts",
    "create_account_within_limit",
    "disable_account",
    "enable_account_within_limit",
    "rename_account",
]
