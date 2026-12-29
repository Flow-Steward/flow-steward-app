"""Knowledge for the company's own website, app or system (ADR 0086 §2).

An administrator creates a key and names the bases it opens. It is a service account of its
own, so it is stored, used and switched off like every other one. It reads published cards
and nothing else: for it no other base exists, and an answer has no authors, sources, notes
or links into bases that were not named. What is asked with it is not stored.

A key is for a website, whose visitors see what it reads, or for an internal system such as a
CRM. Only the second may open a base that not all employees can read, and its reads of such a
base are written down.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from core.application.auth.principal import is_token_scoped_principal
from core.application.knowledge_base.access import (
    MANAGE_PERMISSION,
    READ_PERMISSION,
    Action,
    AllowedScope,
    Audience,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import actor_of, open_base
from core.application.knowledge_base.computed_relations import computed_links
from core.application.knowledge_base.models import (
    FieldError,
    card_notices,
    is_uuid,
    validation_failed,
)
from core.application.knowledge_base.queries import (
    MAX_CATEGORIES,
    MAX_TAGS,
    card_not_found,
    today,
)
from core.application.knowledge_base.read_log import record_read, record_reads
from core.application.knowledge_base.relation_kinds import KindSet, RelationKind
from core.application.knowledge_base.relations import LINKS_SHOWN, linked_cards
from core.application.knowledge_base.run_access import SiteScope
from core.application.knowledge_base.schema import CardType, TypeField, TypeSet
from core.application.knowledge_base.search import DEFAULT_RESULTS, MAX_RESULTS, search
from core.application.knowledge_base.semantic import QueryVector
from core.application.knowledge_base.similar import similar_cards
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import (
    ServiceError,
    ServiceForbiddenError,
    ServiceNotFoundError,
)
from core.application.management.scope import ScopeContext

MAX_NAME = 100
MAX_BASES = 20
#: A program takes more than an assistant reads: it leaves out what is sold out and shows pages.
MAX_SITE_RESULTS = 100
#: What one key may ask in a minute, and how many of its questions go to the embedding
#: provider. Beyond the second limit the search goes on by words.
REQUESTS_PER_MINUTE = 600
QUESTIONS_PER_MINUTE = 60
#: A card that is not valid today is not for visitors, who would not see the warning.
_NOT_VALID = frozenset({"not_yet_valid", "no_longer_valid"})
#: Two cards that disagree are for the company to settle.
_NOT_SHOWN = frozenset({"contradicts"})

#: ``(account ID, question, whether the provider may be asked)`` -> the question's vector.
SiteEmbedder = Callable[[str, str, Callable[[], bool]], QueryVector]


class ServiceAccounts(Protocol):
    """Where keys are issued: the platform's service accounts."""

    def create_service_account(self, **kwargs: Any) -> dict[str, Any] | None: ...

    def create_machine_token(self, **kwargs: Any) -> dict[str, Any]: ...

    def delete_service_account(
        self, service_account_key: str, account_id: str | None = None
    ) -> dict[str, Any] | None: ...


def _error(kind: type[ServiceError], message: str, code: str, **details: Any) -> ServiceError:
    return kind(message, payload={"error": message, "code": code, **details})


# -- keys, for an administrator --------------------------------------------------------


def _view(row: Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "internal": bool(row["internal"]),
        "bases": [
            {
                "id": base["id"],
                "name": base["name"],
                # Closed later, for a website, or archived: the key does not open it any more.
                "open": (row["internal"] or base["audience"] == Audience.ALL_EMPLOYEES)
                and base["status"] == "active",
            }
            for base in row["bases"]
        ],
        "active": bool(row["active"]),
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
    }


def list_sites(session: StorageSession, scope: ScopeContext) -> list[dict[str, Any]]:
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        return [_view(row) for row in storage.sites(str(scope.account_id))]


def _require_person(scope: ScopeContext) -> None:
    """A key outlives the connection that asked for it, so only a signed-in person does."""
    require_permission(scope, MANAGE_PERMISSION)
    if is_token_scoped_principal(scope):
        raise _error(
            ServiceForbiddenError,
            "Only an administrator who is signed in to Flow Steward can do this",
            "knowledge_site_person_required",
        )


def _checked(raw: Mapping[str, Any]) -> tuple[str, list[str]]:
    name = " ".join(str(raw.get("name") or "").split())
    base_ids = list(dict.fromkeys(str(item) for item in raw.get("base_ids") or ()))
    errors = []
    if not 1 <= len(name) <= MAX_NAME:
        errors.append(FieldError("name", "required", f"1 to {MAX_NAME} characters are expected"))
    if not 1 <= len(base_ids) <= MAX_BASES:
        errors.append(FieldError("base_ids", "required", f"Choose 1 to {MAX_BASES} bases"))
    if errors:
        raise validation_failed(errors, code="knowledge_site_invalid")
    return name, base_ids


