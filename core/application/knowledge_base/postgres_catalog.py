"""Bases, cards, published revisions and relations in PostgreSQL."""

from __future__ import annotations

import json
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any

from core.application.auth.permissions import VIEWER_ROLE, highest_system_role
from core.application.knowledge_base.storage import Row

_BASE_COLUMNS = """
    b.id::text, b.account_id::text, b.name, b.description, b.language, b.passage_chars, b.context_chars,
    b.owner_user_id::text, b.audience, b.workflow_read, b.workflow_update, b.workflow_only,
    b.filled_at, b.status,
    b.origin, b.read_only, b.snapshot_seq, b.created_at, b.created_by, b.updated_at,
    b.updated_by, b.package_extension_id, b.package_artifact_id, b.package_version,
    b.package_publisher, b.package_sha256, b.starting_categories, b.kind, b.belongs_to, COALESCE(w.id, p.id)::text AS place_id,
    COALESCE(w.display_name, p.name) AS place_name, u.username AS owner, COALESCE(NULLIF(u.display_name, ''), u.username, '')
        AS owner_name,
    ARRAY(SELECT r.key FROM user_roles ur JOIN roles r ON r.id = ur.role_id
           WHERE ur.user_id = u.id AND r.is_system) AS owner_roles,
    (SELECT count(*) FROM knowledge_cards c
      WHERE c.base_id = b.id AND c.published_revision IS NOT NULL) AS card_count,
    CASE WHEN b.kind = 'system' THEN (
        SELECT jsonb_build_object('card_id', c.id, 'card_key', c.card_key)
          FROM knowledge_cards c
          JOIN knowledge_card_revisions r
            ON r.card_id = c.id AND r.revision = c.published_revision
         WHERE c.base_id = b.id AND r.standard_jsonb -> 'manifest' IS NOT NULL
         ORDER BY c.id LIMIT 1) END AS system_card
"""
#: The taxonomies that other bases share with the types of this one, or with every base.
_SHARED_GROUPS = """
    COALESCE((
        SELECT jsonb_agg(shared.item || jsonb_build_object('base_id', o.id::text, 'base_name', o.name)
                         ORDER BY lower(o.name), o.id, shared.place)
          FROM knowledge_bases o
         CROSS JOIN LATERAL jsonb_array_elements(o.taxonomy_jsonb -> 'groups')
               WITH ORDINALITY AS shared(item, place)
         WHERE o.account_id = b.account_id AND o.id <> b.id AND o.status = 'active'
           AND (shared.item -> 'all_bases' = 'true'::jsonb
                OR shared.item -> 'type_ids' ?| ARRAY(
                    SELECT t.id::text FROM knowledge_types t WHERE t.base_id = b.id))
    ), '[]'::jsonb) AS shared_groups
"""
#: A workspace or project in the trash counts as deleted: the administrator chooses again.
_BASE_FROM = """
    FROM knowledge_bases b
    LEFT JOIN users u ON u.id = b.owner_user_id
    LEFT JOIN workspaces w ON w.id = b.workspace_id AND w.deleted_at IS NULL
    LEFT JOIN projects p ON p.id = b.project_id AND p.deleted_at IS NULL
"""
_CARD_COLUMNS = """
    c.id::text, c.base_id::text, c.account_id::text, c.card_key, c.owner_user_id::text,
    c.last_revision, c.published_revision, c.created_at, c.created_by,
    c.deleted_at, c.was_published, c.erase_files,
    COALESCE(NULLIF(u.display_name, ''), u.username, '') AS owner_name,
    b.name AS base_name, b.audience, b.status AS base_status, b.language,
    (SELECT r.content_jsonb ->> 'title' FROM knowledge_card_revisions r
      WHERE r.card_id = c.id AND r.revision = COALESCE(c.published_revision, c.last_revision))
        AS title
"""
_CARD_FROM = """
    FROM knowledge_cards c
    JOIN knowledge_bases b ON b.id = c.base_id
    LEFT JOIN users u ON u.id = c.owner_user_id
"""
_REVISION_COLUMNS = """
    card_id::text, revision, base_id::text, content_jsonb, type_id::text, fields_jsonb, standard_jsonb,
    content_hash, published_from, published_until, author, published_by, published_at,
    arrived_via
"""
#: The settings an administrator may change; the names go into SQL.
_BASE_SETTINGS = frozenset(
    {
        "name",
        "description",
        "language",
        "owner_user_id",
        "audience",
        "kind",
        "belongs_to",
        "workspace_id",
        "project_id",
        "status",
        "taxonomy_jsonb",
        "passage_chars",
        "context_chars",
        "starting_categories",
        "workflow_read",
        "workflow_update",
        "workflow_only",
        "updated_by",
        "package_version",
        "package_publisher",
        "package_sha256",
    }
)


