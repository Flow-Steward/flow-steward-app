"""Create a base, change its settings, and open one for any other command."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from core.application.auth.principal import is_token_scoped_principal
from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    READ_PERMISSION,
    Action,
    AllowedScope,
    Audience,
    BaseAccess,
    authorize,
    holds,
    opens_to_more,
    owner_can_read,
    readable_audiences,
    require_browser,
    require_permission,
)
from core.application.knowledge_base.indexing import reindex_base
from core.application.knowledge_base.models import (
    DEFAULT_CONTEXT_CHARS,
    DEFAULT_PASSAGE_CHARS,
    BaseKind,
    BaseSpec,
    BelongsTo,
    FieldError,
    is_uuid,
    parse_base,
    validation_failed,
)
from core.application.knowledge_base.run_access import RunScope
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceNotFoundError, ServiceValidationError
from core.application.management.scope import ScopeContext


def actor_of(scope: ScopeContext) -> tuple[str, str]:
    """Who acts, for journals: a person, a person's token, or a workflow."""
    if isinstance(scope, RunScope):
        return "workflow", str(scope.actor_id)
    kind = "token" if is_token_scoped_principal(scope) else "human"
    return kind, str(scope.actor_id or "").strip() or "unknown"


def is_manager(scope: ScopeContext) -> bool:
    """An administrator: sees every draft and every archived base."""
    return holds(scope, MANAGE_PERMISSION)


def base_access(row: Row) -> BaseAccess:
    return BaseAccess(
        base_id=str(row["id"]),
        account_id=str(row["account_id"]),
        audience=Audience(row["audience"]),
        archived=row["status"] == "archived",
        read_only=bool(row["read_only"]),
        workflow_read=bool(row["workflow_read"]),
        workflow_update=bool(row["workflow_update"]),
        workflow_only=bool(row["workflow_only"]),
        owner_user_id=row.get("owner_user_id"),
    )


def open_base(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base_id: str,
    action: Action,
    *,
    lock: bool = False,
) -> tuple[Row, AllowedScope]:
    """The stored base, after checking that the caller may do ``action`` on it."""
    require_permission(scope, READ_PERMISSION)
    row = storage.base(str(scope.account_id), base_id, lock=lock) if is_uuid(base_id) else None
    allowed = authorize(scope, base_access(row) if row else None, action)
    assert row is not None  # authorize refuses a missing base
    return row, allowed


def base_view(row: Row, scope: ScopeContext) -> dict[str, Any]:
    """A base as its reader sees it; settings only for whoever may change them."""
    view = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "language": row["language"],
        "audience": row["audience"],
        "status": row["status"],
        "origin": row["origin"],
        "read_only": row["read_only"],
        # The extension a publisher's base came with; empty for a base of the company.
        "publisher": row["package_publisher"],
        "extension_id": row["package_extension_id"],
        "extension_version": row["package_version"],
        # What its template offered for a start, beside the categories its cards use.
        "starting_categories": list(row["starting_categories"] or ()),
        "workflow_read": row["workflow_read"],
        "workflow_update": row["workflow_update"],
        # Its cards come from another system, and people change them there.
        "workflow_only": row["workflow_only"],
        # When a workflow last compared it with its source or saved into it.
        "filled_at": row["filled_at"],
        "owner_name": row["owner_name"],
        "kind": row["kind"],
        "belongs_to": row["belongs_to"],
        # Empty for a base of the whole company, and once the place was deleted.
        "place_id": row["place_id"],
        "place_name": row["place_name"] or "",
        "card_count": int(row["card_count"]),
        "updated_at": row["updated_at"],
        # The published card of the system a base describes. Others name the system by its key.
        "system_card": row["system_card"],
    }
    if is_manager(scope):
        view["passage_chars"] = row.get("passage_chars", DEFAULT_PASSAGE_CHARS)
        view["context_chars"] = row.get("context_chars", DEFAULT_CONTEXT_CHARS)
        view["owner_user_id"] = row["owner_user_id"]
        view["warnings"] = base_warnings(row)
    return view


def base_warnings(row: Row) -> list[str]:
    warnings = []
    if row["belongs_to"] != BelongsTo.COMPANY and not row["place_id"]:
        warnings.append("place_missing")
    if row.get("owner_user_id") and not owner_can_read(
        str(row.get("owner_role") or ""), Audience(row["audience"])
    ):
        warnings.append("owner_cannot_read")
    return warnings


def list_bases(
    session: StorageSession,
    scope: ScopeContext,
    *,
    archived: bool = False,
    project_id: str | None = None,
) -> list[dict[str, Any]]:
    """The bases open to the caller. A closed one is absent, not named. With a project,
    only those that concern it: of the company, of its workspace and its own."""
    require_permission(scope, READ_PERMISSION)
    with session() as storage:
        rows = storage.bases(
            str(scope.account_id),
            readable_audiences(scope),
            archived=archived and is_manager(scope),
        )
        if project_id:
            rows = bases_of_project(storage, scope, rows, project_id)
    return [base_view(row, scope) for row in rows]


