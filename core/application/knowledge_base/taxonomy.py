"""Category trees shared by the types an administrator selects, in the base that keeps the tree
and in others, and one flat tag list per base."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from copy import deepcopy
from typing import Any, Never

from core.application.knowledge_base.access import (
    Action,
    Audience,
    authorize,
    readable_audiences,
)
from core.application.knowledge_base.bases import actor_of, base_access, open_base
from core.application.knowledge_base.labels import (
    LIMIT,
    SEPARATOR,
    covers,
    initial,
    renamed,
    whole_base,
)
from core.application.knowledge_base.models import (
    MAX_LABEL,
    FieldError,
    conflict,
    is_uuid,
    validation_failed,
)
from core.application.knowledge_base.publication import rename_labels
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.scope import ScopeContext


def _invalid(message: str) -> Never:
    raise validation_failed(
        [FieldError("taxonomy", "invalid", message)], code="knowledge_taxonomy_invalid"
    )


def _name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name or len(name) > MAX_LABEL or "\x00" in name:
        _invalid(f"Use a name of 1 to {MAX_LABEL} characters")
    return name


def _group(data: dict[str, Any], group_id: str) -> dict[str, Any]:
    for group in data["groups"]:
        if group["id"] == group_id:
            return group
    _invalid("Choose a taxonomy")


def _set_scope(group: dict[str, Any], type_ids: Sequence[str], *, all_types: bool = False) -> None:
    """An empty list still means every card of the base. The flag is kept only where types of
    other bases are named beside them."""
    group["type_ids"] = list(dict.fromkeys(type_ids))
    group.pop("all_bases", None)
    group.pop("all_types", None)
    if all_types and type_ids:
        group["all_types"] = True


def _settings(
    data: dict[str, Any],
    group_id: str,
    name: str,
    type_ids: list[str],
    *,
    all_types: bool,
    all_bases: bool,
) -> None:
    if any(g["id"] != group_id and g["name"].casefold() == name.casefold() for g in data["groups"]):
        _invalid("A taxonomy with this name already exists")
    if group_id:
        group = _group(data, group_id)
    else:
        if len(data["groups"]) >= 100:
            _invalid("At most 100 taxonomies per base")
        group = {"id": str(uuid.uuid4()), "terms": []}
        data["groups"].append(group)
    group["name"] = name
    _set_scope(group, type_ids, all_types=all_types)
    if all_bases:
        group["all_bases"] = True


def _types(storage: KnowledgeStorage, scope: ScopeContext) -> tuple[dict[str, str], set[str]]:
    """The base of every type of the account, and the types the caller can see."""
    account_id, everyone = str(scope.account_id), [audience.value for audience in Audience]
    homes = {
        str(row["id"]): str(row["base_id"])
        for row in storage.readable_types(account_id, everyone, None)
    }
    rows = storage.readable_types(account_id, readable_audiences(scope), None)
    return homes, {str(row["id"]) for row in rows}


def _chosen_types(
    before: Sequence[str], wanted: Sequence[str], homes: Mapping[str, str], visible: set[str]
) -> list[str]:
    """What the caller chose, with the types that the caller cannot see and so cannot have
    taken out. A type deleted together with its base is forgotten."""
    if set(wanted) - visible:
        _invalid("Choose types of your knowledge bases")
    return [*(i for i in before if i in homes and i not in visible), *wanted]


def _users_of(storage: KnowledgeStorage, scope: ScopeContext, base_id: str, group: Row) -> set[str]:
    """The other bases whose cards may be filed under the taxonomy."""
    if group.get("all_bases"):
        everyone = [audience.value for audience in Audience]
        rows = storage.bases(str(scope.account_id), everyone, archived=False)
        found = {str(row["id"]) for row in rows if not row["read_only"]}
    else:
        homes, _visible = _types(storage, scope)
        found = {homes[type_id] for type_id in group["type_ids"] if type_id in homes}
    return found - {base_id}


def _filed_here(base: Row, home_id: str, group: Row, term: str) -> Any:
    """Whether a card of a type is under this very taxonomy: another one that the type also
    uses may have a category of the same name."""
    own = base.get("taxonomy_jsonb") or {}
    home = str(base["id"]) == home_id
    others = [(item, False) for item in base.get("shared_groups") or ()]
    if own.get("categories_managed"):
        others += [(item, True) for item in own["groups"]]
    others = [
        (item, is_own)
        for item, is_own in others
        if term in item["terms"]
        and (str(base["id"]) if is_own else item["base_id"], item["id"]) != (home_id, group["id"])
    ]

    def filed(type_id: str | None) -> bool:
        key = str(type_id or "")
        return (home or covers(group, key, home=False)) and not any(
            covers(item, key, home=is_own) for item, is_own in others
        )

    return filed


def _term(data: dict[str, Any], group_id: str, old: str, name: str, tree: bool) -> str:
    terms = _group(data, group_id)["terms"] if tree else data["tags"]
    if tree:
        name = SEPARATOR.join(_name(part) for part in name.split("/"))
    if tree and SEPARATOR in name and name.rsplit(SEPARATOR, 1)[0] not in terms:
        _invalid("Choose a parent in this taxonomy")
    if old:
        if tree and name.startswith(old + SEPARATOR):
            _invalid("A category cannot be its own parent")
        if old not in terms:
            _invalid("This term is no longer available")
        terms[:] = [renamed(value, old, name, tree) for value in terms]
    else:
        terms.append(name)
    all_terms = [term for g in data["groups"] for term in g["terms"]] if tree else terms
    if len(all_terms) > LIMIT or any(len(term) > MAX_LABEL for term in all_terms):
        _invalid(f"Use at most {LIMIT} terms of at most {MAX_LABEL} characters")
    if len({s.casefold() for s in all_terms}) != len(all_terms):
        _invalid("This name already exists")
    return name


def _branch(terms: list[str], name: str) -> set[str]:
    if name not in terms:
        _invalid("This category is no longer available")
    return {term for term in terms if term == name or term.startswith(name + SEPARATOR)}


def _move(data: Row, source: str, target: str, old: str) -> None:
    origin = _group(data, source)["terms"]
    destination = _group(data, target)["terms"]
    branch = _branch(origin, old)
    destination.extend(term for term in origin if term in branch)
    origin[:] = [term for term in origin if term not in branch]


def _remove(data: Row, kind: str, group_id: str, name: str) -> set[str]:
    if kind == "tag":
        if name not in data["tags"]:
            _invalid("This tag is no longer available")
        data["tags"].remove(name)
        return {name}
    group = _group(data, group_id)
    if kind == "category":
        removed = _branch(group["terms"], name)
        group["terms"] = [term for term in group["terms"] if term not in removed]
        return removed
    if kind != "group":
        _invalid("Choose a taxonomy, category or tag")
    data["groups"].remove(group)
    if not data["groups"]:
        data["groups"].append({"id": "default", "name": "", "type_ids": [], "terms": []})
    return set(group["terms"])


def _editable_taxonomy(
    storage: KnowledgeStorage, base: Row, revision: int, kind: str
) -> dict[str, Any]:
    data = base.get("taxonomy_jsonb") or {}
    if revision != data.get("revision", 0):
        raise conflict("Reload the taxonomy before saving", "knowledge_taxonomy_changed")
    if not data.get("tags_managed") or not data.get("categories_managed"):
        categories, total = storage.categories(str(base["id"]), limit=LIMIT)
        tags, tag_count = storage.tags(str(base["id"]), "", limit=LIMIT)
        if (tag_count if kind == "tag" else total) > LIMIT:
            _invalid("The existing list exceeds the taxonomy limit")
        data = initial(base, categories, tags)
    return deepcopy(data)


def _selections(base_id: str, raw: Any) -> list[dict[str, Any]]:
    """One selection per base that keeps the taxonomies; without a base, those of the type's."""
    items = raw if isinstance(raw, list) else [raw]
    keys = {"base_id", "revision", "ids", "restrict_ids"}
    if not all(isinstance(item, dict) and not set(item) - keys for item in items):
        _invalid("Provide the taxonomy revision and selected IDs")
    items = [{**item, "base_id": item.get("base_id", base_id)} for item in items]
    homes = [item["base_id"] for item in items]
    if not all(isinstance(home, str) and is_uuid(home) for home in homes) or len(set(homes)) != len(
        homes
    ):
        _invalid("Name each knowledge base once")
    return items


