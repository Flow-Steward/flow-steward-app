import json

import pytest

from core.application.management.errors import ServiceUnavailableError


class ActivityConnection:
    autocommit = True

    def __init__(self, *, visible=True, other_client=False):
        self.state = visible, other_client

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, sql):
        assert "pg_stat_activity" in sql
        assert "pg_backend_pid()" in sql
        assert "pg_read_all_stats" in sql
        assert "client backend" in sql
        assert "application_name" not in sql
        assert "usename" not in sql

    def fetchone(self):
        return self.state


def _marker(path, *, phase="enabled", owner_kind="manual"):
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "phase": phase,
                "owner_kind": owner_kind,
                "owner_id": "manual-maintenance",
                "activated_at": "2026-11-28T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    return path


def test_offline_cleanup_accepts_enabled_manual_maintenance_with_sole_client(tmp_path):
    from core.application.jobs.generated_result_cleanup_offline import (
        require_generated_result_cleanup_offline,
    )

    require_generated_result_cleanup_offline(
        ActivityConnection(), maintenance_marker=_marker(tmp_path / "maintenance-state.json")
    )


@pytest.mark.parametrize(
    ("marker", "visible", "other_client", "reason"),
    [
        (None, True, False, "manual maintenance"),
        ({"phase": "draining"}, True, False, "manual maintenance"),
        ({"owner_kind": "release"}, True, False, "manual maintenance"),
        ({}, False, False, "activity visibility"),
        ({}, True, True, "database clients"),
    ],
)
def test_offline_cleanup_rejects_unproven_exclusivity(
    tmp_path, marker, visible, other_client, reason
):
    from core.application.jobs.generated_result_cleanup_offline import (
        require_generated_result_cleanup_offline,
    )

    path = tmp_path / "maintenance-state.json"
    if marker is not None:
        _marker(path, **marker)

    with pytest.raises(ServiceUnavailableError, match=reason):
        require_generated_result_cleanup_offline(
            ActivityConnection(visible=visible, other_client=other_client), maintenance_marker=path
        )