def bases_of_project(
    storage: KnowledgeStorage, scope: ScopeContext, rows: Sequence[Row], project_id: str
) -> list[Row]:
    """Those of ``rows`` that concern the project: of the company, of its workspace and its
    own. A project that does not exist is refused."""
    project = _known_place(storage, scope, BelongsTo.PROJECT, project_id)
    places = {BelongsTo.WORKSPACE: project["workspace_id"], BelongsTo.PROJECT: project_id}
    return [
        row
        for row in rows
        if row["belongs_to"] == BelongsTo.COMPANY
        or (row["place_id"] and row["place_id"] == places[BelongsTo(row["belongs_to"])])
    ]


def different_places(
    storage: KnowledgeStorage, scope: ScopeContext, rows: Sequence[Row]
) -> list[dict[str, str]]:
    """The workspaces and projects of ``rows`` when no single project has them all, such as
    the shops of two clients; else nothing. What belongs to the company fits every project."""
    kept = {
        (BelongsTo(row["belongs_to"]), row["place_id"]): row["place_name"]
        for row in rows
        if row["belongs_to"] != BelongsTo.COMPANY and row["place_id"]
    }
    if len(kept) < 2:
        return []
    projects = {place_id for kind, place_id in kept if kind == BelongsTo.PROJECT}
    workspaces = {place_id for kind, place_id in kept if kind == BelongsTo.WORKSPACE}
    known = storage.places(str(scope.account_id))[BelongsTo.PROJECT.value]
    workspaces |= {place["workspace_id"] for place in known if place["id"] in projects}
    if len(projects) < 2 and len(workspaces) < 2:
        return []
    return [
        {"belongs_to": kind.value, "id": place_id, "name": name}
        for (kind, place_id), name in kept.items()
    ]


def get_base(session: StorageSession, scope: ScopeContext, base_id: str) -> dict[str, Any]:
    action = Action.MANAGE if is_manager(scope) else Action.READ
    with session() as storage:
        row, _allowed = open_base(storage, scope, base_id, action)
    return base_view(row, scope)


def _known_place(
    storage: KnowledgeStorage, scope: ScopeContext, belongs_to: BelongsTo, place_id: str
) -> Row:
    places = storage.places(str(scope.account_id))[belongs_to.value]
    found = next((place for place in places if place["id"] == place_id), None)
    if found is None:
        raise validation_failed(
            [FieldError(f"{belongs_to}_id", "not_found", f"There is no such {belongs_to}")],
            code="knowledge_base_invalid",
        )
    return found


def list_places(session: StorageSession, scope: ScopeContext) -> dict[str, list[Row]]:
    """The workspaces and projects a base can belong to."""
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        return storage.places(str(scope.account_id))


def list_people(session: StorageSession, scope: ScopeContext) -> list[dict[str, Any]]:
    """Who can be named as an owner."""
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        people = storage.account_users(str(scope.account_id))
    return [
        {
            "id": person["id"],
            "name": person["name"],
            "username": person["username"],
            "role": person["owner_role"],
        }
        for person in people
    ]


def require_person(storage: KnowledgeStorage, scope: ScopeContext, user_id: str) -> None:
    if user_id not in {person["id"] for person in storage.account_users(str(scope.account_id))}:
        message = "The owner is not a user of this account"
        raise ServiceValidationError(
            message, payload={"error": message, "code": "knowledge_owner_unknown"}
        )


def _stored_place(spec: BaseSpec) -> dict[str, Any]:
    return {
        "passage_chars": spec.passage_chars,
        "context_chars": spec.context_chars,
        "kind": spec.kind.value,
        "belongs_to": spec.belongs_to.value,
        "workspace_id": spec.place_id if spec.belongs_to is BelongsTo.WORKSPACE else None,
        "project_id": spec.place_id if spec.belongs_to is BelongsTo.PROJECT else None,
    }