def lock_taxonomies(storage: KnowledgeStorage, scope: ScopeContext, base_id: str, raw: Any) -> None:
    """Before a type is saved with taxonomies of several bases."""
    if raw is not None and is_uuid(base_id):
        homes = {item["base_id"] for item in _selections(base_id, raw)}
        storage.lock_bases(str(scope.account_id), {base_id, *homes})


def assign_type_taxonomies(
    storage: KnowledgeStorage, scope: ScopeContext, base: Row, type_id: str, raw: Any
) -> None:
    """Edit only this type's membership, under the same base locks as the type write."""
    authorize(scope, base_access(base), Action.READ)
    for selection in _selections(str(base["id"]), raw):
        home = selection["base_id"] == str(base["id"])
        keeper = base
        if not home:
            keeper, _ = open_base(storage, scope, selection["base_id"], Action.CHANGE_CONTENT)
            authorize(scope, base_access(keeper), Action.READ)
        _assign(storage, scope, keeper, type_id, selection, home=home)


def _assign(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base: Row,
    type_id: str,
    selection: Mapping[str, Any],
    *,
    home: bool,
) -> None:
    revision, ids = selection.get("revision"), selection.get("ids")
    restrict = selection.get("restrict_ids", [])
    if (
        type(revision) is not int
        or not isinstance(ids, list)
        or not isinstance(restrict, list)
        or not all(isinstance(i, str) for i in (*ids, *restrict))
    ):
        _invalid("Provide a revision number and a list of taxonomy IDs")
    data = _editable_taxonomy(storage, base, revision, "group")
    groups = {g["id"]: g for g in data["groups"] if g["name"] or g["terms"] or g["type_ids"]}
    wanted = set(ids)
    if wanted - groups.keys():
        _invalid("Choose taxonomies of this knowledge base")
    # Shared trees already apply implicitly. Narrow them only when the caller
    # explicitly confirms the exact list that will stop applying to other types.
    if {key for key in wanted if covers(groups[key], "", home=home)} != set(restrict):
        _invalid("Confirm which shared taxonomies to limit to this type")
    current = {key for key, group in groups.items() if type_id in group["type_ids"]}
    if wanted == current:
        return
    for key in current - wanted:
        group = groups[key]
        rest = [i for i in group["type_ids"] if i != type_id]
        if not rest and not whole_base(group):
            _invalid("Assign another type or change the scope in Taxonomies first")
        _set_scope(group, rest, all_types=whole_base(group))
    for key in wanted - current:
        group = groups[key]
        whole = whole_base(group) and key not in restrict
        _set_scope(group, [*group["type_ids"], type_id], all_types=whole)
    data["categories_managed"] = True
    data["revision"] = revision + 1
    actor = actor_of(scope)
    storage.update_base(str(base["id"]), {"taxonomy_jsonb": data, "updated_by": actor[1]})
    storage.audit(
        account_id=str(scope.account_id),
        command="taxonomy.update",
        actor=actor,
        target={"base_id": str(base["id"]), "type_id": type_id},
        payload={
            "kind": "group",
            "revision": revision + 1,
            "added": sorted(wanted - current),
            "restricted": sorted(set(restrict)),
            "removed": sorted(current - wanted),
        },
    )


