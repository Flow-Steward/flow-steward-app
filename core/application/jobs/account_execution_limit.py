"""Resolve a worker admission limit through Core's entitlement service."""

from collections.abc import Callable

from core.application.settings.platform_contracts import CoreEntitlementService

AccountExecutionLimit = Callable[[str], int | None]


def account_execution_limit_for(
    service: CoreEntitlementService | None, *, required_source: str = ""
) -> AccountExecutionLimit | None:
    """Preserve instance defaults unless a source defines or must define the limit."""
    expected_owner = required_source.strip()
    if not expected_owner and (service is None or service.source_owner is None):
        return None

    def resolve(account_id: str) -> int | None:
        if service is None or (expected_owner and service.source_owner != expected_owner):
            return 0
        limit = service.limit(account_id, "concurrent_runs")
        return 0 if expected_owner and limit is None else limit

    return resolve
