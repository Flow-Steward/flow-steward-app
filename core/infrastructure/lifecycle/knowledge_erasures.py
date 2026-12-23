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


_COLUMNS = "base_id, card_id, account_id, erased_by, erased_at, file_id"
#: The statements of ``knowledge_erasures_reapply.sql``; a test keeps the two the same.
REAPPLY_SQL = """
DELETE FROM public.knowledge_draft_cards r USING erased e WHERE r.card_id = e.card_id;
UPDATE public.knowledge_batches b
   SET problems_jsonb = COALESCE((
       SELECT jsonb_agg(line.item ORDER BY line.place)
         FROM jsonb_array_elements(b.problems_jsonb) WITH ORDINALITY AS line(item, place)
        WHERE COALESCE(line.item ->> 'card_id', '') NOT IN (
            SELECT e.card_id::text FROM erased e WHERE e.card_id IS NOT NULL)), '[]'::jsonb)
 WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(b.problems_jsonb) AS line(item)
                 JOIN erased e ON line.item ->> 'card_id' = e.card_id::text);
DELETE FROM public.knowledge_cards c USING erased e
 WHERE c.id = e.card_id AND c.base_id = e.base_id;
UPDATE public.knowledge_file_objects o SET removing = true
  FROM public.knowledge_file_versions v JOIN erased e ON e.file_id = v.file_id
 WHERE v.artifact_id = o.artifact_id;
DELETE FROM public.knowledge_files f USING erased e
 WHERE f.id = e.file_id AND f.base_id = e.base_id;
DELETE FROM public.knowledge_bases b USING erased e
 WHERE b.id = e.base_id AND e.card_id IS NULL AND e.file_id IS NULL;
DELETE FROM public.knowledge_words w
 WHERE w.base_id IN (SELECT e.base_id FROM erased e WHERE e.card_id IS NOT NULL)
   AND (w.base_id, w.word) NOT IN (
       SELECT p.base_id, found.word FROM public.knowledge_passages p
        CROSS JOIN LATERAL unnest(tsvector_to_array(p.words_plain)) AS found(word)
        WHERE p.base_id IN (SELECT e.base_id FROM erased e WHERE e.card_id IS NOT NULL));
INSERT INTO public.knowledge_erasures (base_id, card_id, account_id, erased_by, erased_at, file_id)
SELECT base_id, card_id, account_id, erased_by, erased_at, file_id FROM erased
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
