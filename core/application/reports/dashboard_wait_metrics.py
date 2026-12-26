"""Current status-group counters, independent of the bounded triage preview."""

from __future__ import annotations

from typing import Any

from core.application.management.errors import ServiceUnavailableError
from core.application.management.scope import ScopeContext
from core.application.observability_vocabulary import (
    JOB_STATUS_GROUPS,
    job_status_filter_statuses,
    job_status_group_statuses,
)

#: Groups whose dashboard card needs an exact count rather than the triage preview.
_COUNTED_GROUPS = ("in_progress", "waiting")


def dashboard_wait_kpis(query_service: Any, *, scope: ScopeContext) -> dict[str, dict[str, Any]]:
    """Read exact status-group totals with the same scope as the jobs list."""
    labels = {key: label for key, label, _statuses in JOB_STATUS_GROUPS}
    group_statuses = {
        group: job_status_filter_statuses(job_status_group_statuses(group))
        for group in _COUNTED_GROUPS
    }
    statuses = tuple(dict.fromkeys(status for group in group_statuses.values() for status in group))
    counts = query_service.count_jobs_by_status(status=statuses, scope=scope)
    if not isinstance(counts, dict):
        raise ServiceUnavailableError("Dashboard status counts are unavailable")
    return {
        group: {"label": labels[group], "value": sum(counts.get(status, 0) for status in members)}
        for group, members in group_statuses.items()
    }
