"""In-app delivery: the bell as a channel of notification_delivery_logs, and its migration.

Installed databases never re-read db/schema/, so the change comes with a migration that
is a no-op on a fresh installation and is safe to run again.
"""

from __future__ import annotations

import json
from pathlib import Path

from core.application.tooling.db import migration_runner, upgrade_db
from core.infrastructure.db.schema_contract_catalog import (
    REQUIRED_RUNTIME_COLUMNS,
    REQUIRED_RUNTIME_INDEXES,
)
from core.infrastructure.db.schema_state import canonical_schema_fingerprint, split_sql_statements

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = "20261215120000_notification_in_app_delivery.sql"
SLICES = ROOT / "infra" / "docker" / "source-slices"


def _normalized(sql: str) -> list[str]:
    statements = []
    for statement in split_sql_statements(sql):
        code = "\n".join(
            line for line in statement.splitlines() if not line.lstrip().startswith("--")
        )
        normalized = " ".join(code.split()).rstrip(";").strip()
        if normalized:
            statements.append(normalized)
    return statements


def _migration_sql() -> str:
    return (ROOT / "db" / "migrations" / MIGRATION).read_text(encoding="utf-8")


def test_the_migration_runs_inside_the_runner_transaction() -> None:
    sql = _migration_sql()

    assert migration_runner.is_valid_migration_filename(MIGRATION)
    assert migration_runner.parse_transactional(sql) is True
    assert migration_runner.find_explicit_transaction_control(sql) == []
    assert upgrade_db.pre_release_migrations([MIGRATION]) == []


def test_every_statement_is_safe_to_run_again() -> None:
    statements = _normalized(_migration_sql())
    for index, statement in enumerate(statements):
        if "DROP NOT NULL" in statement or "IF NOT EXISTS" in statement or "IF EXISTS" in statement:
            continue
        # A constraint is added again only right after it is dropped if it exists.
        assert "ADD CONSTRAINT notification_delivery_logs_target_check" in statement, statement
        assert (
            "DROP CONSTRAINT IF EXISTS notification_delivery_logs_target_check"
            in (statements[index - 1])
        )


def test_the_migration_makes_the_change_of_the_baseline() -> None:
    baseline = {
        statement
        for path in sorted((ROOT / "db" / "schema").glob("001_schema_part_*.sql"))
        for statement in _normalized(path.read_text(encoding="utf-8"))
    }
    for statement in _normalized(_migration_sql()):
        assert statement in baseline, statement
    block = (ROOT / "db" / "schema" / "001_schema_part_12.sql").read_text(encoding="utf-8")
    assert f"-- End of block: migration {MIGRATION}." in block


def test_an_in_app_delivery_names_its_person_and_account_instead_of_a_project() -> None:
    joined = "\n".join(_normalized(_migration_sql()))

    assert "ALTER COLUMN project_id DROP NOT NULL" in joined
    assert (
        "ADD COLUMN IF NOT EXISTS account_id uuid REFERENCES public.accounts(id) ON DELETE CASCADE"
    ) in joined
    assert (
        "ADD COLUMN IF NOT EXISTS recipient_user_id uuid REFERENCES public.users(id) "
        "ON DELETE CASCADE"
    ) in joined
    assert "ADD COLUMN IF NOT EXISTS read_at timestamp with time zone" in joined
    assert (
        "CHECK ( project_id IS NOT NULL OR (recipient_user_id IS NOT NULL AND account_id IS NOT NULL) )"
    ) in joined
    # The bell reads only the rows that name a recipient, never the project deliveries.
    assert (
        "CREATE INDEX IF NOT EXISTS idx_notification_delivery_logs_recipient "
        "ON public.notification_delivery_logs USING btree (recipient_user_id, account_id, "
        "created_at DESC) WHERE recipient_user_id IS NOT NULL"
    ) in joined
    assert "user_notifications" not in joined


def test_the_runtime_contract_expects_the_columns_and_the_index() -> None:
    for column in ("account_id", "recipient_user_id", "read_at"):
        assert ("notification_delivery_logs", column) in REQUIRED_RUNTIME_COLUMNS
    assert "idx_notification_delivery_logs_recipient" in REQUIRED_RUNTIME_INDEXES


def test_the_migration_and_the_baseline_are_recorded() -> None:
    manifest = json.loads((ROOT / "db" / "released_migrations.json").read_text(encoding="utf-8"))

    assert manifest["migrations"][MIGRATION] == migration_runner.migration_checksum(
        _migration_sql()
    )
    assert manifest["baseline_schema_fingerprint"] == canonical_schema_fingerprint(ROOT)


def test_every_source_slice_ships_the_migration() -> None:
    for name in ("app.json", "compact.json", "control.json", "worker.json"):
        payload = json.loads((SLICES / name).read_text(encoding="utf-8"))
        paths = {str(item.get("path")) for item in payload.get("package_data_paths") or ()}
        assert f"db/migrations/{MIGRATION}" in paths, name