def create_base(
    session: StorageSession, scope: ScopeContext, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """An empty base of the company. ``template`` names a structure of an extension, whose
    types and categories the base gets as its own."""
    # Reading a structure needs the kinds of links, which are opened through this module.
    from core.application.knowledge_base.package_templates import chosen_template

    require_permission(scope, MANAGE_PERMISSION)
    spec = parse_base(raw)
    actor = actor_of(scope)
    with session() as storage:
        template = chosen_template(storage, scope, raw.get("template"))
        owner = spec.owner_user_id
        if owner is None:
            owner = storage.user_id(actor[1])
        else:
            require_person(storage, scope, owner)
        if spec.place_id:
            _known_place(storage, scope, spec.belongs_to, spec.place_id)
        base_id = storage.insert_base(
            {
                "account_id": str(scope.account_id),
                "name": spec.name,
                "description": spec.description,
                "language": spec.language,
                "audience": spec.audience.value,
                "owner_user_id": owner,
                **_stored_place(spec),
                "starting_categories": template.categories if template else (),
                "created_by": actor[1],
            }
        )
        for card_type in template.types if template else ():
            storage.insert_type(
                base_id,
                {
                    "id": str(uuid.uuid4()),
                    "name": card_type.name,
                    "definition": card_type.definition(),
                    "actor": actor[1],
                },
            )
        storage.audit(
            account_id=str(scope.account_id),
            command="base.create",
            actor=actor,
            target={"base_id": base_id},
            payload={"audience": spec.audience.value},
        )
        row = storage.base(str(scope.account_id), base_id)
    if row is None:
        raise ServiceNotFoundError("Knowledge base not found")
    return base_view(row, scope)


def _keep_published_description(row: Row, current: BaseSpec, spec: BaseSpec) -> None:
    """The publisher says what its base is; the account decides who uses it, and where."""
    if not row["read_only"]:
        return
    errors = [
        FieldError(name, "read_only", "This comes with the extension")
        for name in ("name", "description", "language", "kind")
        if getattr(spec, name) != getattr(current, name)
    ]
    if errors:
        raise validation_failed(errors, code="knowledge_base_invalid")


def update_base(
    session: StorageSession, scope: ScopeContext, base_id: str, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """Change settings. A narrower audience takes effect on the next read of anything."""
    actor = actor_of(scope)
    with session() as storage:
        row, _allowed = open_base(storage, scope, base_id, Action.MANAGE, lock=True)
        current = BaseSpec(
            row["name"],
            row["description"],
            row["language"],
            Audience(row["audience"]),
            row["owner_user_id"],
            BaseKind(row["kind"]),
            BelongsTo(row["belongs_to"]),
            row["place_id"],
            row.get("passage_chars", DEFAULT_PASSAGE_CHARS),
            row.get("context_chars", DEFAULT_CONTEXT_CHARS),
        )
        spec = parse_base(raw, current=current)
        _keep_published_description(row, current, spec)
        if opens_to_more(current.audience, spec.audience):
            # Everything in the base opens with it, so a person who sees what decides.
            require_browser(scope, "knowledge_audience_browser_only")
        if spec.owner_user_id and spec.owner_user_id != current.owner_user_id:
            require_person(storage, scope, spec.owner_user_id)
        if spec.place_id and spec.place_id != current.place_id:
            _known_place(storage, scope, spec.belongs_to, spec.place_id)
        storage.update_base(
            base_id,
            {
                "name": spec.name,
                "description": spec.description,
                "language": spec.language,
                "audience": spec.audience.value,
                "owner_user_id": spec.owner_user_id,
                **_stored_place(spec),
                "updated_by": actor[1],
            },
        )
        if spec.audience != current.audience:
            # Links to its files given out before do not know who holds them.
            storage.drop_file_links(base_id)
        if spec.language != current.language or spec.passage_chars != current.passage_chars:
            # Word forms are stored in the language they were read in.
            reindex_base(storage, base_id, spec.language, passage_chars=spec.passage_chars)
        storage.audit(
            account_id=str(scope.account_id),
            command="base.update",
            actor=actor,
            target={"base_id": base_id},
            payload={
                "audience": spec.audience.value,
                "previous_audience": current.audience.value,
                "passage_chars": spec.passage_chars,
                "context_chars": spec.context_chars,
            },
        )
        updated = storage.base(str(scope.account_id), base_id)
    assert updated is not None
    return base_view(updated, scope)


def transfer_cards(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    from_user_id: str | None,
    to_user_id: str,
) -> int:
    """Give every card one person looks after to another person."""
    with session() as storage:
        open_base(storage, scope, base_id, Action.MANAGE, lock=True)
        require_person(storage, scope, to_user_id)
        moved = storage.transfer_cards(base_id, from_user_id, to_user_id)
        storage.audit(
            account_id=str(scope.account_id),
            command="base.transfer_cards",
            actor=actor_of(scope),
            target={"base_id": base_id},
            payload={"from": from_user_id, "to": to_user_id, "cards": moved},
        )
    return moved


__all__ = [
    "actor_of",
    "base_access",
    "base_view",
    "base_warnings",
    "bases_of_project",
    "create_base",
    "different_places",
    "get_base",
    "is_manager",
    "list_bases",
    "list_people",
    "list_places",
    "open_base",
    "require_person",
    "transfer_cards",
    "update_base",
]
