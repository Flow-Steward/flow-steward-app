from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.application.management.errors import (
    ServiceConflictError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.management.scope import ScopeContext
from core.infrastructure.db import project_connection_store
from core.infrastructure.db.db_pool import transaction_connection

from .lifecycle_ports import require_project_access
from .oauth_connection_runtime_config import runtime_connection_config

#: The code of an unapproved catalog-secret configuration (ADR 0057), kept on the
#: error so a page can offer the approval control instead of a raw failure.
UNAPPROVED_CONFIGURATION_CODE = "secret_configuration_unapproved"


def _browser_oauth_configuration(bl: Any, *, connection: dict[str, Any]) -> dict[str, str]:
    """Project only manifest-declared, non-secret OAuth configuration to a browser action."""
    from core.application.extensions.oauth_repository import ExtensionOAuthRepository
    from core.application.extensions.workflow_install_contract import (
        resolve_release_extension_contract,
    )

    conn = getattr(bl, "conn", None)
    install_loader = getattr(bl, "get_extension_install_for_operator", None)
    project_loader = getattr(bl, "get_project", None)
    if conn is None or not callable(install_loader) or not callable(project_loader):
        return {}
    project = project_loader(str(connection.get("project_id") or "").strip())
    if not isinstance(project, dict):
        return {}
    tenant_id = str(project.get("tenant_id") or "").strip()
    account_id = str(connection.get("account_id") or "").strip()
    install_id = str(connection.get("extension_install_id") or "").strip()
    provider_id = str(connection.get("oauth_provider_id") or "").strip()
    configuration_id = str(connection.get("oauth_configuration_id") or "").strip()
    if not all((tenant_id, account_id, install_id, provider_id, configuration_id)):
        return {}
    install = install_loader(install_id, account_id=account_id)
    install = dict(install) if isinstance(install, dict) else {}
    extension_id = str(connection.get("extension_id") or "").strip()
    release_id = str(install.get("release_id") or "").strip()
    if not release_id or str(install.get("extension_id") or "").strip() != extension_id:
        return {}
    manifest = dict(install.get("compiled_manifest") or {})
    # An installed release keeps the contract as its manifest wrote it; only some
    # descriptors carry the normalized copy, so read it the way every consumer does.
    contract = resolve_release_extension_contract(
        release_id=release_id,
        descriptor_sha256=str(install.get("descriptor_sha256") or "").strip().lower(),
        descriptor=manifest,
    )
    provider = next(
        (
            row
            for row in contract.get("oauth_providers") or []
            if isinstance(row, dict) and str(row.get("provider_id") or "").strip() == provider_id
        ),
        {},
    )
    allowed = {
        str(field.get("field_id") or "").strip()
        for field in provider.get("credential_fields") or []
        if isinstance(field, dict)
        and field.get("browser_exposable") is True
        and field.get("secret") is False
    }
    if not allowed:
        return {}
    configuration = ExtensionOAuthRepository(conn).get_configuration_for_scope(
        tenant_id=tenant_id,
        account_id=account_id,
        project_id=str(connection.get("project_id") or "").strip(),
        extension_install_id=install_id,
        extension_id=str(connection.get("extension_id") or "").strip(),
        provider_id=provider_id,
        configuration_id=configuration_id,
    )
    configuration = dict(configuration) if isinstance(configuration, dict) else {}
    expected_scope = {
        "tenant_id": tenant_id,
        "account_id": account_id,
        "project_id": str(connection.get("project_id") or "").strip(),
        "extension_install_id": install_id,
        "extension_id": extension_id,
        "extension_release_id": release_id,
        "provider_id": provider_id,
        "configuration_id": configuration_id,
    }
    if not all(
        str(configuration.get(key) or "").strip() == expected
        for key, expected in expected_scope.items()
    ):
        return {}
    values = (
        dict(configuration.get("non_secret_config") or {})
        if isinstance(configuration.get("non_secret_config"), dict)
        else {}
    )
    return {
        field_id: value
        for field_id, value in values.items()
        if field_id in allowed and isinstance(value, str)
    }


def _resolve_extension_owned_oauth_runtime(
    bl: Any,
    *,
    connection: dict[str, Any],
    get_project_by_id: Callable[[str], Any] | None = None,
) -> dict[str, str]:
    from contextlib import contextmanager

    from core.application.auth.secrets import decrypt_secret
    from core.application.extensions.oauth_repository import ExtensionOAuthRepository
    from core.application.extensions.oauth_runtime import OAuthRuntimeTokenService
    from core.infrastructure.db import model_provider_store, psycopg_runtime
    from core.infrastructure.extension_runtime.oauth_token_store import (
        DatabaseOAuthCallbackTokenStore,
    )
    from core.infrastructure.extension_runtime.oauth_transport import refresh_token

    conn = getattr(bl, "conn", None)
    install_loader = getattr(bl, "get_extension_install_for_operator", None)
    project_loader = get_project_by_id or getattr(bl, "get_project", None)
    if conn is None or not callable(install_loader) or not callable(project_loader):
        raise RuntimeError("extension OAuth runtime dependencies unavailable")
    project_id = str(connection.get("project_id") or "").strip()
    project = project_loader(project_id)
    if not isinstance(project, dict):
        raise RuntimeError("extension OAuth project scope unavailable")
    tenant_id = str(project.get("tenant_id") or "").strip()
    if not tenant_id:
        raise RuntimeError("extension OAuth tenant scope unavailable")

    def configuration_secret_value(*, account_id: str, ref_key: str) -> str:
        ciphertext = model_provider_store.get_secret_ref_ciphertext(
            conn,
            account_id=account_id,
            ref_key=ref_key,
        )
        return decrypt_secret(ciphertext) if ciphertext else ""

    @contextmanager
    def refresh_claim_connection():
        dsn = str(getattr(bl, "dsn", "") or "").strip()
        if not dsn:
            raise RuntimeError("extension OAuth refresh claim database unavailable")
        claim_conn = psycopg_runtime.connect(dsn)
        try:
            claim_conn.autocommit = True
            yield claim_conn
        finally:
            claim_conn.close()

    service = OAuthRuntimeTokenService(
        repository=ExtensionOAuthRepository(
            conn,
            refresh_claim_connection_factory=refresh_claim_connection,
        ),
        token_store=DatabaseOAuthCallbackTokenStore(conn),
        install_loader=lambda install_id, account_id: install_loader(
            install_id, account_id=account_id
        ),
        transaction_factory=lambda: transaction_connection(conn),
        configuration_secret_value=configuration_secret_value,
        refresh_access_token=refresh_token,
    )
    return service.resolve_runtime_access_token(
        tenant_id=tenant_id,
        account_id=str(connection.get("account_id") or "").strip(),
        project_id=project_id,
        extension_install_id=str(connection.get("extension_install_id") or "").strip(),
        extension_id=str(connection.get("extension_id") or "").strip(),
        provider_id=str(connection.get("oauth_provider_id") or "").strip(),
        configuration_id=str(connection.get("oauth_configuration_id") or "").strip(),
        connection_id=str(connection.get("connection_id") or "").strip(),
        connection_type=str(connection.get("connection_type") or "").strip(),
    )


#: Token refusals after which the connection needs a person to reconnect it.
OAUTH_AUTHORIZATION_REQUIRED_CODES = frozenset(
    {"oauth_authorization_required", "oauth_needs_attention"}
)


def resolve_connection_oauth_secrets(
    bl: Any,
    *,
    connection: dict[str, Any],
    get_project_by_id: Callable[[str], Any] | None = None,
) -> dict[str, str]:
    """A valid access token for an extension-owned OAuth connection, refreshed if needed.

    The one resolution every caller uses: workflow operations, background polls
    and notification delivery. It raises ``OAuthRuntimeTokenError`` with a closed
    code when the token cannot be had; a code in
    ``OAUTH_AUTHORIZATION_REQUIRED_CODES`` means the grant is gone.
    """
    return _resolve_extension_owned_oauth_runtime(
        bl, connection=connection, get_project_by_id=get_project_by_id
    )


def is_extension_owned_oauth_connection(connection: dict[str, Any]) -> bool:
    return bool(
        str(connection.get("oauth_configuration_id") or "").strip()
        and str(connection.get("oauth_provider_id") or "").strip()
    )


def _direct_action_project_id(
    *,
    scope: ScopeContext | None,
    context: dict[str, Any],
    target: dict[str, Any],
) -> str:
    return (
        str(getattr(scope, "project_id", "") or "").strip()
        or str((context or {}).get("project_id") or "").strip()
        or str((target or {}).get("project_id") or "").strip()
    )


def _require_direct_action_project_access(
    bl: Any,
    project_id: str,
    scope: ScopeContext,
    *,
    get_project_by_id: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    project_getter = get_project_by_id or getattr(bl, "get_project", None)
    if not callable(project_getter):
        raise ServiceNotFoundError(f"Project '{project_id}' not found")
    project = project_getter(project_id)
    if not isinstance(project, dict) or not project:
        raise ServiceNotFoundError(f"Project '{project_id}' not found")
    require_project_access(scope, project)
    return project


def _target_connection_id_for_external_effect(target: dict[str, Any]) -> str:
    connection = target.get("connection")
    connection = connection if isinstance(connection, dict) else {}
    forbidden_top_level = {
        "config",
        "connection_config",
        "provider_config",
        "secret_refs",
        "secrets",
    }
    forbidden_nested = forbidden_top_level - {"secret_refs"}
    if any(key in target for key in forbidden_top_level):
        raise ServiceValidationError(
            "External-effect actions accept only target.connection_id; connection config and secrets are resolved server-side"
        )
    if any(key in connection for key in forbidden_nested):
        raise ServiceValidationError(
            "External-effect actions accept only target.connection_id; connection config and secrets are resolved server-side"
        )
    return (
        str(target.get("connection_id") or "").strip()
        or str(connection.get("connection_id") or "").strip()
    )


def _target_connection_id(target: dict[str, Any]) -> str:
    connection = target.get("connection")
    connection = connection if isinstance(connection, dict) else {}
    return (
        str(target.get("connection_id") or "").strip()
        or str(connection.get("connection_id") or "").strip()
    )


def _load_direct_action_connection_row(
    bl: Any,
    *,
    connection_id: str,
    account_id: str,
    project_id: str,
    extension_id: str,
    extension_install_id: str | None = None,
) -> dict[str, Any]:
    normalized_connection_id = str(connection_id or "").strip()
    if not normalized_connection_id or bl is None:
        return {}
    row = None
    getter = getattr(bl, "get_project_connection", None)
    if callable(getter):
        try:
            row = getter(
                project_id=project_id or None,
                connection_id=normalized_connection_id,
                extension_id=extension_id,
                enabled_only=True,
            )
        except Exception:
            row = None
    if row is None and callable(getattr(bl, "cursor", None)):
        try:
            row = project_connection_store.get_project_connection_row(bl, normalized_connection_id)
        except Exception:
            row = None
    connection = dict(row) if isinstance(row, dict) else {}
    if not connection:
        return {}
    if str(connection.get("connection_id") or "").strip() != normalized_connection_id:
        return {}
    if account_id and str(connection.get("account_id") or "").strip() != account_id:
        return {}
    if project_id and str(connection.get("project_id") or "").strip() != project_id:
        return {}
    if (
        extension_id
        and str(connection.get("extension_id") or "").strip().lower() != extension_id.lower()
    ):
        return {}
    if (
        extension_install_id
        and str(connection.get("extension_install_id") or "").strip()
        != str(extension_install_id).strip()
    ):
        return {}
    if connection.get("enabled") is False:
        return {}
    return connection


def _direct_action_connection_target(
    bl: Any,
    *,
    connection_id: str,
    account_id: str,
    project_id: str,
    extension_id: str,
    extension_install_id: str | None = None,
    required_connection_type_ids: frozenset[str] = frozenset(),
    required_oauth_scopes: frozenset[str] = frozenset(),
    browser_safe: bool = False,
    get_project_by_id: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    connection = _load_direct_action_connection_row(
        bl,
        connection_id=connection_id,
        account_id=account_id,
        project_id=project_id,
        extension_id=extension_id,
        extension_install_id=extension_install_id,
    )
    if not connection:
        raise ServiceValidationError(
            "target.connection_id must reference an enabled project connection for this account, project, and extension"
        )
    declared_connection_types = frozenset(
        str(value).strip() for value in (required_connection_type_ids or ()) if str(value).strip()
    )
    raw_granted_scopes = connection.get("oauth_granted_scopes")
    granted_scopes = (
        {
            str(value).strip()
            for value in raw_granted_scopes
            if isinstance(value, str) and str(value).strip()
        }
        if isinstance(raw_granted_scopes, list)
        else set()
    )
    if (
        declared_connection_types
        and str(connection.get("connection_type") or "").strip() not in declared_connection_types
    ) or not set(required_oauth_scopes).issubset(granted_scopes):
        raise ServiceValidationError(f"connection_runtime_requirement_failed:{connection_id}")
    if is_extension_owned_oauth_connection(connection):
        runtime_config = runtime_connection_config(connection)
        browser_target = {
            "connection_id": str(connection.get("connection_id") or "").strip(),
            "account_id": str(connection.get("account_id") or "").strip(),
            "project_id": str(connection.get("project_id") or "").strip(),
            "display_name": str(connection.get("display_name") or "").strip(),
            "connection_type": str(connection.get("connection_type") or "").strip(),
            "environment": str(connection.get("environment") or "").strip(),
            "credential_revision": int(connection.get("credential_revision") or 1),
            "oauth_configuration_id": str(connection.get("oauth_configuration_id") or "").strip(),
            "oauth_provider_id": str(connection.get("oauth_provider_id") or "").strip(),
            "config": {"oauth": dict(runtime_config.get("oauth") or {})},
            "oauth_configuration": _browser_oauth_configuration(bl, connection=connection),
        }
        if browser_safe:
            return browser_target
        try:
            oauth_secrets = resolve_connection_oauth_secrets(
                bl,
                connection=connection,
                get_project_by_id=get_project_by_id,
            )
        except Exception as exc:
            raise ServiceValidationError(
                f"connection_oauth_resolution_failed:{connection_id}:{exc}"
            ) from exc
        return {**browser_target, "config": runtime_config, "secrets": oauth_secrets}
    if browser_safe:
        return {
            "connection_id": str(connection.get("connection_id") or "").strip(),
            "account_id": str(connection.get("account_id") or "").strip(),
            "project_id": str(connection.get("project_id") or "").strip(),
            "display_name": str(connection.get("display_name") or "").strip(),
            "connection_type": str(connection.get("connection_type") or "").strip(),
            "environment": str(connection.get("environment") or "").strip(),
            "credential_revision": int(connection.get("credential_revision") or 1),
            "config": {},
        }
    secret_refs = dict(connection.get("secret_refs") or {})
    secrets: dict[str, str] = {}
    if secret_refs and callable(getattr(bl, "cursor", None)):
        try:
            from core.application.management.project_connection_secrets import (
                resolve_connection_secrets,
            )

            secrets = resolve_connection_secrets(
                bl,
                account_id=str(connection.get("account_id") or "").strip(),
                secret_refs=secret_refs,
                connection=connection,
            )
        except Exception as exc:
            from core.application.management.project_connection_secrets import (
                connection_secret_failure,
            )

            failure = connection_secret_failure(connection_id, exc)
            if failure.code == UNAPPROVED_CONFIGURATION_CODE:
                # A person can fix this one: the page shows the approval control
                # for the connection when it reads the code (ADR 0057, ADR 0067).
                raise ServiceConflictError(
                    failure.detail,
                    payload={"error": failure.detail, "code": failure.code},
                ) from None
            raise ServiceValidationError(failure.detail) from None
    for name, value in provider_secrets_for_connection(bl, connection, secret_refs).items():
        secrets.setdefault(name, value)
    if callable(getattr(bl, "cursor", None)):
        try:
            from core.application.auth.oauth_client import (
                resolve_oauth_secrets_for_runtime,
            )

            oauth_secrets = resolve_oauth_secrets_for_runtime(bl, connection=connection)
        except Exception as exc:
            raise ServiceValidationError(
                f"connection_oauth_resolution_failed:{connection_id}:{exc}"
            ) from exc
        if oauth_secrets:
            secrets.update(oauth_secrets)
    target = {
        "connection_id": str(connection.get("connection_id") or "").strip(),
        "account_id": str(connection.get("account_id") or "").strip(),
        "project_id": str(connection.get("project_id") or "").strip(),
        "display_name": str(connection.get("display_name") or "").strip(),
        "connection_type": str(connection.get("connection_type") or "").strip(),
        "environment": str(connection.get("environment") or "").strip(),
        "credential_revision": int(connection.get("credential_revision") or 1),
        "config": dict(connection.get("connection_config") or {}),
        "secret_refs": secret_refs,
        "secrets": secrets,
    }
    return with_borrowed_credentials(bl, connection, target)


def with_borrowed_credentials(
    bl: Any, connection: dict[str, Any], target: dict[str, Any]
) -> dict[str, Any]:
    """*target* with the values its connection takes from an OAuth configuration.

    Every path that builds ``target.connection`` calls this, so a rotated
    configuration secret reaches each linked connection on its next call.
    """
    from core.application.extensions.connection_credentials import (
        CredentialsUnavailable,
        apply_borrowed_credentials,
    )

    try:
        return apply_borrowed_credentials(bl, connection, target)
    except CredentialsUnavailable as exc:
        connection_id = str(connection.get("connection_id") or "").strip()
        raise ServiceValidationError(
            f"credentials_unavailable:{connection_id}",
            payload={
                "error": "credentials_unavailable",
                "code": "credentials_unavailable",
                "connection_id": connection_id,
                "reason": exc.detail,
            },
        ) from None


@dataclass(frozen=True)
class ResolvedOperationConnection:
    """A project connection resolved for one operation, with the scope it was checked in."""

    project_id: str
    extension_install_id: str
    connection: dict[str, Any]

    @property
    def connection_id(self) -> str:
        return str(self.connection.get("connection_id") or "").strip()

    def audit_fields(self) -> dict[str, str]:
        return {"project_id": self.project_id, "connection_id": self.connection_id}

    def runtime_context(self) -> dict[str, str]:
        return {
            "project_id": self.project_id,
            "connection_id": self.connection_id,
            "extension_install_id": self.extension_install_id,
            "oauth_configuration_id": str(
                self.connection.get("oauth_configuration_id") or ""
            ).strip(),
            "oauth_provider_id": str(self.connection.get("oauth_provider_id") or "").strip(),
        }


def operation_install_id(extension: dict[str, Any]) -> str:
    return str(extension.get("extension_install_id") or extension.get("install_id") or "").strip()


def resolve_operation_connection(
    bl: Any,
    *,
    connection_id: str,
    project_id: str,
    scope: ScopeContext,
    extension: dict[str, Any],
    extension_id: str,
    account_id: str,
    required_connection_type_ids: frozenset[str] = frozenset(),
    required_oauth_scopes: frozenset[str] = frozenset(),
    browser_safe: bool = False,
    get_project_by_id: Callable[[str], Any] | None = None,
    authorized_project_ids: set[str] | None = None,
) -> ResolvedOperationConnection:
    """The one host resolution of an operation's project connection.

    Actions and page queries both resolve ``target.connection_id`` here: the
    caller must reach the project, the install must be known, and the row must
    match the connection, account, project, extension, install and enabled state
    and one of the operation's connection types before any secret is read.
    ``authorized_project_ids`` carries projects the caller already passed.
    """
    authorized = authorized_project_ids if authorized_project_ids is not None else set()
    if project_id not in authorized:
        _require_direct_action_project_access(
            bl, project_id, scope, get_project_by_id=get_project_by_id
        )
        authorized.add(project_id)
    extension_install_id = operation_install_id(extension)
    if not extension_install_id:
        raise ServiceValidationError("extension_install_id is required for extension operations")
    connection = _direct_action_connection_target(
        bl,
        connection_id=connection_id,
        account_id=account_id,
        project_id=project_id,
        extension_id=extension_id,
        extension_install_id=extension_install_id,
        required_connection_type_ids=required_connection_type_ids,
        required_oauth_scopes=required_oauth_scopes,
        browser_safe=browser_safe,
        get_project_by_id=get_project_by_id,
    )
    return ResolvedOperationConnection(
        project_id=project_id,
        extension_install_id=extension_install_id,
        connection=connection,
    )


def provider_secrets_for_connection(
    bl: Any, connection: dict[str, Any], secret_refs: dict[str, Any]
) -> dict[str, str]:
    """Return the secrets a connection keeps in ``provider_secrets``.

    The extension's secrets form saves a token there, and the connection only
    records which keys it owns (``secret_refs.provider_secrets``). Without this
    read an operation never received the token, although inbound polling did.
    """
    declared = secret_refs.get("provider_secrets")
    reader = getattr(bl, "get_provider_secret", None)
    if not isinstance(declared, dict) or not callable(reader):
        return {}
    provider_key = str(declared.get("provider_key") or "").strip()
    keys = declared.get("keys")
    project_id = str(connection.get("project_id") or "").strip()
    if not provider_key or not project_id or not isinstance(keys, dict):
        return {}
    found: dict[str, str] = {}
    for name, secret_key in keys.items():
        value = reader(
            provider_key=provider_key,
            secret_key=str(secret_key or "").strip(),
            project_id=project_id,
            include_global=False,
        )
        if value:
            found[str(name).strip()] = value
    return found


__all__ = [
    "UNAPPROVED_CONFIGURATION_CODE",
    "ResolvedOperationConnection",
    "_direct_action_connection_target",
    "_direct_action_project_id",
    "_load_direct_action_connection_row",
    "_require_direct_action_project_access",
    "_target_connection_id",
    "_target_connection_id_for_external_effect",
    "operation_install_id",
    "provider_secrets_for_connection",
    "resolve_operation_connection",
]
