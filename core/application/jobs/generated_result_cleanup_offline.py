"""Offline prerequisites for installation-operated generated-result cleanup."""

from pathlib import Path
from typing import Any

from core.application.management.errors import ServiceUnavailableError
from core.infrastructure.runtime.maintenance_http import runtime_maintenance_state

_ACTIVITY_SQL = """
    SELECT pg_catalog.pg_has_role(current_user, 'pg_read_all_stats', 'USAGE'),
           EXISTS (
               SELECT 1 FROM pg_catalog.pg_stat_activity
                WHERE datname = current_database()
                  AND pid <> pg_backend_pid()
                  AND backend_type = 'client backend'
           )
"""


def require_generated_result_cleanup_offline(connection: Any, *, maintenance_marker: Path) -> None:
    """Check the maintenance marker and observe the sole local database client.

    The installation operator provides the stopped-writer window, including
    independent storage clients. Recheck this observation on the executor's
    dedicated connection before deleting an object.
    """
    try:
        state = runtime_maintenance_state(maintenance_marker)
    except ValueError as exc:
        raise ServiceUnavailableError(
            "Generated-result cleanup requires enabled manual maintenance"
        ) from exc
    if state is None or state["phase"] != "enabled" or state["owner_kind"] != "manual":
        raise ServiceUnavailableError(
            "Generated-result cleanup requires enabled manual maintenance"
        )
    if connection.autocommit is not True:
        raise ServiceUnavailableError("Generated-result cleanup requires an autocommit connection")
    with connection.cursor() as cursor:
        cursor.execute(_ACTIVITY_SQL)
        activity = cursor.fetchone()
    if not activity or activity[0] is not True:
        raise ServiceUnavailableError(
            "Generated-result cleanup requires full database activity visibility"
        )
    if activity[1] is not False:
        raise ServiceUnavailableError("Generated-result cleanup found other database clients")
