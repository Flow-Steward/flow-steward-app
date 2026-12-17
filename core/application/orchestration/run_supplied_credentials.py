"""Read the connection credentials a run supplied for one connector step (ADR 0083).

Only a value the caller gave this run is accepted: an inline reference whose
fingerprint the host recorded for the job. A reference to a stored secret is
refused here whatever the run may otherwise read, so this path never becomes a
second way to a saved credential.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from core.application.workflows.run_secret_inputs import (
    SecretInputMappingError,
    secret_input_mapping,
)

SOURCE_RUN = "run"
SOURCE_CONNECTION = "connection"


class RunCredentialError(RuntimeError):
    """The run's credentials for this step cannot be used; nothing was called."""


@dataclass(frozen=True)
class RunSuppliedCredentials:
    """The credential fields a step maps and, when the run supplied them, their values."""

    fields: frozenset[str] = frozenset()
    values: Mapping[str, str] = field(default_factory=dict, repr=False)

    @property
    def supplied(self) -> bool:
        return bool(self.values)

    @property
    def source(self) -> str:
        return SOURCE_RUN if self.supplied else SOURCE_CONNECTION


NO_RUN_CREDENTIALS = RunSuppliedCredentials()


class _NoStoredSecrets:
    """The reader of this boundary: it has no stored secrets to give."""

    def read(self, context: Any, ref_key: str) -> str:
        raise RunCredentialError("connection_run_secret_not_supplied_by_caller")


def resolve_run_credentials(
    connection_binding: Any, state: Mapping[str, Any]
) -> RunSuppliedCredentials:
    """The values the run supplied for the step's mapped fields, all of them or none."""
    from core.infrastructure.security.secret_reference import (
        SecretReferenceUnauthorized,
        SecretReferenceUnresolved,
        as_secret_reference,
        resolve_secret_reference,
    )
    from core.infrastructure.security.stored_secrets import SecretReadContext, StoredSecretError

    try:
        mapping = secret_input_mapping(connection_binding)
    except SecretInputMappingError as exc:
        raise RunCredentialError(f"connection_secret_inputs_invalid: {exc}") from None
    if not mapping:
        return NO_RUN_CREDENTIALS
    raw_inputs = state.get("inputs")
    inputs = raw_inputs if isinstance(raw_inputs, Mapping) else {}
    present = {name: inputs.get(name) for name in mapping.values() if inputs.get(name) is not None}
    if not present:
        return RunSuppliedCredentials(fields=frozenset(mapping))
    missing = sorted({name for name in mapping.values() if name not in present})
    if missing:
        raise RunCredentialError(
            "connection_run_secret_incomplete: the run supplied only some of this "
            f"connection's credentials; missing input: {', '.join(missing)}"
        )
    fingerprints = frozenset(
        text
        for item in (state.get("_workflow_secret_ref_fingerprints") or [])
        if (text := str(item or "").strip())
    )
    values: dict[str, str] = {}
    for credential_field, name in mapping.items():
        reference = as_secret_reference(present[name])
        if reference is None or not reference.is_inline:
            raise RunCredentialError(
                f"connection_run_secret_not_supplied_by_caller: input '{name}' does not hold "
                "a value the caller supplied for this run"
            )
        try:
            value = resolve_secret_reference(
                reference,
                context=SecretReadContext.for_account(state.get("account_id")),
                authorized_ref_keys=frozenset(),
                reader=_NoStoredSecrets(),
                authorized_inline_ref_fingerprints=fingerprints,
            )
        except (SecretReferenceUnauthorized, SecretReferenceUnresolved, StoredSecretError):
            raise RunCredentialError(
                f"connection_run_secret_unreadable: the value of input '{name}' could not be read"
            ) from None
        if not value.strip():
            raise RunCredentialError(f"connection_run_secret_blank: input '{name}' is blank")
        values[credential_field] = value
    return RunSuppliedCredentials(fields=frozenset(mapping), values=values)


__all__ = [
    "NO_RUN_CREDENTIALS",
    "SOURCE_CONNECTION",
    "SOURCE_RUN",
    "RunCredentialError",
    "RunSuppliedCredentials",
    "resolve_run_credentials",
]