def _other_users(
    storage: KnowledgeStorage, scope: ScopeContext, base_id: str, group_id: str
) -> list[Row]:
    """Lock this base and the others that file cards under the taxonomy, and read those."""
    base, _ = open_base(storage, scope, base_id, Action.CHANGE_CONTENT)
    groups = (base.get("taxonomy_jsonb") or {}).get("groups", ())
    group = next((item for item in groups if item["id"] == group_id), None)
    users = _users_of(storage, scope, base_id, group) if group else set()
    if not users:
        return []
    storage.lock_bases(str(scope.account_id), {base_id, *users})
    rows = (storage.base(str(scope.account_id), user) for user in sorted(users))
    return [row for row in rows if row is not None]


def _used(
    storage: KnowledgeStorage, user: Row, base_id: str, group: Row, terms: Collection[str]
) -> bool:
    """Whether cards of another base are filed under these categories of the taxonomy."""
    user_id = str(user["id"])
    types = ["", *(str(row["id"]) for row in storage.types(user_id))]
    covered = [key for key in types if covers(group, key, home=False)]
    # Usually no card has any of them, and one question settles it.
    if not storage.uses_labels(user_id, "categories", terms, type_ids=covered):
        return False
    for term in terms:
        filed = _filed_here(user, base_id, group, term)
        here = [key for key in covered if filed(key)]
        if storage.uses_labels(user_id, "categories", {term}, type_ids=here):
            return True
    return False


