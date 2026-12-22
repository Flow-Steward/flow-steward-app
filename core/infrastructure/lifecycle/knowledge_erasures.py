"""Keep erased company knowledge erased when a database is replaced (ADR 0086 §6).

``core/entrypoints/cli/scripts/db_restore.sh`` does the same for a backup; this is the
restore of a Clone. Both use one file, so either finds what the other wrote down.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Protocol

from core.infrastructure.lifecycle.backup_postgres import BackupPostgresContext


class ErasuresNotReapplied(Exception):
    """Erased knowledge is back in the restored database."""


class _Log(Protocol):
    def write(self, message: str) -> object: ...


_COLUMNS = "base_id, card_id, account_id, erased_by, erased_at"
#: The statements of ``knowledge_erasures_reapply.sql``; a test keeps the two the same.
REAPPLY_SQL = """
DELETE FROM public.knowledge_draft_cards r USING erased e WHERE r.card_id = e.card_id;
DELETE FROM public.knowledge_cards c USING erased e
 WHERE c.id = e.card_id AND c.base_id = e.base_id;
DELETE FROM public.knowledge_bases b USING erased e
 WHERE b.id = e.base_id AND e.card_id IS NULL;
INSERT INTO public.knowledge_erasures (base_id, card_id, account_id, erased_by, erased_at)
SELECT base_id, card_id, account_id, erased_by, erased_at FROM erased
ON CONFLICT DO NOTHING;
""".strip()


def erasures_file(project_root: Path) -> Path:
    return project_root / ".flow-steward" / "knowledge-erasures.tsv"


def _psql(context: BackupPostgresContext, *arguments: str, script: bytes | None = None) -> bytes:
    if context._native_database:
        command = ("psql", *context._database_connection_args())
    else:
        command = (
            *context._compose_prefix(),
            *("exec", "-T", "pg-fs", "psql"),
            *("-U", context._database_user, "-d", context._database_name),
        )
    outcome = context._runner(
        [*command, "-v", "ON_ERROR_STOP=1", *arguments],
        cwd=context._project_root,
        input=script or b"",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=context._timeout_seconds,
        **context._native_process_environment(),
    )
    if int(outcome.returncode) != 0:
        raise OSError(f"psql failed with exit code {int(outcome.returncode)}")
    return bytes(getattr(outcome, "stdout", None) or b"")


def _has_table(context: BackupPostgresContext) -> bool:
    question = "SELECT to_regclass('public.knowledge_erasures') IS NOT NULL"
    return _psql(context, "-At", "-c", question).strip() == b"t"


def save_erasures(context: BackupPostgresContext, log: _Log) -> bytes:
    """What was erased here, by ID, before the database that knows it is replaced."""
    file = erasures_file(context._project_root)
    known = set(file.read_bytes().splitlines()) if file.is_file() else set()
    try:
        if _has_table(context):
            query = f"COPY (SELECT {_COLUMNS} FROM public.knowledge_erasures) TO STDOUT"  # nosec B608
            known |= set(_psql(context, "-At", "-c", query).splitlines())
    except (OSError, subprocess.SubprocessError):
        # An installation that is being recovered may have no readable database.
        log.write(
            "WARNING: the current database cannot be read; knowledge erased since the last "
            "restore may come back."
        )
    lines = b"".join(line + b"\n" for line in sorted(known) if line)
    if lines:
        # Kept on disk as well: a restore that stops halfway is started again.
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            fresh = file.with_suffix(".new")
            fresh.write_bytes(lines)
            os.replace(fresh, file)
        except OSError:
            log.write("WARNING: the list of erased knowledge could not be kept on disk.")
    return lines


def reapply_erasures(context: BackupPostgresContext, lines: bytes, log: _Log) -> None:
    """Erase it again in the restored database, or fail the restore."""
    if not lines:
        return
    script = b"\n".join(
        (
            b"CREATE TEMP TABLE erased (LIKE public.knowledge_erasures);",
            f"COPY erased ({_COLUMNS}) FROM STDIN;".encode(),
            lines + b"\\.",
            REAPPLY_SQL.encode(),
            b"",
        )
    )
    try:
        if not _has_table(context):
            return  # The Clone is older than knowledge bases.
        _psql(context, "-q", "--single-transaction", script=script)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ErasuresNotReapplied from exc
    log.write("Erased again the company knowledge that was erased before this restore.")


__all__ = [
    "REAPPLY_SQL",
    "ErasuresNotReapplied",
    "erasures_file",
    "reapply_erasures",
    "save_erasures",
]
