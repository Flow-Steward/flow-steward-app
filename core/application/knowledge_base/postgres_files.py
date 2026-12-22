"""The original files of a base in PostgreSQL. The files themselves are in the file storage."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from core.application.knowledge_base.postgres_catalog import as_json
from core.application.knowledge_base.postgres_runs import RunStorage
from core.application.knowledge_base.storage import Row

_VERSION = """
    v.file_id::text, v.version, v.base_id::text, v.artifact_id, v.file_name, v.content_type,
    v.size_bytes, v.sha256, v.document_date, v.arrived_via, v.job_id::text, v.added_by,
    v.added_at, v.was_used, f.name, f.admins_only, f.latest_version, f.created_by
"""
_VERSIONS = (
    f"SELECT {_VERSION} FROM knowledge_file_versions v JOIN knowledge_files f ON f.id = v.file_id"
)


class FileStorage(RunStorage):
    def insert_file_object(self, artifact_id: str, account_id: str, base_id: str) -> None:
        self.cur.execute(
            "INSERT INTO knowledge_file_objects (artifact_id, account_id, base_id) "
            "VALUES (%s, %s, %s)",
            (artifact_id, account_id, base_id),
        )

    def drop_file_object(self, artifact_id: str) -> None:
        self.cur.execute(
            "UPDATE knowledge_file_objects SET removing = true WHERE artifact_id = %s",
            (artifact_id,),
        )

    def forget_file_object(self, artifact_id: str) -> None:
        """The storage confirmed the removal. An object with a version is never forgotten."""
        self.cur.execute(
            "DELETE FROM knowledge_file_objects WHERE artifact_id = %s AND removing",
            (artifact_id,),
        )

    def insert_file(self, values: Mapping[str, Any]) -> str:
        row = self._one(
            "INSERT INTO knowledge_files (base_id, name, admins_only, created_by) "
            "VALUES (%s, %s, %s, %s) RETURNING id::text",
            (values["base_id"], values["name"], values["admins_only"], values["created_by"]),
        )
        assert row is not None
        return str(row["id"])

    def insert_file_version(self, values: Mapping[str, Any]) -> None:
        self.cur.execute(
            """
            INSERT INTO knowledge_file_versions (
                file_id, version, base_id, artifact_id, file_name, content_type, size_bytes,
                sha256, document_date, arrived_via, job_id, added_by
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            tuple(
                values[name]
                for name in (
                    "file_id",
                    "version",
                    "base_id",
                    "artifact_id",
                    "file_name",
                    "content_type",
                    "size_bytes",
                    "sha256",
                    "document_date",
                    "arrived_via",
                    "job_id",
                    "added_by",
                )
            ),
        )
        self.cur.execute(
            "UPDATE knowledge_files SET latest_version = %s WHERE id = %s",
            (values["version"], values["file_id"]),
        )

    def set_file_access(self, file_id: str, *, admins_only: bool) -> None:
        self.cur.execute(
            "UPDATE knowledge_files SET admins_only = %s WHERE id = %s", (admins_only, file_id)
        )

    def file_versions(self, base_id: str, file_ids: Collection[str]) -> list[Row]:
        return self._all(
            f"{_VERSIONS} WHERE v.base_id = %s AND v.file_id = ANY(%s::uuid[]) "  # nosec B608
            "ORDER BY v.file_id, v.version DESC",
            (base_id, sorted(file_ids)),
        )

    def file_by_name(self, base_id: str, name: str) -> Row | None:
        return self._one(
            f"{_VERSIONS} WHERE v.base_id = %s AND lower(f.name) = lower(%s) "  # nosec B608
            "AND v.version = f.latest_version ORDER BY f.created_at, f.id LIMIT 1",
            (base_id, name),
        )

    def file_by_content(self, base_id: str, sha256: str) -> Row | None:
        return self._one(
            f"{_VERSIONS} WHERE v.base_id = %s AND v.sha256 = %s",  # nosec B608
            (base_id, sha256),
        )

    def files(self, base_id: str) -> list[Row]:
        return self._all(
            f"""
            SELECT versions.*, COALESCE(used.published, 0) AS card_count,
                   COALESCE(used.kept, 0) AS use_count
              FROM ({_VERSIONS} WHERE v.base_id = %s) AS versions
              LEFT JOIN LATERAL (
                  SELECT count(*) AS kept,
                         count(DISTINCT u.card_id) FILTER (
                             WHERE c.published_revision = u.revision) AS published
                    FROM knowledge_file_uses u
                    LEFT JOIN knowledge_cards c ON c.id = u.card_id
                   WHERE u.file_id = versions.file_id::uuid AND u.version = versions.version
              ) AS used ON true
             ORDER BY lower(versions.name), versions.file_id, versions.version DESC
            """,  # nosec B608
            (base_id,),
        )

    def cards_of_file(self, file_id: str) -> list[Row]:
        return self._all(
            """
            SELECT DISTINCT ON (c.id) c.id::text AS card_id, c.card_key, u.version,
                   r.revision, r.content_jsonb ->> 'title' AS title,
                   c.published_revision IS NOT NULL AS published
              FROM knowledge_file_uses u
              JOIN knowledge_cards c ON c.id = u.card_id
              JOIN knowledge_card_revisions r ON r.card_id = c.id AND r.revision = u.revision
             WHERE u.file_id = %s
               AND u.revision = COALESCE(c.published_revision, c.last_revision)
             ORDER BY c.id, u.version DESC
            """,
            (file_id,),
        )

    def files_of_card(self, card_id: str) -> list[Row]:
        return self._all(
            """
            SELECT f.id::text AS file_id, f.name,
                   (SELECT count(DISTINCT o.card_id) FROM knowledge_file_uses o
                     WHERE o.file_id = f.id AND o.card_id <> %s) AS other_cards
              FROM knowledge_files f
             WHERE EXISTS (SELECT 1 FROM knowledge_file_uses u
                            WHERE u.file_id = f.id AND u.card_id = %s)
             ORDER BY lower(f.name), f.id
            """,
            (card_id, card_id),
        )

    def readable_files(self, file_ids: Collection[str], author: str) -> set[str]:
        rows = self._all(
            """
            SELECT f.id::text AS id FROM knowledge_files f
             WHERE f.id = ANY(%s::uuid[]) AND (
                 f.created_by = %s
                 OR EXISTS (SELECT 1 FROM knowledge_file_uses u
                              JOIN knowledge_cards c ON c.id = u.card_id
                             WHERE u.file_id = f.id AND c.published_revision = u.revision)
                 OR EXISTS (SELECT 1 FROM knowledge_file_uses u
                              JOIN knowledge_drafts d ON d.id = u.draft_id
                             WHERE u.file_id = f.id AND d.author = %s))
            """,
            (sorted(file_ids), author, author),
        )
        return {row["id"] for row in rows}

    def lock_files(self, file_ids: Collection[str]) -> None:
        self.cur.execute(
            "SELECT 1 FROM knowledge_files WHERE id = ANY(%s::uuid[]) ORDER BY id FOR KEY SHARE",
            (sorted(file_ids),),
        )

    def _use(
        self, card_id: str, column: str, holder: object, files: Sequence[tuple[str, int]]
    ) -> None:
        self.cur.execute(
            f"DELETE FROM knowledge_file_uses WHERE card_id = %s AND {column} = %s",  # nosec B608
            (card_id, holder),
        )
        if not files:
            return
        # A version removed meanwhile is left out: the card then says so.
        self.cur.execute(
            f"""
            INSERT INTO knowledge_file_uses (file_id, version, card_id, {column})
            SELECT DISTINCT v.file_id, v.version, %s::uuid, %s::{"integer" if column == "revision" else "uuid"}
              FROM unnest(%s::uuid[], %s::integer[]) AS named (file_id, version)
              JOIN knowledge_file_versions v
                ON v.file_id = named.file_id AND v.version = named.version
            """,  # nosec B608
            (card_id, holder, [item[0] for item in files], [item[1] for item in files]),
        )

    def set_draft_files(
        self, draft_id: str, card_id: str, files: Sequence[tuple[str, int]]
    ) -> None:
        self._use(card_id, "draft_id", draft_id, files)

    def set_revision_files(
        self, card_id: str, revision: int, files: Sequence[tuple[str, int]]
    ) -> None:
        self._use(card_id, "revision", revision, files)
        self.cur.execute(
            "UPDATE knowledge_file_versions v SET was_used = true "
            "FROM knowledge_file_uses u WHERE u.card_id = %s AND u.revision = %s "
            "AND u.file_id = v.file_id AND u.version = v.version AND NOT v.was_used",
            (card_id, revision),
        )

    def move_sources(self, card_id: str, revision: int, sources: Sequence[Mapping]) -> None:
        self.cur.execute(
            "UPDATE knowledge_card_revisions "
            "SET content_jsonb = jsonb_set(content_jsonb, '{sources}', %s::jsonb) "
            "WHERE card_id = %s AND revision = %s",
            (as_json(list(sources)), card_id, revision),
        )

    def delete_file(self, file_id: str) -> None:
        """The file with its versions. Cards keep the name and the place."""
        self.cur.execute("SELECT 1 FROM knowledge_files WHERE id = %s FOR UPDATE", (file_id,))
        self.cur.execute("DELETE FROM knowledge_file_uses WHERE file_id = %s", (file_id,))
        self.cur.execute(
            "UPDATE knowledge_file_objects SET removing = true WHERE artifact_id IN "
            "(SELECT artifact_id FROM knowledge_file_versions WHERE file_id = %s)",
            (file_id,),
        )
        self.cur.execute("DELETE FROM knowledge_files WHERE id = %s", (file_id,))

    def insert_file_link(self, token_hash: str, file_id: str, version: int, minutes: int) -> None:
        self.cur.execute("DELETE FROM knowledge_file_links WHERE expires_at < now()")
        self.cur.execute(
            "INSERT INTO knowledge_file_links (token_hash, file_id, version, expires_at) "
            "VALUES (%s, %s, %s, now() + %s * INTERVAL '1 minute')",
            (token_hash, file_id, version, minutes),
        )

    def drop_file_links(self, base_id: str) -> None:
        self.cur.execute(
            "DELETE FROM knowledge_file_links l USING knowledge_files f "
            "WHERE f.id = l.file_id AND f.base_id = %s",
            (base_id,),
        )

    def use_file_link(self, token_hash: str) -> Row | None:
        """The file the link opens. The link works once."""
        used = self._one(
            "DELETE FROM knowledge_file_links WHERE token_hash = %s "
            "RETURNING file_id::text, version, expires_at > now() AS valid",
            (token_hash,),
        )
        if used is None or not used["valid"]:
            return None
        return self._one(
            f"{_VERSIONS} JOIN knowledge_bases b ON b.id = v.base_id AND b.status = 'active' "  # nosec B608
            "WHERE v.file_id = %s AND v.version = %s",
            (used["file_id"], used["version"]),
        )


__all__ = ["FileStorage"]
