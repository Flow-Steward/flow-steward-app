"""Operator ownership of the account's retention settings."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.settings.platform_contracts import (
    CoreEntitlementService,
    EntitlementSourceError,
)
from core.infrastructure.db.system_settings_store import MAX_RETENTION_DAYS, MAX_REVISIONS_KEEP

_RETENTION_MAXIMA = {
    "action_logs_days": MAX_RETENTION_DAYS,
    "job_logs_days": MAX_RETENTION_DAYS,
    "trash_days": MAX_RETENTION_DAYS,
    "terminal_job_checkpoints_days": MAX_RETENTION_DAYS,
    "revisions_keep": MAX_REVISIONS_KEEP,
}


class RetentionPolicyUnavailable(RuntimeError):
    """The operator policy could not be established for this account."""


@dataclass(frozen=True)
class RetentionPolicySource:
    account_id: str
    settings_account_id: str
    operator_values: Mapping[str, int] = field(default_factory=dict)
    installation_owned: bool = False

    @property
    def managed(self) -> bool:
        return bool(self.operator_values) or self.settings_account_id != self.account_id

    def values_from(self, settings: Mapping[str, Any]) -> dict[str, int]:
        return dict(self.operator_values) or {
            field: int(settings[field]) for field in _RETENTION_MAXIMA
        }


def resolve_retention_policy_source(
    account_id: str,
    service: CoreEntitlementService | None,
    *,
    required_source: str = "",
) -> RetentionPolicySource:
    """Resolve local settings, installation settings, or a complete inline policy."""
    expected_owner = required_source.strip()
    if getattr(service, "loading_degraded", ()) or (
        expected_owner and getattr(service, "source_owner", None) != expected_owner
    ):
        raise RetentionPolicyUnavailable

    owner_for = getattr(service, "retention_policy_owner", None)
    if callable(owner_for):
        try:
            owner = owner_for(account_id, DEFAULT_ACCOUNT_ID)
        except EntitlementSourceError as exc:
            raise RetentionPolicyUnavailable from exc
        if owner is not None:
            return RetentionPolicySource(
                account_id, owner, installation_owned=owner == DEFAULT_ACCOUNT_ID
            )

    read_limits = getattr(service, "limits_snapshot", None)
    if not callable(read_limits):
        if expected_owner:
            raise RetentionPolicyUnavailable
        return RetentionPolicySource(account_id, account_id)

    limits = read_limits(account_id)
    if limits is None:
        raise RetentionPolicyUnavailable
    values = {
        field: limits[f"retention_{field}"]
        for field in _RETENTION_MAXIMA
        if f"retention_{field}" in limits
    }
    if (values or expected_owner) and (
        len(values) != len(_RETENTION_MAXIMA)
        or any(not 1 <= value <= _RETENTION_MAXIMA[field] for field, value in values.items())
    ):
        raise RetentionPolicyUnavailable
    return RetentionPolicySource(account_id, account_id, values)