def create_site(
    session: StorageSession, scope: ScopeContext, accounts: ServiceAccounts, raw: Mapping[str, Any]
) -> dict[str, Any]:
    """A new key. Its secret is in this answer only."""
    _require_person(scope)
    name, base_ids = _checked(raw)
    internal = bool(raw.get("internal"))
    account_id, actor = str(scope.account_id), actor_of(scope)
    with session() as storage:
        for base_id in base_ids:
            base, allowed = open_base(storage, scope, base_id, Action.READ)
            if allowed.closed and not internal:
                message = f"“{base['name']}” is not open to all employees, so a site cannot read it"
                raise validation_failed(
                    [FieldError("base_ids", "closed", message)], code="knowledge_site_invalid"
                )
    key = f"knowledge-site-{uuid.uuid4().hex[:12]}"
    accounts.create_service_account(
        service_account_key=key,
        display_name=name,
        description="Reads company knowledge for a website or a system. Made under API access "
        "of Knowledge Base.",
        scopes=[READ_PERMISSION],
        account_id=account_id,
        created_by=actor[1],
    )
    try:
        issued = accounts.create_machine_token(
            service_account_key=key,
            label=name,
            scopes=[READ_PERMISSION],
            account_id=account_id,
            created_by=actor[1],
        )
        with session() as storage:
            site_id = storage.insert_site(account_id, key, base_ids, internal=internal)
            storage.audit(
                account_id=account_id,
                command="site_key_create",
                actor=actor,
                target={"site_id": site_id},
                payload={"base_ids": base_ids, "internal": internal},
            )
            [row] = [row for row in storage.sites(account_id) if row["id"] == site_id]
    except Exception:
        accounts.delete_service_account(key, account_id=account_id)
        raise
    return {**_view(row), "secret": issued["token"]}


def delete_site(session: StorageSession, scope: ScopeContext, site_id: str) -> dict[str, Any]:
    """The key stops working with this very answer."""
    _require_person(scope)
    account_id = str(scope.account_id)
    with session() as storage:
        if not is_uuid(site_id) or not storage.delete_site(account_id, site_id):
            raise _error(ServiceNotFoundError, "There is no such key", "knowledge_site_not_found")
        storage.audit(
            account_id=account_id,
            command="site_key_delete",
            actor=actor_of(scope),
            target={"site_id": site_id},
            payload={},
        )
    return {"deleted": True}


# -- answers, for the site ---------------------------------------------------------------


def _open(session: StorageSession, scope: ScopeContext) -> SiteScope:
    """The key's own scope, after counting this request."""
    row = None
    if str(scope.principal_type or "").strip().lower() == "service_account":
        with session() as storage:
            row = storage.count_site_request(str(scope.account_id), str(scope.actor_id or ""))
    if row is None:
        raise _error(
            ServiceForbiddenError,
            "This address answers only to a key made under API access of Knowledge Base",
            "knowledge_site_key_required",
        )
    if row["requests"] > REQUESTS_PER_MINUTE:
        raise ServiceError(
            f"More than {REQUESTS_PER_MINUTE} requests in a minute. Try again shortly",
            status_code=429,
            payload={
                "error": f"More than {REQUESTS_PER_MINUTE} requests in a minute. Try again shortly",
                "code": "knowledge_site_limit",
                "retry_after_seconds": row["seconds_left"],
            },
        )
    return SiteScope(
        **scope.model_dump(exclude={"base_ids", "site_id"}),
        site_id=row["id"],
        internal=bool(row["internal"]),
        base_ids=frozenset(row["base_ids"]),
    )


def _open_bases(storage: KnowledgeStorage, scope: SiteScope, wanted: Sequence[str]) -> list[str]:
    """The named bases, or all of the key. A base that was closed since is gone for it."""
    for base_id in wanted:
        open_base(storage, scope, base_id, Action.READ)
    if wanted:
        return list(wanted)
    rows = storage.bases(str(scope.account_id), readable_audiences(scope), archived=False)
    return [row["id"] for row in rows if row["id"] in scope.base_ids]


def _is_valid(content: Mapping[str, Any]) -> bool:
    return not _NOT_VALID & set(card_notices(content, today()))


def _short(card_id: str, row: Row) -> dict[str, Any]:
    return {
        "base_id": row["base_id"],
        "card_id": card_id,
        "card_key": row["card_key"],
        "title": row["content_jsonb"]["title"],
    }


