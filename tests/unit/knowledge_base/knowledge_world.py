"""An in-memory knowledge storage with real transaction semantics, for the rules' tests.

The SQL side of the same methods is checked by tests/integration/test_knowledge_*.py.
"""

from __future__ import annotations

import copy
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from core.application.auth.permissions import PERMISSIONS, SYSTEM_ROLE_PERMISSIONS
from core.application.knowledge_base import removal
from core.application.knowledge_base.postgres_catalog import _BASE_SETTINGS
from core.application.knowledge_base.system_cards import is_marked
from core.application.management.scope import ScopeContext

ACCOUNT = "00000000-0000-0000-0000-000000000002"
OTHER_ACCOUNT = "00000000-0000-0000-0000-0000000000ff"
WORKSPACE = "20000000-0000-0000-0000-000000000001"
PROJECT = "20000000-0000-0000-0000-000000000002"
NOW = datetime(2027, 1, 15, tzinfo=UTC)
USERS = {
    "anna": ("10000000-0000-0000-0000-000000000001", "admin"),
    "oleg": ("10000000-0000-0000-0000-000000000002", "operator"),
    "olga": ("10000000-0000-0000-0000-000000000003", "operator"),
    "vera": ("10000000-0000-0000-0000-000000000004", "viewer"),
}


_NOT_TRASHED = {
    "deleted_at": None,
    "deleted_by": None,
    "was_published": False,
    "erase_files": False,
}
_BATCH_LISTS = ("problems", "missing", "newer")


def person(name: str, *, account: str = ACCOUNT, role: str | None = None) -> ScopeContext:
    role = role or USERS[name][1]
    granted = PERMISSIONS if role == "admin" else SYSTEM_ROLE_PERMISSIONS[role]
    return ScopeContext(
        account_id=account,
        actor_id=name,
        principal_type=role,
        auth_source="local",
        permissions=frozenset(granted),
    )


def token_of(scope: ScopeContext) -> ScopeContext:
    """The person's own token, with every access to knowledge a token can have."""
    return scope.model_copy(
        update={
            "auth_source": "pat",
            "token_scopes": frozenset({"read:*", "command:*", "admin:all", "knowledge.publish"}),
        }
    )


def erase_card(session, scope, base_id: str, card_id: str, **how) -> None:
    """As a person does it: into the trash, and out of it for good."""
    removal.trash_card(session, scope, base_id, card_id, **how)
    removal.erase(session, scope, removal.CARD, card_id)


def erase_base(session, scope, base_id: str) -> None:
    removal.trash_base(session, scope, base_id)
    removal.erase(session, scope, removal.BASE, base_id)