#: Rows that go to the database in one statement.
CHUNK = 500


def in_chunks(rows: Sequence[Any]) -> Iterator[Sequence[Any]]:
    for start in range(0, len(rows), CHUNK):
        yield rows[start : start + CHUNK]


def as_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _with_owner_role(row: Row) -> Row:
    roles = row.pop("owner_roles", None) or []
    row["owner_role"] = highest_system_role(roles) or VIEWER_ROLE
    return row


class CatalogStorage:
    def __init__(self, cur: Any) -> None:
        self.cur = cur

    def _one(self, query: str, params: Sequence[Any]) -> Row | None:
        self.cur.execute(query, tuple(params))
        row = self.cur.fetchone()
        return dict(row) if row is not None else None

    def _all(self, query: str, params: Sequence[Any]) -> list[Row]:
        self.cur.execute(query, tuple(params))
        return [dict(row) for row in self.cur.fetchall()]

    def _in_chunks(self, query: str, rows: Sequence[Mapping[str, Any]], **params: Any) -> None:
        """Write many rows, given to the query as the JSON array ``rows``."""
        for chunk in in_chunks(rows):
            self.cur.execute(query, {**params, "rows": as_json(chunk)})

    # -- bases -------------------------------------------------------------------------

    def insert_base(self, values: Mapping[str, Any]) -> str:
        row = self._one(
            """
            INSERT INTO knowledge_bases (
                account_id, name, description, language, audience, owner_user_id, kind,
                belongs_to, workspace_id, project_id, starting_categories, created_by, updated_by, passage_chars, context_chars
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)
            RETURNING id::text
            """,
            (
                values["account_id"],
                values["name"],
                values["description"],
                values["language"],
                values["audience"],
                values["owner_user_id"],
                values["kind"],
                values["belongs_to"],
                values["workspace_id"],
                values["project_id"],
                as_json(list(values.get("starting_categories") or ())),
                values["created_by"],
                values["created_by"],
                values["passage_chars"],
                values["context_chars"],
            ),
        )
        assert row is not None
        return str(row["id"])

    def insert_package_base(self, values: Mapping[str, Any]) -> None:
        """A base that comes with an extension. Its ID is given, so that links to it and
        the workflows that name it still find it after the extension is installed again."""
        self.cur.execute(
            """
            INSERT INTO knowledge_bases (
                id, account_id, name, description, language, kind, origin, read_only,
                package_extension_id, package_artifact_id, package_version,
                package_publisher, package_sha256, created_by, updated_by
            ) VALUES (%s, %s, %s, %s, %s, %s, 'publisher', true, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                values["id"],
                values["account_id"],
                values["name"],
                values["description"],
                values["language"],
                values["kind"],
                values["package_extension_id"],
                values["package_artifact_id"],
                values["package_version"],
                values["package_publisher"],
                values["package_sha256"],
                values["updated_by"],
                values["updated_by"],
            ),
        )

    def package_bases(self, account_id: str, extension_id: str, *, lock: bool = False) -> list[Row]:
        """Every base an extension brought to the account, archived ones too."""
        if lock:
            self.cur.execute(
                "SELECT 1 FROM knowledge_bases WHERE account_id = %s "
                "AND package_extension_id = %s ORDER BY id FOR UPDATE",
                (account_id, extension_id),
            )
        rows = self._all(
            f"SELECT {_BASE_COLUMNS} {_BASE_FROM} "  # nosec B608
            "WHERE b.account_id = %s AND b.package_extension_id = %s ORDER BY lower(b.name), b.id",
            (account_id, extension_id),
        )
        return [_with_owner_role(row) for row in rows]

    def package_enabled(self, account_id: str, extension_id: str) -> bool:
        return bool(
            self._one(
                "SELECT 1 AS found FROM extension_installs "
                "WHERE account_id = %s AND extension_id = %s AND state = 'active'",
                (account_id, extension_id),
            )
        )

    def package_templates(self, account_id: str) -> list[Row]:
        """The structures that enabled extensions of the account offer for a new base."""
        return self._all(
            """
            SELECT p.extension_id, p.artifact_id AS template_id, p.projection_jsonb,
                   COALESCE(r.descriptor_jsonb -> 'vendor' ->> 'vendor_name', '') AS publisher
              FROM extension_registry_projections p
              JOIN extension_installs i ON i.install_id = p.install_id
                   AND i.account_id = p.account_id AND i.state = 'active'
              LEFT JOIN extension_releases r ON r.release_id = p.release_id
             WHERE p.account_id = %s AND p.artifact_kind = 'knowledge_template' AND p.is_active
             ORDER BY lower(p.projection_jsonb ->> 'name'), p.extension_id, p.artifact_id
            """,
            (account_id,),
        )

    def base(
        self, account_id: str, base_id: str, *, lock: bool = False, trashed: bool = False
    ) -> Row | None:
        if lock:
            self.cur.execute(
                "SELECT 1 FROM knowledge_bases WHERE id = %s AND account_id = %s FOR UPDATE",
                (base_id, account_id),
            )
        row = self._one(
            f"SELECT {_BASE_COLUMNS}, b.taxonomy_jsonb, {_SHARED_GROUPS} {_BASE_FROM} WHERE b.id = %s AND b.account_id = %s "  # nosec B608
            "AND (b.deleted_at IS NOT NULL) = %s",
            (base_id, account_id, trashed),
        )
        return _with_owner_role(row) if row else None

    def bases(self, account_id: str, audiences: Collection[str], *, archived: bool) -> list[Row]:
        rows = self._all(
            f"SELECT {_BASE_COLUMNS} {_BASE_FROM} "  # nosec B608
            "WHERE b.account_id = %s AND b.audience = ANY(%s) AND (%s OR b.status = 'active') "
            "AND b.deleted_at IS NULL "
            "ORDER BY b.status, lower(b.name), b.id",
            (account_id, sorted(audiences), archived),
        )
        return [_with_owner_role(row) for row in rows]

    def update_base(self, base_id: str, values: Mapping[str, Any]) -> None:
        names = sorted(values)
        if not set(names) <= _BASE_SETTINGS:
            raise ValueError("unknown knowledge base setting")
        assignments = ", ".join(f"{name} = %s" for name in names)
        self.cur.execute(
            f"UPDATE knowledge_bases SET {assignments}, updated_at = now() WHERE id = %s",  # nosec B608
            (
                *(
                    as_json(values[name])
                    if name in {"taxonomy_jsonb", "starting_categories"}
                    else values[name]
                    for name in names
                ),
                base_id,
            ),
        )

    def delete_base(self, base_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_bases WHERE id = %s", (base_id,))

    def trash_base(self, base_id: str, actor: str) -> None:
        self.cur.execute(
            "UPDATE knowledge_bases SET deleted_at = now(), deleted_by = %s, "
            "restore_status = status, status = 'archived' WHERE id = %s",
            (actor, base_id),
        )

    def untrash_base(self, base_id: str) -> None:
        self.cur.execute(
            "UPDATE knowledge_bases SET deleted_at = NULL, deleted_by = NULL, "
            "status = restore_status, restore_status = NULL WHERE id = %s",
            (base_id,),
        )

    def user_id(self, username: str) -> str | None:
        row = self._one("SELECT id::text FROM users WHERE username = %s", (username,))
        return str(row["id"]) if row else None

    def account_users(self, account_id: str) -> list[Row]:
        rows = self._all(
            """
            SELECT u.id::text, u.username,
                   COALESCE(NULLIF(u.display_name, ''), u.username) AS name,
                   ARRAY(SELECT r.key FROM user_roles ur JOIN roles r ON r.id = ur.role_id
                          WHERE ur.user_id = u.id AND r.is_system) AS owner_roles
              FROM users u
              JOIN user_account_memberships m ON m.user_id = u.id
             WHERE m.account_id = %s AND u.is_active
             ORDER BY lower(COALESCE(NULLIF(u.display_name, ''), u.username)), u.id
            """,
            (account_id,),
        )
        return [_with_owner_role(row) for row in rows]

    def places(self, account_id: str) -> dict[str, list[Row]]:
        return {
            "workspace": self._all(
                "SELECT id::text, display_name AS name FROM workspaces "
                "WHERE account_id = %s AND deleted_at IS NULL ORDER BY lower(display_name), id",
                (account_id,),
            ),
            "project": self._all(
                "SELECT id::text, name, workspace_id::text FROM projects "
                "WHERE account_id = %s AND deleted_at IS NULL ORDER BY lower(name), id",
                (account_id,),
            ),
        }

    def next_snapshot(self, base_id: str) -> int:
        row = self._one(
            "UPDATE knowledge_bases SET snapshot_seq = snapshot_seq + 1 WHERE id = %s "
            "RETURNING snapshot_seq",
            (base_id,),
        )
        assert row is not None
        return int(row["snapshot_seq"])

    # -- cards -------------------------------------------------------------------------

    def card(self, base_id: str, card_id: str, *, trashed: bool = False) -> Row | None:
        return self._one(
            f"SELECT {_CARD_COLUMNS} {_CARD_FROM} WHERE c.base_id = %s AND c.id = %s "  # nosec B608
            "AND (c.deleted_at IS NOT NULL) = %s",
            (base_id, card_id, trashed),
        )

    def cards_by_id(self, account_id: str, card_ids: Collection[str]) -> dict[str, Row]:
        if not card_ids:
            return {}
        rows = self._all(
            f"SELECT {_CARD_COLUMNS} {_CARD_FROM} "  # nosec B608
            "WHERE c.account_id = %s AND c.id = ANY(%s::uuid[])",
            (account_id, sorted(card_ids)),
        )
        return {str(row["id"]): row for row in rows}

    def cards_by_key(self, base_id: str, keys: Collection[str]) -> dict[str, Row]:
        if not keys:
            return {}
        rows = self._all(
            f"SELECT {_CARD_COLUMNS} {_CARD_FROM} WHERE c.base_id = %s AND c.card_key = ANY(%s)",  # nosec B608
            (base_id, sorted(keys)),
        )
        return {str(row["card_key"]): row for row in rows}

    def upsert_cards(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self._in_chunks(
            """
            INSERT INTO knowledge_cards (
                id, base_id, account_id, card_key, owner_user_id, last_revision,
                published_revision, created_by
            )
            SELECT r.id, r.base_id, r.account_id, r.card_key, r.owner_user_id, r.revision,
                   r.revision, r.created_by
              FROM jsonb_to_recordset(%(rows)s::jsonb) AS r (
                   id uuid, base_id uuid, account_id uuid, card_key text, owner_user_id uuid,
                   revision integer, created_by text)
            ON CONFLICT (id) DO UPDATE
               SET owner_user_id = COALESCE(EXCLUDED.owner_user_id, knowledge_cards.owner_user_id),
                   last_revision = EXCLUDED.last_revision,
                   published_revision = EXCLUDED.published_revision,
                   deleted_at = NULL, deleted_by = NULL, was_published = false,
                   erase_files = false, updated_at = now()
            """,
            rows,
        )

    def unpublish_cards(self, card_ids: Collection[str]) -> None:
        self.cur.execute(
            "UPDATE knowledge_cards SET published_revision = NULL, updated_at = now() "
            "WHERE id = ANY(%s::uuid[])",
            (sorted(card_ids),),
        )

    def set_owner(self, card_id: str, user_id: str) -> None:
        self.cur.execute(
            "UPDATE knowledge_cards SET owner_user_id = %s, updated_at = now() WHERE id = %s",
            (user_id, card_id),
        )

    def transfer_cards(self, base_id: str, from_user: str | None, to_user: str) -> int:
        self.cur.execute(
            "UPDATE knowledge_cards SET owner_user_id = %s, updated_at = now() "
            "WHERE base_id = %s AND owner_user_id IS NOT DISTINCT FROM %s::uuid",
            (to_user, base_id, from_user),
        )
        return int(self.cur.rowcount)

    def delete_card(self, card_id: str) -> None:
        self.cur.execute("DELETE FROM knowledge_cards WHERE id = %s", (card_id,))

    def trash_card(
        self, card_id: str, actor: str, *, was_published: bool, erase_files: bool
    ) -> None:
        self.cur.execute(
            "UPDATE knowledge_cards SET deleted_at = now(), deleted_by = %s, was_published = %s, "
            "erase_files = %s, updated_at = now() WHERE id = %s",
            (actor, was_published, erase_files, card_id),
        )

    def untrash_card(self, card_id: str) -> None:
        self.cur.execute(
            "UPDATE knowledge_cards SET deleted_at = NULL, deleted_by = NULL, "
            "was_published = false, erase_files = false, updated_at = now() WHERE id = %s",
            (card_id,),
        )

    # -- revisions ---------------------------------------------------------------------

    def insert_revisions(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self._in_chunks(
            """
            INSERT INTO knowledge_card_revisions (
                card_id, revision, base_id, content_jsonb, type_id, fields_jsonb, standard_jsonb,
                content_hash, published_from, author, published_by, arrived_via
            )
            SELECT r.card_id, r.revision, r.base_id, r.content_jsonb, r.type_id, r.fields_jsonb,
                   r.standard_jsonb, r.content_hash, r.published_from, r.author, r.published_by,
                   r.arrived_via
              FROM jsonb_to_recordset(%(rows)s::jsonb) AS r (
                   card_id uuid, revision integer, base_id uuid, content_jsonb jsonb,
                   type_id uuid, fields_jsonb jsonb, standard_jsonb jsonb, content_hash text,
                   published_from bigint, author text, published_by text, arrived_via text)
            """,
            rows,
        )

    def close_revisions(self, card_ids: Collection[str], snapshot_seq: int) -> None:
        self.cur.execute(
            "UPDATE knowledge_card_revisions SET published_until = %s "
            "WHERE card_id = ANY(%s::uuid[]) AND published_until IS NULL",
            (snapshot_seq, sorted(card_ids)),
        )

    def revision(self, card_id: str, revision: int) -> Row | None:
        return self._one(
            f"SELECT {_REVISION_COLUMNS} FROM knowledge_card_revisions "  # nosec B608
            "WHERE card_id = %s AND revision = %s",
            (card_id, revision),
        )

    def revisions_of(self, wanted: Mapping[str, int]) -> dict[str, Row]:
        if not wanted:
            return {}
        rows = self._all(
            f"SELECT {_REVISION_COLUMNS} FROM knowledge_card_revisions "  # nosec B608
            "WHERE (card_id, revision) IN (SELECT * FROM unnest(%s::uuid[], %s::integer[]))",
            (list(wanted), list(wanted.values())),
        )
        return {str(row["card_id"]): row for row in rows}

    def revisions(self, card_id: str) -> list[Row]:
        return self._all(
            f"SELECT {_REVISION_COLUMNS} FROM knowledge_card_revisions "  # nosec B608
            "WHERE card_id = %s ORDER BY revision DESC",
            (card_id,),
        )

    def published(self, base_id: str, type_id: str | None = None) -> list[Row]:
        return self._all(
            """
            SELECT c.id::text AS card_id, c.card_key, r.revision, r.content_jsonb,
                   r.type_id::text, r.fields_jsonb, r.standard_jsonb, r.arrived_via
              FROM knowledge_cards c
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
             WHERE c.base_id = %s AND (%s::uuid IS NULL OR r.type_id = %s::uuid)
             ORDER BY c.id
            """,
            (base_id, type_id, type_id),
        )

    def system_card(self, base_id: str) -> Row | None:
        return self._one(
            """
            SELECT c.id::text AS card_id, c.card_key, r.standard_jsonb, r.published_at
              FROM knowledge_cards c
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
             WHERE c.base_id = %s AND r.standard_jsonb -> 'manifest' IS NOT NULL
             ORDER BY c.id LIMIT 1
            """,
            (base_id,),
        )

    # -- relations ---------------------------------------------------------------------

    def relations(self, account_id: str, card_ids: Collection[str]) -> list[Row]:
        if not card_ids:
            return []
        ids = sorted(card_ids)
        return self._all(
            """
            SELECT r.kind, r.author, r.created_at,
                   s.id::text AS source_card_id, s.base_id::text AS source_base_id,
                   s.published_revision AS source_revision,
                   sr.content_jsonb ->> 'title' AS source_title, sb.audience AS source_audience,
                   sb.name AS source_base_name,
                   COALESCE(sr.standard_jsonb ->> 'absent', '') = 'marked' AS source_marked,
                   t.id::text AS target_card_id, t.base_id::text AS target_base_id,
                   t.published_revision AS target_revision,
                   tr.content_jsonb ->> 'title' AS target_title, tb.audience AS target_audience,
                   tb.name AS target_base_name,
                   COALESCE(tr.standard_jsonb ->> 'absent', '') = 'marked' AS target_marked
              FROM knowledge_relations r
              JOIN knowledge_cards s ON s.id = r.source_card_id
              JOIN knowledge_bases sb ON sb.id = s.base_id AND sb.status = 'active'
              JOIN knowledge_card_revisions sr
                ON sr.card_id = s.id AND sr.revision = s.published_revision
              JOIN knowledge_cards t ON t.id = r.target_card_id
              JOIN knowledge_bases tb ON tb.id = t.base_id AND tb.status = 'active'
              JOIN knowledge_card_revisions tr
                ON tr.card_id = t.id AND tr.revision = t.published_revision
             WHERE r.account_id = %s
               AND (r.source_card_id = ANY(%s::uuid[]) OR r.target_card_id = ANY(%s::uuid[]))
             ORDER BY r.kind, lower(tr.content_jsonb ->> 'title'), t.id, s.id
            """,
            (account_id, ids, ids),
        )

    def replace_relations(
        self, account_id: str, relations: Mapping[str, Sequence[tuple[str, str]]], author: str
    ) -> None:
        rows = [
            (card_id, kind, target)
            for card_id, links in relations.items()
            for kind, target in links
        ]
        wanted = [[row[part] for row in rows] for part in range(3)]
        self.cur.execute(
            """
            DELETE FROM knowledge_relations r
             WHERE r.source_card_id = ANY(%s::uuid[])
               AND NOT EXISTS (
                   SELECT 1 FROM unnest(%s::uuid[], %s::text[], %s::uuid[])
                       AS kept(source, kind, target)
                    WHERE kept.source = r.source_card_id AND kept.kind = r.kind
                      AND kept.target = r.target_card_id)
            """,
            (list(relations), *wanted),
        )
        self.cur.execute(
            """
            INSERT INTO knowledge_relations (
                account_id, source_card_id, target_card_id, kind, author)
            SELECT %s, wanted.source, wanted.target, wanted.kind, %s
              FROM unnest(%s::uuid[], %s::text[], %s::uuid[]) AS wanted(source, kind, target)
              JOIN knowledge_cards t ON t.id = wanted.target AND t.account_id = %s
            ON CONFLICT DO NOTHING
            """,
            (account_id, author, *wanted, account_id),
        )

    def restore_relations(self, account_id: str, base_id: str, card_ids: Collection[str]) -> None:
        self.cur.execute(
            """
            INSERT INTO knowledge_relations (
                account_id, source_card_id, target_card_id, kind, author)
            SELECT c.account_id, c.id, t.id, link.item ->> 'kind', r.author
              FROM knowledge_cards c
              JOIN knowledge_card_revisions r
                ON r.card_id = c.id AND r.revision = c.published_revision
             CROSS JOIN LATERAL
                   jsonb_array_elements(r.content_jsonb -> 'relations') AS link(item)
              JOIN knowledge_cards t ON t.id::text = link.item ->> 'card_id'
             WHERE c.account_id = %s AND c.base_id <> %s AND t.id = ANY(%s::uuid[])
               AND t.account_id = c.account_id
            ON CONFLICT DO NOTHING
            """,
            (account_id, base_id, list(card_ids)),
        )


__all__ = ["CatalogStorage", "as_json", "in_chunks"]