def _card(card_id: str, row: Row, types: TypeSet) -> dict[str, Any]:
    """What a visitor may see of a card. Everything is named here: nothing that is added to
    cards later reaches a website by itself."""
    content, typed = row["content_jsonb"], types.of_card(row)
    return {
        **_short(card_id, row),
        "description": content["description"],
        "type": typed["entity_type"],
        "fields": typed["fields"],
        "categories": content["categories"],
        "tags": content["tags"],
    }


def _one_link(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The filter of a block in ``related``. One link away: a second step could pass through
    a card the key does not open."""
    kind = str(raw.get("kind") or "")
    if not kind or kind.partition(":")[0] in {"*", *_NOT_SHOWN}:
        message = "Give the linked_to of a block in related"
        raise validation_failed(
            [FieldError("linked_to.kind", "invalid", message)], code="knowledge_filter_invalid"
        )
    return {"card_id": raw.get("card_id"), "kinds": [kind], "hops": 1}


def site_search(
    session: StorageSession,
    scope: ScopeContext,
    question: str,
    *,
    embed: SiteEmbedder,
    base_ids: Sequence[str] = (),
    filters: Mapping[str, Any] | None = None,
    linked_to: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_RESULTS,
) -> dict[str, Any]:
    """The cards that answer a question, best first."""
    site = _open(session, scope)
    with session() as storage:
        opened = _open_bases(storage, site, base_ids)
    if not opened:
        return {"results": [], "semantic_search": "off"}

    def may_ask() -> bool:
        with session() as storage:
            return storage.count_site_question(site.site_id) <= QUESTIONS_PER_MINUTE

    found = search(
        session,
        site,
        question,
        embed=lambda account_id, text: embed(account_id, text, may_ask),
        base_ids=opened,
        filters=filters,
        linked_to=_one_link(linked_to) if linked_to else None,
        limit=_with_spare(limit),
        most=MAX_SITE_RESULTS,
        how="site",
    )
    cards = _cards(session, site, opened, found["results"], limit)
    return {
        "results": [card for _hit, card in cards],
        "semantic_search": found["semantic_search"],
    }


def _with_spare(limit: int) -> int:
    """What to ask for: cards that are not valid today are left out afterwards."""
    return max(MAX_RESULTS, min(int(limit), MAX_SITE_RESULTS))


def _cards(
    session: StorageSession,
    site: SiteScope,
    base_ids: Sequence[str],
    hits: Sequence[Mapping[str, Any]],
    limit: int,
) -> list[tuple[Mapping[str, Any], dict[str, Any]]]:
    """The hits the key may show, each with its card."""
    account_id, audiences = str(site.account_id), readable_audiences(site)
    order = [hit["card_id"] for hit in hits]
    with session() as storage:
        rows = storage.published_cards(account_id, audiences, order) if order else {}
        types = TypeSet(storage.readable_types(account_id, audiences, base_ids))
    cards = [
        (hit, _card(hit["card_id"], rows[hit["card_id"]], types))
        for hit in hits
        if hit["card_id"] in rows and _is_valid(rows[hit["card_id"]]["content_jsonb"])
    ]
    return cards[: max(1, min(int(limit), MAX_SITE_RESULTS))]


def _find_card(
    storage: KnowledgeStorage, site: SiteScope, base_id: str, card_id: str, key: str
) -> tuple[str, Row, AllowedScope]:
    """A published card that is valid today, by its ID or by its key."""
    _base, allowed = open_base(storage, site, base_id, Action.READ)
    if key:
        card = storage.cards_by_key(base_id, [key]).get(key)
    else:
        card = storage.card(base_id, card_id) if is_uuid(card_id) else None
    if card is None:
        raise card_not_found()
    found = str(card["id"])
    rows = storage.published_cards(str(site.account_id), readable_audiences(site), [found])
    if found not in rows or not _is_valid(rows[found]["content_jsonb"]):
        raise card_not_found()
    return found, rows[found], allowed


def site_similar(
    session: StorageSession,
    scope: ScopeContext,
    base_id: str,
    *,
    card_id: str = "",
    key: str = "",
    base_ids: Sequence[str] = (),
    filters: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_RESULTS,
) -> dict[str, Any]:
    """The cards most like one card, such as similar goods, the nearest first."""
    site = _open(session, scope)
    with session() as storage:
        start, _row, _allowed = _find_card(storage, site, base_id, card_id, key)
    found = similar_cards(
        session,
        site,
        start,
        base_ids=base_ids,
        filters=filters,
        limit=_with_spare(limit),
        most=MAX_SITE_RESULTS,
        how="site",
    )
    cards = _cards(session, site, list(base_ids) or [base_id], found["results"], limit)
    return {
        "results": [{**card, "similarity": hit["similarity"]} for hit, card in cards],
        "semantic_search": found["semantic_search"],
    }


def _field_view(item: TypeField) -> dict[str, Any]:
    """What is needed to show a field and to filter by it."""
    view: dict[str, Any] = {
        "key": item.key,
        "label": item.label,
        "kind": item.kind,
        "options": list(item.options),
        "filter": "filter" in item.settings,
    }
    if item.fields:
        view["fields"] = [_field_view(part) for part in item.fields]
    return view


def _type_view(card_type: CardType) -> dict[str, Any]:
    return {
        "name": card_type.name,
        "cards": card_type.card_count,
        "fields": [_field_view(item) for item in card_type.fields],
    }


def site_structure(session: StorageSession, scope: ScopeContext) -> dict[str, Any]:
    """What the key opens, for building filters: the bases, their types with fields, and the
    categories and tags their cards use."""
    site = _open(session, scope)
    with session() as storage:
        bases = []
        for base_id in _open_bases(storage, site, ()):
            base, _allowed = open_base(storage, site, base_id, Action.READ)
            categories, all_categories = storage.categories(base_id, limit=MAX_CATEGORIES)
            tags, all_tags = storage.tags(base_id, "", limit=MAX_TAGS)
            bases.append(
                {
                    "base_id": base_id,
                    "name": base["name"],
                    "language": base["language"],
                    "types": [_type_view(item) for item in TypeSet(storage.types(base_id))],
                    "categories": categories,
                    "more_categories": all_categories - len(categories),
                    "tags": tags,
                    "more_tags": all_tags - len(tags),
                }
            )
    return {"bases": bases}


def site_card(
    session: StorageSession, scope: ScopeContext, base_id: str, *, card_id: str = "", key: str = ""
) -> dict[str, Any]:
    """One card, by its ID or by its key, with the cards linked to it."""
    site = _open(session, scope)
    with session() as storage:
        found, row, allowed = _find_card(storage, site, base_id, card_id, key)
        types = TypeSet(storage.types(base_id))
        related = _related(storage, site, found)
        record_read(storage, site, allowed, [found], "site")
    return {**_card(found, row, types), "related": related}


def _title(kind: RelationKind, *, reverse: bool) -> str:
    return kind.reverse_name if reverse and kind.reverse_name else kind.name


def _related(storage: KnowledgeStorage, scope: SiteScope, card_id: str) -> list[dict[str, Any]]:
    """The linked cards the key opens, one block for each way a kind of link reads. What
    people linked comes first, then what the data shows, strongest first. How often two
    cards went together is the company's own business and stays out."""
    account_id, audiences = str(scope.account_id), readable_audiences(scope)
    kinds = KindSet(storage.relation_kinds(account_id))
    links = [
        (link["kind"], link["direction"] == "in", link["card_id"])
        for link in linked_cards(storage, account_id, audiences, [card_id])[card_id]
    ]
    for group in computed_links(storage, scope, kinds, card_id):
        step = group["linked_to"]["kinds"][0]
        links += [(group["kind"], step.endswith(":in"), item["card_id"]) for item in group["cards"]]
    rows = storage.published_cards(account_id, audiences, {link[2] for link in links})
    blocks: dict[tuple[str, str, str], dict[str, Row]] = {}
    for kind_id, reverse, other in links:
        row = rows.get(other)
        if (
            kind_id in _NOT_SHOWN
            or row is None
            or row["base_id"] not in scope.base_ids
            or not _is_valid(row["content_jsonb"])
        ):
            continue
        kind = kinds.get(kind_id)
        # A kind that reads the same both ways is one block and one filter.
        step = f"{kind_id}:{'in' if reverse else 'out'}" if kind.reverse_name else kind_id
        block = blocks.setdefault((kind_id, _title(kind, reverse=reverse), step), {})
        if len(block) < LINKS_SHOWN:
            block.setdefault(other, row)
    shown = {other: row for block in blocks.values() for other, row in block.items()}
    reads = {other: (row["base_id"], row["audience"]) for other, row in shown.items()}
    record_reads(storage, scope, reads, "link")
    return [
        {
            "kind": kind_id,
            "name": name,
            # As it is, the filter that leaves the cards of this block in a search.
            "linked_to": {"card_id": card_id, "kind": step},
            "cards": [_short(other, row) for other, row in block.items()],
        }
        for (kind_id, name, step), block in blocks.items()
    ]


__all__ = [
    "MAX_SITE_RESULTS",
    "QUESTIONS_PER_MINUTE",
    "REQUESTS_PER_MINUTE",
    "ServiceAccounts",
    "create_site",
    "delete_site",
    "list_sites",
    "site_card",
    "site_search",
    "site_similar",
    "site_structure",
]