class MemoryStorage:
    def __init__(self) -> None:
        self.t: dict[str, Any] = {
            name: {}
            for name in (
                "bases",
                "types",
                "relation_kinds",
                "cards",
                "revisions",
                "drafts",
                "draft_cards",
                "passages",
                "snapshots",
                "batches",
                "upload_links",
                "sites",
                "states",
            )
        }
        self.t.update(
            relations=[],
            publications=[],
            erasures=[],
            audits=[],
            unanswered=[],
            reports=[],
            run_cards=[],
            reading_runs=[],
            restricted_runs=[],
            #: The versions of files, and (file, version, card, revision or draft) of their uses.
            files=[],
            file_uses=set(),
            file_objects={},
            #: (base, workflow, set, key) -> the record of another system.
            sync_records={},
            #: Set ID -> a set of links that were counted, with its links.
            computed={},
            #: (workflow, action, base) of the steps that name a base.
            uses=[],
            #: What enabled extensions offer as a structure for a new base.
            templates=[],
            #: The extensions that are switched off.
            disabled=[],
        )
        #: Workflows that exist, by ID, and the account's workspaces and projects.
        self.t["workflows"] = {"nightly": "Nightly report"}
        self.t["places"] = {
            "workspace": [{"id": WORKSPACE, "name": "Support"}],
            "project": [{"id": PROJECT, "name": "Shop", "workspace_id": WORKSPACE}],
        }
        #: What the vector index would answer, and how much it has not indexed yet.
        self.near: list[dict[str, Any]] = []
        self.waiting = 0
        self.fail_on: str | None = None

    def _maybe_fail(self, name: str) -> None:
        if self.fail_on == name:
            raise RuntimeError(f"storage failed in {name}")

    # bases
    def insert_base(self, values):
        base_id = str(uuid.uuid4())
        self.t["bases"][base_id] = {**self._new_base(), "id": base_id, **values}
        return base_id

    @staticmethod
    def _new_base():
        return {
            "workflow_read": False,
            "workflow_update": False,
            "workflow_only": False,
            "filled_at": None,
            "status": "active",
            "deleted_at": None,
            "origin": "company",
            "read_only": False,
            "snapshot_seq": 0,
            "updated_at": NOW,
            "starting_categories": [],
            **dict.fromkeys(
                (
                    "package_extension_id",
                    "package_artifact_id",
                    "package_version",
                    "package_publisher",
                    "package_sha256",
                ),
                "",
            ),
        }

    def _base_row(self, row):
        owner = next((n for n, (i, _r) in USERS.items() if i == row["owner_user_id"]), None)
        count = sum(
            card["base_id"] == row["id"] and card["published_revision"] is not None
            for card in self.t["cards"].values()
        )
        named = row["workspace_id"] or row["project_id"]
        place = next(
            (p for rows in self.t["places"].values() for p in rows if p["id"] == named), None
        )
        return {
            **copy.deepcopy(row),
            "place_id": place["id"] if place else None,
            "place_name": place["name"] if place else None,
            "owner_name": owner or "",
            "owner_role": USERS[owner][1] if owner else "viewer",
            "card_count": count,
            "system_card": self._described(row),
        }

    def _described(self, base):
        found = self.system_card(base["id"]) if base["kind"] == "system" else None
        return {name: found[name] for name in ("card_id", "card_key")} if found else None

    def base(self, account_id, base_id, *, lock=False, trashed=False):
        row = self.t["bases"].get(base_id)
        if not row or row["account_id"] != account_id or bool(row["deleted_at"]) != trashed:
            return None
        return {**self._base_row(row), "shared_groups": self._shared_groups(row)}

    def bases(self, account_id, audiences, *, archived):
        return [
            self._base_row(row)
            for row in self.t["bases"].values()
            if row["account_id"] == account_id
            and row["audience"] in audiences
            and (archived or row["status"] == "active")
            and not row["deleted_at"]
        ]

    def trash_base(self, base_id, actor):
        row = self.t["bases"][base_id]
        row.update(
            deleted_at=NOW, deleted_by=actor, restore_status=row["status"], status="archived"
        )

    def untrash_base(self, base_id):
        row = self.t["bases"][base_id]
        row.update(
            deleted_at=None, deleted_by=None, status=row["restore_status"], restore_status=None
        )

    def update_base(self, base_id, values):
        # The same refusal as in SQL, where a setting has to be named.
        assert set(values) <= _BASE_SETTINGS, set(values) - _BASE_SETTINGS
        self.t["bases"][base_id].update(values)

    # what extensions bring
    def insert_package_base(self, values):
        assert values["id"] not in self.t["bases"]
        self.t["bases"][values["id"]] = {
            **self._new_base(),
            "origin": "publisher",
            "read_only": True,
            "audience": "administrators",
            "owner_user_id": None,
            "belongs_to": "company",
            "workspace_id": None,
            "project_id": None,
            **values,
        }

    def package_bases(self, account_id, extension_id, *, lock=False):
        return [
            self._base_row(row)
            for row in self.t["bases"].values()
            if (row["account_id"], row["package_extension_id"]) == (account_id, extension_id)
        ]

    def package_enabled(self, account_id, extension_id):
        return extension_id not in self.t["disabled"]

    def package_templates(self, account_id):
        return copy.deepcopy(self.t["templates"])

    def workflow_uses(self, account_id, base_id):
        return [
            {"workflow_id": workflow, "name": self.t["workflows"][workflow], "action": action}
            for workflow, action, base in self.t["uses"]
            if base == base_id
        ]

    def add_run_cards(self, job_id, account_id, step_id, action, cards):
        self.t["run_cards"] += [
            {"job_id": job_id, "step_id": step_id, "action": action, "card_id": c, "revision": r}
            for _base, c, r in cards
            if c in self.t["cards"]
        ]

    def restrict_run(self, job_id):
        self.t["restricted_runs"].append(job_id)

    def mark_reading_run(self, job_id):
        self.t["reading_runs"].append(job_id)

    def runs_of_card(self, card_id, limit):
        return [row for row in self.t["run_cards"] if row["card_id"] == card_id][:limit]

    def delete_base(self, base_id):
        del self.t["bases"][base_id]
        for card_id in [c["id"] for c in self.t["cards"].values() if c["base_id"] == base_id]:
            self.delete_card(card_id)
        for draft_id in [d["id"] for d in self.t["drafts"].values() if d["base_id"] == base_id]:
            self.delete_draft_cards(draft_id)
            del self.t["drafts"][draft_id]
        self.t["sync_records"] = {
            place: row for place, row in self.t["sync_records"].items() if place[0] != base_id
        }

    def user_id(self, username):
        return USERS.get(username, (None, None))[0]

    def account_users(self, account_id):
        return [
            {"id": i, "username": n, "name": n, "owner_role": role}
            for n, (i, role) in USERS.items()
        ]

    def places(self, account_id):
        return copy.deepcopy(self.t["places"])

    # types
    def structures(self, account_id, audiences):
        return [
            {
                **base,
                "types": self.types(base["id"]),
                "paths": [r["name"] for r in self.categories(base["id"], limit=2000)[0]],
                "tags": [r["name"] for r in self.tags(base["id"], "", limit=2000)[0]],
            }
            for base in self.bases(account_id, audiences, archived=False)
        ]

    def lock_bases(self, account_id, base_ids):
        pass

    def type_in_taxonomy(self, account_id, type_id):
        return any(
            type_id in group["type_ids"]
            for row in self.t["bases"].values()
            if row["account_id"] == account_id and row["status"] == "active"
            for group in (row.get("taxonomy_jsonb") or {}).get("groups", [])
        )

    def _shared_groups(self, base):
        own = {t["id"] for t in self.t["types"].values() if t["base_id"] == base["id"]}
        return [
            {**copy.deepcopy(group), "base_id": row["id"], "base_name": row["name"]}
            for row in sorted(self.t["bases"].values(), key=lambda row: row["name"].lower())
            if row["account_id"] == base["account_id"]
            and row["id"] != base["id"]
            and row["status"] == "active"
            for group in (row.get("taxonomy_jsonb") or {}).get("groups", [])
            if group.get("all_bases") or own.intersection(group["type_ids"])
        ]

    def uses_labels(self, base_id, key, terms, *, type_ids=None):
        rows = self.published(base_id)
        for draft in self.t["drafts"].values():
            if draft["base_id"] == base_id and draft["status"] in ("open", "submitted", "returned"):
                rows.extend(self.draft_cards(draft["id"]))
        return any(
            set(terms).intersection(row["content_jsonb"].get(key, []))
            and (type_ids is None or (row["type_id"] or "") in type_ids)
            for row in rows
        )

    def types(self, base_id):
        rows = [t for t in self.t["types"].values() if t["base_id"] == base_id]
        return sorted(copy.deepcopy(rows), key=lambda row: row["name"].lower())

    def readable_types(self, account_id, audiences, base_ids):
        bases = self.bases(account_id, audiences, archived=False)
        wanted = {b["id"] for b in bases if base_ids is None or b["id"] in base_ids}
        return [t for t in copy.deepcopy(self.t["types"]).values() if t["base_id"] in wanted]

    def insert_type(self, base_id, values):
        type_id = values["id"]
        self.t["types"][type_id] = {
            "id": type_id,
            "base_id": base_id,
            "name": values["name"],
            "definition_jsonb": copy.deepcopy(values["definition"]),
            "revision": 1,
        }
        return type_id

    def update_type(self, type_id, values):
        row = self.t["types"][type_id]
        row.update(
            name=values["name"],
            definition_jsonb=copy.deepcopy(values["definition"]),
            revision=row["revision"] + 1,
        )

    def delete_type(self, type_id):
        del self.t["types"][type_id]

    def _held(self, base_id=None):
        """(card, type, fields, whether it is the card's present text)."""
        for (card_id, number), row in self.t["revisions"].items():
            card = self.t["cards"][card_id]
            now = card["published_revision"] or card["last_revision"]
            yield card_id, row["type_id"], row["fields_jsonb"], number == now
        for (_draft, card_id), row in self.t["draft_cards"].items():
            yield card_id, row["type_id"], row["fields_jsonb"], True

    def type_usage(self, type_id):
        return len(
            {card for card, held, _f, present in self._held() if present and held == type_id}
        )

    def field_usage(self, base_id, type_id, keys):
        ever, now = {}, set()
        for card, held, fields, present in self._held():
            hidden = fields.get("_hidden", {}).get(type_id, {})
            for key in keys:
                if (held == type_id and key in fields) or key in hidden:
                    cards = ever.setdefault(key, set())
                    if held == type_id and present:
                        cards.add(card)
                        now.add(card)
        return {key: len(cards) for key, cards in ever.items()}, len(now)

    def workflows(self, account_id, workflow_ids):
        return {i: self.t["workflows"][i] for i in workflow_ids if i in self.t["workflows"]}

    def cards_about_workflow(self, account_id, audiences, workflow_id):
        return [
            card_id
            for card_id, row in self.published_cards(
                account_id, audiences, list(self.t["cards"])
            ).items()
            if workflow_id in row["content_jsonb"].get("workflows", ())
        ]

    def next_snapshot(self, base_id):
        self.t["bases"][base_id]["snapshot_seq"] += 1
        return self.t["bases"][base_id]["snapshot_seq"]

    # cards
    def _card_row(self, card):
        base = self.t["bases"][card["base_id"]]
        revision = card["published_revision"] or card["last_revision"]
        return {
            **copy.deepcopy(card),
            "base_name": base["name"],
            "audience": base["audience"],
            "base_status": base["status"],
            "language": base["language"],
            "owner_name": "",
            "title": self.t["revisions"][card["id"], revision]["content_jsonb"]["title"],
        }

    def card(self, base_id, card_id, *, trashed=False):
        card = self.t["cards"].get(card_id)
        if not card or card["base_id"] != base_id or bool(card["deleted_at"]) != trashed:
            return None
        return self._card_row(card)

    def cards_by_id(self, account_id, card_ids):
        return {
            card_id: self._card_row(self.t["cards"][card_id])
            for card_id in card_ids
            if card_id in self.t["cards"] and self.t["cards"][card_id]["account_id"] == account_id
        }

    def cards_by_key(self, base_id, keys):
        return {
            card["card_key"]: self._card_row(card)
            for card in self.t["cards"].values()
            if card["base_id"] == base_id and card["card_key"] in keys
        }

    def upsert_cards(self, rows):
        for values in rows:
            self._upsert_card(values)

    def _upsert_card(self, values):
        old = self.t["cards"].get(values["id"], {})
        self.t["cards"][values["id"]] = {
            "id": values["id"],
            "base_id": values["base_id"],
            "account_id": values["account_id"],
            "card_key": old.get("card_key", values["card_key"]),
            "owner_user_id": values["owner_user_id"] or old.get("owner_user_id"),
            "last_revision": values["revision"],
            "published_revision": values["revision"],
            **_NOT_TRASHED,
        }

    def trash_card(self, card_id, actor, *, was_published, erase_files):
        self.t["cards"][card_id].update(
            deleted_at=NOW, deleted_by=actor, was_published=was_published, erase_files=erase_files
        )

    def untrash_card(self, card_id):
        self.t["cards"][card_id].update(_NOT_TRASHED)

    def unpublish_cards(self, card_ids):
        for card_id in card_ids:
            self.t["cards"][card_id]["published_revision"] = None

    def set_owner(self, card_id, user_id):
        self.t["cards"][card_id]["owner_user_id"] = user_id

    def transfer_cards(self, base_id, from_user, to_user):
        moved = [
            card
            for card in self.t["cards"].values()
            if card["base_id"] == base_id and card["owner_user_id"] == from_user
        ]
        for card in moved:
            card["owner_user_id"] = to_user
        return len(moved)

    def delete_card(self, card_id):
        del self.t["cards"][card_id]
        self.t["sync_records"] = {
            place: row for place, row in self.t["sync_records"].items() if row["card_id"] != card_id
        }
        self.t["passages"].pop(card_id, None)
        self.t["revisions"] = {k: v for k, v in self.t["revisions"].items() if k[0] != card_id}
        self.t["relations"] = [
            r for r in self.t["relations"] if card_id not in (r["source"], r["target"])
        ]

    def insert_revisions(self, rows):
        for values in rows:
            self._maybe_fail("insert_revision")
            self._insert_revision(values)

    def _insert_revision(self, values):
        self.t["revisions"][values["card_id"], values["revision"]] = {
            **copy.deepcopy(dict(values)),
            "published_until": None,
            "published_at": NOW,
        }

    def close_revisions(self, card_ids, snapshot_seq):
        for card_id in card_ids:
            for (owner, _number), row in self.t["revisions"].items():
                if owner == card_id and row["published_until"] is None:
                    row["published_until"] = snapshot_seq

    def revision(self, card_id, revision):
        return copy.deepcopy(self.t["revisions"].get((card_id, revision)))

    def revisions_of(self, wanted):
        rows = {card_id: self.revision(card_id, number) for card_id, number in wanted.items()}
        return {card_id: row for card_id, row in rows.items() if row}

    def revisions(self, card_id):
        rows = [row for (owner, _n), row in self.t["revisions"].items() if owner == card_id]
        return sorted(copy.deepcopy(rows), key=lambda row: -row["revision"])

    def published(self, base_id, type_id=None):
        return [
            {**self.revision(c["id"], c["published_revision"]), "card_key": c["card_key"]}
            for c in self.t["cards"].values()
            if c["base_id"] == base_id
            and c["published_revision"]
            and type_id in (None, self.revision(c["id"], c["published_revision"])["type_id"])
        ]

    def system_card(self, base_id):
        return next(
            (row for row in self.published(base_id) if row["standard_jsonb"].get("manifest")), None
        )

    def relations(self, account_id, card_ids):
        rows = []
        for relation in self.t["relations"]:
            ends = [self.t["cards"][relation[end]] for end in ("source", "target")]
            if not {relation["source"], relation["target"]} & set(card_ids):
                continue
            if any(card["published_revision"] is None for card in ends):
                continue
            row = {"kind": relation["kind"], "author": relation["author"]}
            for name, card in zip(("source", "target"), ends, strict=True):
                view = self._card_row(card)
                row |= {
                    f"{name}_card_id": card["id"],
                    f"{name}_base_id": card["base_id"],
                    f"{name}_base_name": view["base_name"],
                    f"{name}_revision": card["published_revision"],
                    f"{name}_title": view["title"],
                    f"{name}_audience": view["audience"],
                    f"{name}_marked": is_marked(
                        self.t["revisions"][card["id"], card["published_revision"]][
                            "standard_jsonb"
                        ]
                    ),
                }
            rows.append(row)
        return rows

    def replace_relations(self, account_id, relations, author):
        for card_id, links in relations.items():
            self._replace_relations(card_id, links, author)

    def restore_relations(self, account_id, base_id, card_ids):
        for card in self.t["cards"].values():
            if card["base_id"] == base_id or card["published_revision"] is None:
                continue
            content = self.t["revisions"][card["id"], card["published_revision"]]["content_jsonb"]
            known = {(r["source"], r["kind"], r["target"]) for r in self.t["relations"]}
            for link in content["relations"]:
                found = (card["id"], link["kind"], link["card_id"])
                if link["card_id"] in card_ids and found not in known:
                    self.t["relations"].append(
                        {"source": found[0], "kind": found[1], "target": found[2], "author": ""}
                    )

    def _replace_relations(self, card_id, relations, author):
        old = {(r["kind"], r["target"]): r for r in self.t["relations"] if r["source"] == card_id}
        self.t["relations"] = [r for r in self.t["relations"] if r["source"] != card_id]
        for kind, target in relations:
            self.t["relations"].append(
                old.get((kind, target))
                or {"source": card_id, "target": target, "kind": kind, "author": author}
            )

    def links(self, account_id, card_ids):
        rows = self.relations(account_id, card_ids)
        return [(r["source_card_id"], r["target_card_id"], r["kind"]) for r in rows]

    def readable_cards(self, account_id, audiences, card_ids):
        return set(self.published_cards(account_id, audiences, card_ids))

    # kinds of relations
    def relation_kinds(self, account_id, *, lock=""):
        rows = self.t["relation_kinds"].values()
        return [copy.deepcopy(row) for row in rows if row["account_id"] == account_id]

    def insert_relation_kind(self, account_id, values):
        kind_id = values["id"]
        self.t["relation_kinds"][kind_id] = {
            **copy.deepcopy(dict(values)),
            "account_id": account_id,
            "revision": 1,
        }
        return kind_id

    def update_relation_kind(self, kind_id, values):
        row = self.t["relation_kinds"][kind_id]
        row.update(copy.deepcopy(dict(values)), revision=row["revision"] + 1)

    def delete_relation_kind(self, kind_id):
        del self.t["relation_kinds"][kind_id]

    def relation_kind_usage(self, account_id, kind_id):
        rows = [*self.t["revisions"].values(), *self.t["draft_cards"].values()]
        return len(
            {
                row["card_id"]
                for row in rows
                if any(link["kind"] == kind_id for link in row["content_jsonb"]["relations"])
            }
        )

    def relation_counts(self, account_id):
        return dict(Counter(row["kind"] for row in self.t["relations"]))

    def card_types(self, account_id, card_ids):
        cards = self.cards_by_id(account_id, card_ids)
        return {
            card_id: self.revision(card_id, card["published_revision"] or card["last_revision"])[
                "type_id"
            ]
            for card_id, card in cards.items()
        }

    def link_targets(self, account_id, audiences, *, base_id, type_ids, text, limit):
        rows = [
            {
                "card_id": card_id,
                "base_id": row["base_id"],
                "base_name": row["base_name"],
                "audience": row["audience"],
                "title": row["content_jsonb"]["title"],
                "entity_type": row["content_jsonb"]["entity_type"],
            }
            for card_id, row in self.published_cards(
                account_id, audiences, list(self.t["cards"])
            ).items()
            if (not type_ids or row["type_id"] in type_ids)
            and text.lower() in row["content_jsonb"]["title"].lower()
        ]
        return sorted(rows, key=lambda row: (row["base_id"] != base_id, row["title"]))[:limit]

    # drafts
    def insert_draft(self, values):
        draft_id = str(uuid.uuid4())
        self.t["drafts"][draft_id] = {
            "id": draft_id,
            "status": "open",
            "revision": 1,
            "comment": "",
            "updated_at": NOW,
            "sync_jsonb": {},
            **values,
        }
        return draft_id

    def draft(self, base_id, draft_id, *, lock=False):
        row = self.t["drafts"].get(draft_id)
        return copy.deepcopy(row) if row and row["base_id"] == base_id else None

    def draft_by_key(self, base_id, author, key):
        return next(
            (
                copy.deepcopy(row)
                for row in self.t["drafts"].values()
                if (row["base_id"], row["author"], row["idempotency_key"]) == (base_id, author, key)
            ),
            None,
        )

    def drafts(self, account_id, *, statuses, base_id=None, author=None):
        rows = []
        for row in self.t["drafts"].values():
            base = self.t["bases"][row["base_id"]]
            if (
                row["account_id"] == account_id
                and row["status"] in statuses
                and base["status"] == "active"
                and base_id in (None, row["base_id"])
                and author in (None, row["author"])
            ):
                cards = self.draft_cards(row["id"])
                batch = self.batch(row["id"]) or {}
                rows.append(
                    {
                        **copy.deepcopy(row),
                        "base_name": base["name"],
                        "audience": base["audience"],
                        "card_count": len(cards),
                        "first_title": cards[0]["content_jsonb"]["title"] if cards else None,
                        "workflow_only": base["workflow_only"],
                        "has_manifest": row["arrived_via"] == "import"
                        and any(card["standard_jsonb"].get("manifest") for card in cards),
                        "problem_count": len(batch.get("problems_jsonb") or ()),
                        "has_older": any(
                            card["card_id"] in (batch.get("newer_jsonb") or ()) for card in cards
                        ),
                    }
                )
        return rows

    def update_draft(self, draft_id, values):
        self.t["drafts"][draft_id].update(values)

    def draft_cards(self, draft_id):
        rows = [row for (owner, _c), row in self.t["draft_cards"].items() if owner == draft_id]
        return sorted(copy.deepcopy(rows), key=lambda row: row["card_key"])

    def upsert_draft_card(self, draft_id, values):
        row = {key: value for key, value in copy.deepcopy(dict(values)).items() if key != "change"}
        self.t["draft_cards"][draft_id, values["card_id"]] = row

    def upsert_draft_cards(self, draft_id, rows):
        for row in rows:
            self.upsert_draft_card(draft_id, row)

    def delete_draft_cards(self, draft_id, card_ids=None):
        doomed = [
            key
            for key in self.t["draft_cards"]
            if key[0] == draft_id and (card_ids is None or key[1] in card_ids)
        ]
        for key in doomed:
            del self.t["draft_cards"][key]
        return len(doomed)

    def delete_card_from_drafts(self, card_id):
        for key in [key for key in self.t["draft_cards"] if key[1] == card_id]:
            del self.t["draft_cards"][key]

    # records of other systems
    def sync_records(self, base_id, workflow_id, sync_set, keys=None):
        rows = []
        for (base, workflow, name, key), row in self.t["sync_records"].items():
            if (base, workflow, name) != (base_id, workflow_id, sync_set):
                continue
            if keys is not None and key not in keys:
                continue
            card = self.t["cards"].get(row["card_id"], {})
            state = {k: card.get(k) for k in ("published_revision", "last_revision", "deleted_at")}
            rows.append({**copy.deepcopy(row), "sync_set": name, "record_key": key, **state})
        return rows

    def sync_records_of_cards(self, card_ids):
        return {
            row["card_id"]: {
                **copy.deepcopy(row),
                "workflow_id": workflow,
                "sync_set": name,
                "record_key": key,
                "workflow_name": self.t["workflows"].get(workflow),
            }
            for (_base, workflow, name, key), row in self.t["sync_records"].items()
            if row["card_id"] in card_ids
        }

    def put_sync_records(self, base_id, workflow_id, sync_set, records):
        cards = {card for _k, _h, card, _o, _s in records if card}
        self.t["sync_records"] = {
            place: row
            for place, row in self.t["sync_records"].items()
            if row["card_id"] not in cards
        }
        for key, value, card_id, owned, rows_set in records:
            self.t["sync_records"][base_id, workflow_id, sync_set, key] = {
                "source_hash": value,
                "card_id": card_id,
                "owned": owned,
                "rows_set": rows_set,
                "gone_at": None,
            }

    def sets_of_files(self, base_id, workflow_id, sync_set):
        rows = self.t["sync_records"]
        filled = {
            (base, workflow, name)
            for (base, workflow, name, _key), row in rows.items()
            if self.t["cards"].get(row["card_id"], {}).get("published_revision")
        }
        return {
            key: row["rows_set"]
            for (base, workflow, name, key), row in rows.items()
            if (base, workflow, name) == (base_id, workflow_id, sync_set)
            and row["rows_set"] not in (None, sync_set)
            and (base, workflow, row["rows_set"]) in filled
        }

    def mark_sync_gone(self, card_ids):
        for row in self.t["sync_records"].values():
            if row["card_id"] in card_ids:
                row["gone_at"] = NOW

    def keep_gone_card(self, card_id):
        for row in self.t["sync_records"].values():
            if row["card_id"] == card_id and row["gone_at"]:
                row.update(owned=False, gone_at=None)

    def _people_did(self, base_id):
        """By card: what a person did last with it, as the SQL sees it."""
        of_card = {row["card_id"]: row for row in self.t["sync_records"].values()}
        for card_id, card in self.t["cards"].items():
            if card["base_id"] != base_id:
                continue
            record, number = of_card.get(card_id), card["published_revision"]
            via = self.revision(card_id, number)["arrived_via"] if number else None
            if record and not number and not record["gone_at"]:
                yield card_id, "withdrawn", via
            elif via not in (None, "workflow"):
                yield card_id, "corrected" if record else "own", via

    def cards_of_people(self, base_id):
        did = [what for _card, what, _via in self._people_did(base_id)]
        return {name: did.count(name) for name in ("corrected", "withdrawn", "own")}

    def read_again(self, base_id):
        did = {card: (what, via) for card, what, via in self._people_did(base_id)}
        touched = set()
        for (base, workflow, name, _key), row in self.t["sync_records"].items():
            what, via = did.get(row["card_id"], ("", None))
            if base == base_id and what:
                touched.add((workflow, name))
                row.update(source_hash="", gone_at=NOW if what == "withdrawn" else None)
                row["owned"] = row["owned"] or via == "restore"
        for (base, workflow, _name, _key), row in self.t["sync_records"].items():
            if base == base_id and not row["card_id"] and (workflow, row["rows_set"]) in touched:
                row["source_hash"] = ""

    def mark_filled(self, base_id):
        self.t["bases"][base_id]["filled_at"] = NOW

    def sync_drafts(self, base_id, workflow_id=None):
        return [
            copy.deepcopy(row)
            for row in self.t["drafts"].values()
            if row["base_id"] == base_id
            and row["sync_jsonb"].get("workflow_id")
            and workflow_id in (None, row["sync_jsonb"]["workflow_id"])
            and row["status"] in {"open", "submitted", "returned"}
        ]

    def put_newest_sync(self, base_id, workflow_id, sync_set, as_of, version):
        self.t["states"][base_id, workflow_id, sync_set] = (as_of, version)

    def newest_sync(self, base_id, workflow_id, sync_set):
        states = [
            (row["sync_jsonb"]["as_of"], row["sync_jsonb"].get("source_version") or "")
            for row in self.t["drafts"].values()
            if row["base_id"] == base_id
            and row["sync_jsonb"].get("workflow_id") == workflow_id
            and row["sync_jsonb"].get("set") == sync_set
            and row["sync_jsonb"].get("as_of")
        ]
        states.append(self.t["states"].get((base_id, workflow_id, sync_set), ("", "")))
        return min(state for state in states if state[0] == max(states)[0])

    # links that follow from data
    def replace_computed_set(self, values, links):
        self._maybe_fail("replace_computed_set")
        place = "author" if values["status"] == "waiting" else "source"
        same = ("base_id", "to_base_id", "kind", "status", place)
        for set_id, row in list(self.t["computed"].items()):
            if all(row[name] == values[name] for name in same):
                del self.t["computed"][set_id]
        set_id = str(uuid.uuid4())
        stored = {**{k: v for k, v in values.items() if k != "counts"}, "links": list(links)}
        self.t["computed"][set_id] = {
            "id": set_id,
            "counts_jsonb": copy.deepcopy(values["counts"]),
            "calculated_at": NOW,
            **stored,
        }
        return {"id": set_id, "calculated_at": NOW}

    def computed_sets(self, account_id, *, status="", lock=False):
        return [
            {
                **{k: v for k, v in row.items() if k != "links"},
                "base_name": self.t["bases"][row["base_id"]]["name"],
                "to_base_name": self.t["bases"][row["to_base_id"]]["name"],
                "workflow_name": self.t["workflows"].get(row["source"].removeprefix("workflow:")),
            }
            for row in self.t["computed"].values()
            if row["account_id"] == account_id and status in ("", row["status"])
        ]

    def computed_examples(self, set_id, limit):
        links = sorted(self.t["computed"][set_id]["links"], key=lambda link: -link[2])
        return [
            {
                "source": self._card_row(self.t["cards"][source])["title"],
                "target": self._card_row(self.t["cards"][target])["title"],
                "strength": strength,
                "cases": cases,
            }
            for source, target, strength, cases in links[:limit]
        ]

    def activate_computed_set(self, set_id):
        new = self.t["computed"][set_id]
        same = ("base_id", "to_base_id", "kind", "source")
        for old_id, row in list(self.t["computed"].items()):
            if old_id == set_id or row["status"] != "active":
                continue
            if all(row[name] == new[name] for name in same):
                del self.t["computed"][old_id]
        new["status"] = "active"

    def delete_computed_set(self, set_id):
        del self.t["computed"][set_id]

    def _computed(self, account_id):
        for row in self.t["computed"].values():
            if row["account_id"] == account_id and row["status"] == "active":
                for link in row["links"]:
                    yield row, *link

    def computed_ends(self, account_id, card_ids):
        return [
            (source, target, row["kind"])
            for row, source, target, _strength, _cases in self._computed(account_id)
            if {source, target} & set(card_ids)
        ]

    def computed_links_of(
        self, account_id, audiences, card_id, *, same_both_ways, base_ids, marked, limit
    ):
        lists: dict[tuple, list] = {}
        for row, source, target, strength, cases in self._computed(account_id):
            for near, far, direction in ((source, target, "out"), (target, source, "in")):
                card = self.published_cards(account_id, audiences, [far]).get(far)
                if near != card_id or card is None:
                    continue
                if base_ids is not None and card["base_id"] not in base_ids:
                    continue
                if not marked and is_marked(card["standard_jsonb"]):
                    continue
                direction = "" if row["kind"] in same_both_ways else direction
                lists.setdefault((row["kind"], direction, card["base_id"]), []).append(
                    {
                        "kind": row["kind"],
                        "direction": direction,
                        "card_id": far,
                        "strength": strength,
                        "cases": cases,
                        "calculated_at": row["calculated_at"],
                        "base_id": card["base_id"],
                        "base_name": card["base_name"],
                        "audience": card["audience"],
                        "revision": card["revision"],
                        "title": card["content_jsonb"]["title"],
                    }
                )
        rows = []
        for found in lists.values():
            found.sort(key=lambda link: (-link["strength"], -link["cases"], link["title"]))
            rows += [{**link, "total": len(found)} for link in found[:limit]]
        return rows

    def computed_facts(self, account_id, card_id, others, *, kind, reverse):
        facts = {}
        for row, source, target, strength, cases in self._computed(account_id):
            other = target if source == card_id else source
            if card_id not in (source, target) or other not in others:
                continue
            if (kind and row["kind"] != kind) or reverse is (source == card_id):
                continue
            facts[other] = {
                "card_id": other,
                "strength": strength,
                "cases": cases,
                "calculated_at": row["calculated_at"],
            }
        return list(facts.values())

    # journals
    def insert_publication(self, values):
        self.t["publications"].append(copy.deepcopy(dict(values)))

    def publication_of_draft(self, draft_id):
        return next(
            (
                {**row, "result_jsonb": row["result"]}
                for row in self.t["publications"]
                if row.get("draft_id") == draft_id
            ),
            None,
        )

    def record_erasure(self, account_id, base_id, actor, *, card_id=None, file_id=None):
        self.t["erasures"].append((base_id, card_id, file_id))

    def audit(self, *, account_id, command, actor, target, payload):
        self._maybe_fail("audit")
        self.t["audits"].append({"command": command, "actor": actor, **target, **payload})

    # reading and search; the real queries are tested on PostgreSQL
    def list_page(self, *, base_id, snapshot_seq, filters, sort, after, limit, offset=0):
        rows = []
        for card in self.t["cards"].values():
            if card["base_id"] != base_id or card["published_revision"] is None:
                continue
            own = [row for (owner, _n), row in self.t["revisions"].items() if owner == card["id"]]
            begun = {row["published_from"] for row in own}
            if any(
                (row["published_until"] or 0) > snapshot_seq
                for row in own
                if row["published_until"] not in begun
            ):
                continue
            for (owner, _n), row in self.t["revisions"].items():
                until = row["published_until"]
                if owner != card["id"] or row["published_from"] > snapshot_seq:
                    continue
                stored = row["standard_jsonb"]
                if filters.standard_type not in ("", stored.get("type")):
                    continue
                if filters.marked and (filters.marked == "only") != (
                    stored.get("absent") == "marked"
                ):
                    continue
                if until is None or until > snapshot_seq:
                    if filters.card_ids is not None and owner not in filters.card_ids:
                        continue
                    if filters.type_ids and row["type_id"] not in filters.type_ids:
                        continue
                    title = row["content_jsonb"]["title"].lower()
                    rows.append(
                        {
                            **copy.deepcopy(row),
                            "card_key": card["card_key"],
                            "owner_name": "",
                            "sort_key": title,
                        }
                    )
        rows.sort(key=lambda row: (row["sort_key"], row["card_id"]))
        left = [r for r in rows if after is None or (r["sort_key"], r["card_id"]) > after]
        return left[offset : offset + limit], len(rows)

    def drafted_keys(self, draft_ids, keys):
        return [
            {"draft_id": draft_id, "card_key": row["card_key"]}
            for (draft_id, _card), row in self.t["draft_cards"].items()
            if draft_id in draft_ids and row["card_key"] in keys
        ]

    def list_with_drafts(self, *, base_id, draft_ids, states, filters, sort, limit, offset=0):
        rows = []
        for draft_id in draft_ids:
            for row in self.draft_cards(draft_id):
                current = (self.t["cards"].get(row["card_id"]) or {}).get("published_revision")
                rows.append(
                    {
                        **row,
                        "revision": row["base_revision"],
                        "published_revision": current or 0,
                        "published_at": row.get("updated_at"),
                        "draft_id": draft_id,
                        "state": "changed" if current else "draft",
                    }
                )
        waiting = {row["card_id"] for row in rows}
        for card in self.t["cards"].values():
            current = card["published_revision"]
            if card["base_id"] == base_id and current and card["id"] not in waiting:
                row = {**self.revision(card["id"], current), "card_key": card["card_key"]}
                rows.append(
                    {**row, "published_revision": current, "draft_id": None, "state": "published"}
                )
        fits = [
            {**row, "owner_name": ""}
            for row in rows
            if row["state"] in states
            and (not filters.type_ids or row["type_id"] in filters.type_ids)
            and (filters.card_ids is None or row["card_id"] in filters.card_ids)
            and filters.text.lower() in row["content_jsonb"]["title"].lower()
        ]
        fits.sort(key=lambda row: (row["content_jsonb"]["title"].lower(), row["card_id"]))
        count = sum(row["draft_id"] is not None for row in fits)
        return fits[offset : offset + limit], len(fits), count

    def open_snapshot(self, **values):
        self.t["snapshots"][key := str(uuid.uuid4())] = values
        return key

    def use_snapshot(self, snapshot_id, *, minutes):
        return copy.deepcopy(self.t["snapshots"].get(snapshot_id))

    def published_cards(self, account_id, audiences, card_ids, narrow=None):
        rows = {}
        for card_id, card in self.cards_by_id(account_id, card_ids).items():
            if card["published_revision"] and card["audience"] in audiences:
                revision = self.revision(card_id, card["published_revision"])
                if narrow and narrow.card_ids is not None and card_id not in narrow.card_ids:
                    continue
                if narrow and narrow.type_ids and revision["type_id"] not in narrow.type_ids:
                    continue
                base = self.t["bases"][card["base_id"]]
                limits = {k: base[k] for k in ("passage_chars", "context_chars") if k in base}
                rows[card_id] = {**card, **revision, **limits, "owner_name": ""}
        return rows

    def forget_words(self, base_id):
        self.t["bases"][base_id]["words_forgotten"] = True

    def search_words(self, *, account_id, audiences, base_ids, words, narrow, min_share, limit):
        hits = []
        for card_id in self.published_cards(account_id, audiences, list(self.t["cards"]), narrow):
            if base_ids is not None and self.t["cards"][card_id]["base_id"] not in base_ids:
                continue
            for ordinal, passage in enumerate(self.t["passages"][card_id]):
                share = sum(w in passage["search_text"].lower() for w in words) / len(words)
                if share >= min_share:
                    hits.append(
                        {"card_id": card_id, "ordinal": ordinal, "share": share, "weight": 0}
                    )
        return sorted(hits, key=lambda hit: -hit["share"])[:limit]

    def search_vectors(self, *, account_id, audiences, base_ids, narrow, limit, **_kwargs):
        ids = [row["card_id"] for row in self.near]
        found = self.published_cards(account_id, audiences, ids, narrow)
        near = [row for row in self.near if row["card_id"] in found]
        near = [row for row in near if found[row["card_id"]]["base_id"] in base_ids]
        return [dict(row) for row in near][:limit]

    def card_vector(self, card_id):
        return [1.0] if any(row["card_id"] == card_id for row in self.near) else None

    def index_state(self, account_id, audiences, base_ids):
        return {"waiting": self.waiting, "attempts": 0}

    def is_waiting(self, account_id, audiences, base_ids):
        return bool(self.waiting)

    def record_unanswered(self, account_id, question_hash, question):
        self.t["unanswered"].append({"id": question_hash, "question": question, "times": 1})

    def queue_counts(self, account_id, actor, audiences, *, days):
        rows = self.drafts(account_id, statuses={"open", "submitted"})
        drafts = [
            row
            for row in rows
            if row["audience"] in audiences
            and (
                row["status"] == "submitted"
                or row["arrived_via"] == "workflow"
                or (row["arrived_via"] == "mcp" and row["author"] == actor)
            )
        ]
        reports = {r["card_id"] for r in self.open_reports(account_id)}
        return {
            "review": len(drafts)
            + len(reports)
            + len(self.computed_sets(account_id, status="waiting")),
            "unanswered": len(self.t["unanswered"]),
        }

    def unanswered(self, account_id, *, days, page, per_page, search, frequency):
        rows = [
            r
            for r in self.t["unanswered"]
            if search.lower() in r["question"].lower()
            and (not frequency or (frequency == "once") == (r["times"] == 1))
        ]
        return copy.deepcopy(rows[(page - 1) * per_page : page * per_page]), len(rows)

    def forget_unanswered(self, account_id, question_ids):
        before = self.t["unanswered"]
        self.t["unanswered"] = [q for q in before if q["id"] not in question_ids]
        return len(before) - len(self.t["unanswered"])

    def _counted(self, base_id, key):
        found = {}
        for row in self.published(base_id):
            names = set()
            for label in row["content_jsonb"].get(key) or ():
                parts = label.split(" / ") if key == "categories" else [label]
                names |= {" / ".join(parts[: depth + 1]) for depth in range(len(parts))}
            for name in names:
                found[name] = found.get(name, 0) + 1
        return [{"name": name, "cards": cards} for name, cards in sorted(found.items())]

    def categories(self, base_id, *, limit):
        rows = self._counted(base_id, "categories")
        return rows[:limit], len(rows)

    def tags(self, base_id, text, *, limit):
        rows = [r for r in self._counted(base_id, "tags") if text.lower() in r["name"].lower()]
        return rows[:limit], len(rows)

    def withdrawn(self, base_id):
        return [
            {**self._card_row(c), "card_key": c["card_key"]}
            for c in self.t["cards"].values()
            if c["base_id"] == base_id and c["published_revision"] is None and not c["deleted_at"]
        ]

    def insert_report(self, card_id, revision, message, reporter):
        report = {"card_id": card_id, "message": message, "reported_by": reporter}
        self.t["reports"].append({"id": str(uuid.uuid4()), **report})

    def open_reports(self, account_id):
        return copy.deepcopy(
            [r for r in self.t["reports"] if not self.t["cards"][r["card_id"]]["deleted_at"]]
        )

    def resolve_reports(self, card_id, report_ids, actor):
        before = self.t["reports"]
        self.t["reports"] = [
            r for r in before if r["card_id"] != card_id or r["id"] not in report_ids
        ]
        return len(before) - len(self.t["reports"])

    # original files; the real queries and the cleanup are tested on PostgreSQL
    def insert_file_object(self, artifact_id, account_id, base_id):
        self.t["file_objects"][artifact_id] = False

    def drop_file_object(self, artifact_id):
        self.t["file_objects"][artifact_id] = True
        return True

    def forget_file_object(self, artifact_id):
        self.t["file_objects"].pop(artifact_id, None)

    def insert_file(self, values):
        file_id = str(uuid.uuid4())
        self.t.setdefault("new_files", {})[file_id] = dict(values)
        return file_id

    def insert_file_version(self, values):
        known = [row for row in self.t["files"] if row["file_id"] == values["file_id"]]
        head = known[0] if known else self.t["new_files"][values["file_id"]]
        self.t["files"].append(
            {
                **{name: head[name] for name in ("name", "admins_only", "created_by")},
                **values,
                "added_at": NOW,
                "was_used": False,
            }
        )
        for row in self.t["files"]:
            if row["file_id"] == values["file_id"]:
                row["latest_version"] = values["version"]

    def set_file_access(self, file_id, *, admins_only):
        for row in self.t["files"]:
            if row["file_id"] == file_id:
                row["admins_only"] = admins_only

    def _versions(self, matches):
        rows = [row for row in self.t["files"] if matches(row)]
        return sorted(copy.deepcopy(rows), key=lambda row: -row["version"])

    def file_versions(self, base_id, file_ids):
        return self._versions(lambda r: r["base_id"] == base_id and r["file_id"] in file_ids)

    def file_by_name(self, base_id, name):
        rows = self._versions(lambda r: r["base_id"] == base_id and r["name"] == name)
        return rows[0] if rows else None

    def file_by_content(self, base_id, sha256):
        rows = self._versions(lambda r: r["base_id"] == base_id and r["sha256"] == sha256)
        return rows[0] if rows else None

    def files(self, base_id):
        rows = self._versions(lambda r: r["base_id"] == base_id)
        for row in rows:
            uses = [u for u in self.t["file_uses"] if u[:2] == (row["file_id"], row["version"])]
            row["use_count"] = len(uses)
            row["card_count"] = sum(
                self.t["cards"][card]["published_revision"] == holder
                for _file, _version, card, holder in uses
                if card in self.t["cards"]
            )
        return rows

    def cards_of_file(self, file_id):
        return []

    def files_of_card(self, card_id):
        mine = {use[0] for use in self.t["file_uses"] if use[2] == card_id}
        others = [use for use in self.t["file_uses"] if use[2] != card_id]
        return [
            {"file_id": f, "name": "", "other_cards": len({u[2] for u in others if u[0] == f})}
            for f in sorted(mine)
        ]

    def readable_files(self, file_ids, author):
        published = {
            use[0]
            for use in self.t["file_uses"]
            if self.t["cards"].get(use[2], {}).get("published_revision") == use[3]
        }
        drafted = {
            use[0]
            for use in self.t["file_uses"]
            if self.t["drafts"].get(use[3], {}).get("author") == author
        }
        own = {
            row["file_id"]
            for row in self.t["files"]
            if author in (row["created_by"], *row.get("sent_by", ()))
        }
        return set(file_ids) & (published | drafted | own)

    def add_sender(self, file_id, author):
        for row in self.t["files"]:
            if row["file_id"] == file_id:
                row.setdefault("sent_by", []).append(author)

    def lock_files(self, file_ids):
        pass

    def _use_files(self, card_id, holder, files):
        kept = {use for use in self.t["file_uses"] if use[2:] != (card_id, holder)}
        stored = {(row["file_id"], row["version"]) for row in self.t["files"]}
        self.t["file_uses"] = kept | {(*f, card_id, holder) for f in files if tuple(f) in stored}

    def set_draft_files(self, draft_id, card_id, files):
        self._use_files(card_id, draft_id, files)

    def set_files_of_draft(self, draft_id, files):
        for card_id, named in files.items():
            self._use_files(card_id, draft_id, named)

    def set_revision_files(self, files):
        for card_id, revision, named in files:
            self._use_files(card_id, revision, named)

    def move_sources(self, moved):
        for card_id, revision, sources in moved:
            self.t["revisions"][card_id, revision]["content_jsonb"]["sources"] = list(sources)

    def cards_from_files(self, card_ids):
        return {
            card
            for _file, _version, card, holder in self.t["file_uses"]
            if card in card_ids
            and (
                holder in self.t["drafts"]
                or holder == self.t["cards"].get(card, {}).get("published_revision")
            )
        }

    def delete_file(self, file_id):
        for row in self.t["files"]:
            if row["file_id"] == file_id:
                self.t["file_objects"][row["artifact_id"]] = True
        self.t["files"] = [row for row in self.t["files"] if row["file_id"] != file_id]
        self.t["file_uses"] = {use for use in self.t["file_uses"] if use[0] != file_id}

    def insert_file_link(self, token_hash, file_id, version, minutes):
        self.t.setdefault("file_links", {})[token_hash] = (file_id, version)

    def drop_file_links(self, base_id):
        of_base = {row["file_id"] for row in self.t["files"] if row["base_id"] == base_id}
        links = self.t.get("file_links", {})
        self.t["file_links"] = {key: at for key, at in links.items() if at[0] not in of_base}

    def use_file_link(self, token_hash):
        named = self.t.get("file_links", {}).pop(token_hash, None)
        rows = self._versions(lambda r: (r["file_id"], r["version"]) == named)
        return rows[0] if rows else None

    # passages
    def replace_passages(self, *, base_id, language, cards):
        for card_id, revision, passages in cards:
            self.t["passages"][card_id] = [dict(p, revision=revision) for p in passages]

    def delete_passages(self, card_ids):
        for card_id in card_ids:
            self.t["passages"].pop(card_id, None)

    # files of prepared cards
    def batch(self, draft_id):
        return copy.deepcopy(self.t["batches"].get(draft_id))

    def put_batch(self, draft_id, values):
        self.t["batches"][draft_id] = {
            **{name: values[name] for name in ("last_line", "unchanged", "exported_on")},
            **{f"{name}_jsonb": copy.deepcopy(values[name]) for name in _BATCH_LISTS},
        }

    def delete_batch(self, draft_id):
        self.t["batches"].pop(draft_id, None)

    def key_values(self, base_id, type_id, keys):
        return [
            {
                "card_id": row["card_id"],
                "card_key": row["card_key"],
                "fields_jsonb": {key: row["fields_jsonb"].get(key) for key in keys},
            }
            for row in self.published(base_id)
            if row["type_id"] == type_id
        ]

    def insert_upload_link(self, token_hash, values, minutes):
        self.t["upload_links"][token_hash] = copy.deepcopy(dict(values))

    def use_upload_link(self, token_hash):
        link = self.t["upload_links"].pop(token_hash, None)
        return link and {
            "base_id": link["base_id"],
            "purpose": link["purpose"],
            "caller_jsonb": link["caller"],
            "options_jsonb": link["options"],
        }

    # website keys
    def insert_site(self, account_id, service_account_key, base_ids, *, internal=False):
        site_id = str(uuid.uuid4())
        self.t["sites"][site_id] = {
            "id": site_id,
            "account_id": account_id,
            "key": service_account_key,
            "base_ids": sorted(base_ids),
            "internal": internal,
            "requests": 0,
            "questions": 0,
        }
        return site_id

    def sites(self, account_id):
        return [
            {
                "id": site["id"],
                "name": site["key"],
                "internal": site["internal"],
                "bases": [self.t["bases"][base_id] for base_id in site["base_ids"]],
                "active": True,
                "created_at": NOW,
                "last_used_at": None,
            }
            for site in self.t["sites"].values()
            if site["account_id"] == account_id
        ]

    def delete_site(self, account_id, site_id):
        return self.t["sites"].pop(site_id, None) is not None

    def count_site_request(self, account_id, service_account_key):
        for site in self.t["sites"].values():
            if (site["account_id"], site["key"]) == (account_id, service_account_key):
                site["requests"] += 1
                return {**site, "seconds_left": 30}
        return None

    def count_site_question(self, site_id):
        self.t["sites"][site_id]["questions"] += 1
        return self.t["sites"][site_id]["questions"]


class World:
    """One account with people of every role; ``session`` rolls back like a database."""

    def __init__(self) -> None:
        self.storage = MemoryStorage()

    @contextmanager
    def session(self):
        before = copy.deepcopy(self.storage.t)
        try:
            yield self.storage
        except BaseException:
            self.storage.t = before
            raise

    def text_everywhere(self) -> str:
        """Everything stored, to look for content that should be gone."""
        return repr(self.storage.t)
