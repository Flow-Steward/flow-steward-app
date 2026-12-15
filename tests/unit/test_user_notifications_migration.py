"""Personal in-app notifications: the table and its migration.

Installed databases never re-read db/schema/, so the table comes with a migration that
is a no-op on a fresh installation and is safe to run again.
"""

from __future__ import annotations

import json
from pathlib import Path

from core.application.tooling.db import migration_runner, upgrade_db
from core.infrastructure.db.schema_contract_catalog import REQUIRED_RUNTIME_TABLES
from core.infrastructure.db.schema_state import canonical_schema_fingerprint, split_sql_statements

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = "20261215120000_user_notifications.sql"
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
    for statement in _normalized(_migration_sql()):
        assert "IF NOT EXISTS" in statement, statement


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


def test_a_notification_belongs_to_one_person_and_one_account() -> None:
    joined = "\n".join(_normalized(_migration_sql()))

    assert "user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE" in joined
    assert "account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE" in joined
    assert "read_at timestamp with time zone" in joined
    assert (
        "CREATE INDEX IF NOT EXISTS idx_user_notifications_owner ON public.user_notifications "
        "USING btree (user_id, account_id, read_at, created_at DESC)"
    ) in joined
    # Bounded text.
    assert "CHECK (kind <> '' AND length(kind) <= 100)" in joined
    assert "CHECK (title <> '' AND length(title) <= 300)" in joined
    assert "CHECK (length(body) <= 2000)" in joined
    assert "CHECK (link IS NULL OR length(link) <= 2000)" in joined


def test_the_runtime_contract_expects_the_table() -> None:
    assert "user_notifications" in REQUIRED_RUNTIME_TABLES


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
