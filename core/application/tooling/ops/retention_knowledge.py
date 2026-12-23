"""Retention of company knowledge (ADR 0086 §6): history by count, never by age or use."""

from __future__ import annotations

from typing import Any

from core.application.knowledge_base.file_retention import UNUSED_DAYS
from core.application.tooling.ops.retention_repository import _table_exists

UNANSWERED_DAYS = 30
#: An upload that took longer than this was interrupted.
UPLOAD_HOURS = 1

#: Versions of files that no kept revision and no draft refers to. The newest one stays
#: while any card uses the document. One that no card ever used waits for some days.
_UNUSED_VERSIONS = """
    SELECT v.file_id, v.version FROM knowledge_file_versions v
      JOIN knowledge_files f ON f.id = v.file_id
     WHERE (v.was_used OR v.added_at < now() - (%s * INTERVAL '1 day'))
       AND NOT EXISTS (
           SELECT 1 FROM knowledge_file_uses u
            WHERE u.file_id = v.file_id
              AND (u.version = v.version OR v.version = f.latest_version))
"""

#: Objects of the file storage without a version: removed ones and interrupted uploads.
_ORPHANED_OBJECTS = """
    SELECT o.artifact_id FROM knowledge_file_objects o
     WHERE (o.removing OR o.created_at < now() - (%s * INTERVAL '1 hour'))
       AND NOT EXISTS (SELECT 1 FROM knowledge_file_versions v
                        WHERE v.artifact_id = o.artifact_id)
     ORDER BY o.created_at LIMIT 1000
"""

#: No page of a list takes longer. A list that is just being opened or continued is not seen
#: here before its page is done, so what it may need stays that much longer.
PAGE_MINUTES = 5

#: Published revisions beyond the newest N of their card, except the current one and those an
#: unfinished paged list still needs: the one it shows and all later ones, because a gap
#: between them is what says that the card was withdrawn.
_EXPIRED_REVISIONS = """
    SELECT ranked.card_id, ranked.revision FROM (
        SELECT r.card_id, r.revision, r.base_id, r.published_from, r.published_until,
               row_number() OVER (PARTITION BY r.card_id ORDER BY r.revision DESC) AS position
          FROM knowledge_card_revisions r
          JOIN knowledge_bases b ON b.id = r.base_id
         WHERE b.account_id = %s
    ) AS ranked
     WHERE ranked.position > %s
       AND ranked.published_until IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM knowledge_list_snapshots s
            WHERE s.base_id = ranked.base_id
              AND s.expires_at > now() - (%s * INTERVAL '1 minute')
              AND s.snapshot_seq < ranked.published_until)
       AND NOT EXISTS (
           SELECT 1 FROM knowledge_publications p
            WHERE p.base_id = ranked.base_id AND p.snapshot_seq = ranked.published_until
              AND p.created_at > now() - (%s * INTERVAL '1 minute'))
"""


def delete_or_count_knowledge_revisions(
    cur: Any, *, cache: dict[str, bool], account_id: str, keep: int, dry_run: bool
) -> int:
    """Keep the newest ``keep`` published revisions of each card in one account."""
    if not _table_exists(cur, cache, "knowledge_card_revisions"):
        return 0
    params = (account_id, max(1, keep), PAGE_MINUTES, PAGE_MINUTES)
    if dry_run:
        cur.execute(
            f"SELECT COUNT(*) FROM ({_EXPIRED_REVISIONS}) AS expired",  # nosec B608
            params,
        )
        row = cur.fetchone()
        return int(row[0] if row else 0)
    cur.execute(
        f"DELETE FROM knowledge_card_revisions WHERE (card_id, revision) IN ({_EXPIRED_REVISIONS})",  # nosec B608 - a fixed query; values are bound.
        params,
    )
    return int(cur.rowcount or 0)


def delete_or_count_knowledge_leftovers(cur: Any, *, cache: dict[str, bool], dry_run: bool) -> int:
    """Finished paged lists and old unanswered questions."""
    if not _table_exists(cur, cache, "knowledge_unanswered"):
        return 0
    total = 0
    for table, where, params in (
        ("knowledge_list_snapshots", "expires_at < now()", ()),
        (
            "knowledge_unanswered",
            "last_asked_at < now() - (%s * INTERVAL '1 day')",
            (UNANSWERED_DAYS,),
        ),
    ):
        if dry_run:
            cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", params)  # nosec B608
            row = cur.fetchone()
            total += int(row[0] if row else 0)
        else:
            cur.execute(f"DELETE FROM {table} WHERE {where}", params)  # nosec B608
            total += int(cur.rowcount or 0)
    return total


def delete_or_count_knowledge_files(cur: Any, *, cache: dict[str, bool], dry_run: bool) -> int:
    """Forget the versions of files that nothing refers to. Their objects are removed after
    the commit, by :func:`remove_orphaned_knowledge_objects`."""
    if not _table_exists(cur, cache, "knowledge_file_versions"):
        return 0
    # The file before its version, as a card that names them does: the other way round the two
    # would wait for each other, and the database would stop the person who saves.
    lock = "" if dry_run else " FOR UPDATE OF f FOR UPDATE OF v"
    cur.execute(
        f"{_UNUSED_VERSIONS} ORDER BY v.file_id, v.version{lock}",  # nosec B608
        (UNUSED_DAYS,),
    )
    if dry_run:
        return len(cur.fetchall())
    # Locked now. Whoever referred to one meanwhile has committed, so ask once more.
    cur.execute(
        f"""
        WITH unused AS ({_UNUSED_VERSIONS}), gone AS (
            DELETE FROM knowledge_file_versions v USING unused
             WHERE v.file_id = unused.file_id AND v.version = unused.version
            RETURNING v.artifact_id
        )
        UPDATE knowledge_file_objects o SET removing = true
          FROM gone WHERE o.artifact_id = gone.artifact_id
        """,  # nosec B608
        (UNUSED_DAYS,),
    )
    removed = int(cur.rowcount or 0)
    cur.execute(
        "DELETE FROM knowledge_files f WHERE NOT EXISTS "
        "(SELECT 1 FROM knowledge_file_versions v WHERE v.file_id = f.id)"
    )
    cur.execute(
        "UPDATE knowledge_files f SET latest_version = newest.version FROM "
        "(SELECT file_id, max(version) AS version FROM knowledge_file_versions GROUP BY file_id) "
        "AS newest WHERE newest.file_id = f.id AND newest.version <> f.latest_version"
    )
    return removed


def remove_orphaned_knowledge_objects(conn: Any, plane: Any) -> tuple[int, int]:
    """Remove from the file storage what the database no longer needs: (removed, failed).
    A row goes only after the storage confirmed; a failure is repeated by the next pass."""
    with conn.cursor() as cur:
        if not _table_exists(cur, {}, "knowledge_file_objects"):
            return 0, 0
        cur.execute(_ORPHANED_OBJECTS, (UPLOAD_HOURS,))
        orphans = [str(row[0]) for row in cur.fetchall()]
        removed = 0
        for artifact_id in orphans:
            try:
                gone = plane.delete_artifact(artifact_id) or plane.artifact_is_absent(artifact_id)
            except Exception:
                gone = False
            if gone:
                cur.execute(
                    "DELETE FROM knowledge_file_objects WHERE artifact_id = %s", (artifact_id,)
                )
                removed += 1
    conn.commit()
    return removed, len(orphans) - removed


__all__ = [
    "delete_or_count_knowledge_files",
    "delete_or_count_knowledge_leftovers",
    "delete_or_count_knowledge_revisions",
    "remove_orphaned_knowledge_objects",
]