def _save_group(
    storage: KnowledgeStorage,
    scope: ScopeContext,
    base_id: str,
    data: dict[str, Any],
    group_id: str,
    name: str,
    type_ids: Sequence[str],
    all_types: bool,
    all_bases: bool,
) -> None:
    homes, visible = _types(storage, scope)
    own = any(homes.get(type_id) == base_id for type_id in type_ids)
    if not (all_types or all_bases or type_ids) or (all_types and own):
        _invalid("Select all types or at least one specific type")
    if all_bases and (all_types or type_ids):
        _invalid("Select all types or at least one specific type")
    before = _group(data, group_id)["type_ids"] if group_id else []
    chosen = [] if all_bases else _chosen_types(before, type_ids, homes, visible)
    _settings(data, group_id, name, chosen, all_types=all_types, all_bases=all_bases)


def change_taxonomy(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    revision: int,
    kind: str,
    name: str,
    group_id: str = "",
    old: str = "",
    type_ids: Sequence[str] = (),
    all_types: bool = False,
    all_bases: bool = False,
    operation: str = "save",
    target_group_id: str = "",
) -> dict[str, Any]:
    """Merge a single edit under the same lock as publication and type changes."""
    with session() as storage:
        touches_cards = kind != "tag" and (operation == "delete" or bool(old))
        users = _other_users(storage, scope, base_id, group_id) if touches_cards else []
        base, _ = open_base(storage, scope, base_id, Action.CHANGE_CONTENT, lock=True)
        authorize(scope, base_access(base), Action.READ)
        data = _editable_taxonomy(storage, base, revision, kind)
        name = _name(name)
        removed: set[str] = set()
        if target_group_id and (kind != "category" or not old or operation != "save"):
            _invalid("Only existing categories can be moved")
        if operation == "delete":
            shared = deepcopy(_group(data, group_id)) if users else {}
            removed = _remove(data, kind, group_id, name)
            key = "tags" if kind == "tag" else "categories"
            if removed and (
                storage.uses_labels(base_id, key, removed)
                or any(_used(storage, user, base_id, shared, removed) for user in users)
            ):
                raise conflict(
                    "Remove these labels from cards and drafts first", "knowledge_taxonomy_in_use"
                )
        elif operation != "save":
            _invalid("Choose save or delete")
        elif kind == "group":
            _save_group(
                storage, scope, base_id, data, group_id, name, type_ids, all_types, all_bases
            )
        elif kind in ("category", "tag"):
            filed = _group(data, group_id) if kind == "category" else {}
            filed = deepcopy(filed)
            if target_group_id and target_group_id != group_id:
                _move(data, group_id, target_group_id, old)
            name = _term(data, target_group_id or group_id, old, name, kind == "category")
            if old and old != name:
                for user in (base, *users):
                    authorize(scope, base_access(user), Action.PUBLISH)
                    concerns = _filed_here(user, base_id, filed, old) if filed else None
                    rename_labels(storage, scope, user, kind, old, name, concerns)
        else:
            _invalid("Choose a taxonomy, category or tag")
        data["tags_managed" if kind == "tag" else "categories_managed"] = True
        data["revision"] = revision + 1
        actor = actor_of(scope)
        values = {"taxonomy_jsonb": data, "updated_by": actor[1]}
        if kind != "tag" and removed and base.get("starting_categories"):
            values["starting_categories"] = [
                term for term in base["starting_categories"] if term not in removed
            ]
        elif operation == "save" and kind == "category" and old and base.get("starting_categories"):
            values["starting_categories"] = [
                renamed(term, old, name, True) for term in base["starting_categories"]
            ]
        storage.update_base(base_id, values)
        storage.audit(
            account_id=str(scope.account_id),
            command="taxonomy.update",
            actor=actor,
            target={"base_id": base_id},
            payload={
                "kind": kind,
                "revision": revision + 1,
                "group_id": group_id,
                "operation": operation,
                "target_group_id": target_group_id,
            },
        )
        return data
