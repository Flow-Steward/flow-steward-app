"""Account-scoped secret references for extension-owned OAuth configurations."""

from __future__ import annotations

from typing import Any

from core.application.auth.secrets import decrypt_secret, encrypt_secret
from core.infrastructure.db import model_provider_store


def configuration_secret_ref_key(configuration_id: str, field_id: str) -> str:
    normalized_configuration_id = str(configuration_id or "").strip()
    normalized_field_id = str(field_id or "").strip()
    if not normalized_configuration_id:
        raise ValueError("configuration_id is required")
    if not normalized_field_id:
        raise ValueError("field_id is required")
    return f"extension_oauth_configuration:{normalized_configuration_id}:{normalized_field_id}"


def callback_oauth_client_secret(conn: Any, *, connection: dict[str, Any], tenant_id: str) -> str:
    """Resolve the signing key of the OAuth app the owning connection used."""
    from .oauth_configuration_repository import OAuthConfigurationRepositoryMixin
    from .oauth_repository import ExtensionOAuthRepository

    configuration_id = str(connection.get("oauth_configuration_id") or "").strip()
    provider_id = str(connection.get("oauth_provider_id") or "").strip()
    if conn is None or not all(
        (
            tenant_id,
            connection.get("account_id"),
            connection.get("project_id"),
            connection.get("extension_install_id"),
            connection.get("extension_id"),
            configuration_id,
            provider_id,
        )
    ):
        return ""
    repository: OAuthConfigurationRepositoryMixin = ExtensionOAuthRepository(conn)
    configuration = repository.get_configuration_for_scope(
        tenant_id=tenant_id,
        account_id=connection["account_id"],
        project_id=connection["project_id"],
        extension_install_id=connection["extension_install_id"],
        extension_id=connection["extension_id"],
        provider_id=provider_id,
        configuration_id=configuration_id,
    )
    if not configuration or configuration.get("status") == "disabled":
        return ""
    ref = configuration_secret_ref_key(configuration_id, "client_secret")
    secret_refs = configuration.get("secret_refs") or {}
    if (secret_refs.get("refs") or {}).get("client_secret") != ref:
        return ""
    ciphertext = model_provider_store.get_secret_ref_ciphertext(
        conn, account_id=connection["account_id"], ref_key=ref
    )
    return decrypt_secret(ciphertext) if ciphertext else ""


class DatabaseOAuthConfigurationSecretStore:
    """Persist encrypted values without ever returning their contents."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def present(self, *, account_id: str, ref_key: str) -> bool:
        return (
            model_provider_store.get_secret_ref_ciphertext(
                self._conn,
                account_id=str(account_id or "").strip(),
                ref_key=str(ref_key or "").strip(),
            )
            is not None
        )

    def write(self, *, account_id: str, ref_key: str, value: str) -> None:
        model_provider_store.upsert_secret_ref(
            self._conn,
            account_id=str(account_id or "").strip(),
            ref_key=str(ref_key or "").strip(),
            encrypted_value=encrypt_secret(value),
        )

    def delete(self, *, account_id: str, ref_key: str) -> None:
        model_provider_store.delete_secret_ref(
            self._conn,
            account_id=str(account_id or "").strip(),
            ref_key=str(ref_key or "").strip(),
        )


__all__ = ["DatabaseOAuthConfigurationSecretStore", "configuration_secret_ref_key"]
