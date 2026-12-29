"""One question, three signals (ADR 0086 §10): words, meaning and relations.

Each signal gives a list, and the lists are joined by position, because their scores are
not comparable. Search returns the most relevant cards and says so; it is never a
complete list.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from core.application.canonical_json import canonical_json_hash
from core.application.knowledge_base.access import (
    READ_PERMISSION,
    Action,
    readable_audiences,
    require_permission,
)
from core.application.knowledge_base.bases import (
    bases_of_project,
    different_places,
    open_base,
)
from core.application.knowledge_base.chunking import MAX_PASSAGE, card_passages
from core.application.knowledge_base.context import CONTEXT_BUDGET, passage_with_neighbours
from core.application.knowledge_base.file_sources import SourceFiles
from core.application.knowledge_base.following import narrow_to_linked, pointed_to
from core.application.knowledge_base.models import (
    BaseKind,
    FieldError,
    card_notices,
    validation_failed,
)
from core.application.knowledge_base.narrowing import (
    SEARCH_FILTERS,
    CardFilter,
    parse_filter,
)
from core.application.knowledge_base.queries import today
from core.application.knowledge_base.read_log import read_links, record_reads
from core.application.knowledge_base.relations import card_path
from core.application.knowledge_base.run_access import NamedBasesScope, SiteScope
from core.application.knowledge_base.schema import FIELD_PREFIX, CardType, TypeSet
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.knowledge_base.system_cards import (
    is_marked,
    short_standard,
    standard_lines,
)
from core.application.knowledge_base.words import MAX_QUERY, query_words
from core.application.management.scope import ScopeContext

DEFAULT_RESULTS = 8
MAX_RESULTS = 20
#: Below these a hit is dropped, so that "nothing was found" stays honest. They are
#: tuned on part of the question set in tests/knowledge_questions and checked on the rest.
MIN_WORD_SHARE = 0.5
MIN_SIMILARITY = 0.35
#: How many cards a signal contributes, and how many of the best are followed further.
CANDIDATES = 30
EXPANDED = 5
#: A card that so many of the best results lead to is an answer too, such as the supplier
#: of the paints that were found. No word of the question may be in it, so its place is
#: given to it: at the end of the first five, and to no more than so many cards.
SEVERAL = 2
LIFTED = 2
#: Beside a large catalogue so many of the first five are kept for other cards that were
#: found, such as the rule about returns among a thousand paints.
BESIDE_CATALOGUE = 2
_RANK_OFFSET = 60
_WEIGHTS = {"words": 1.0, "meaning": 1.0, "relation": 0.5}

_WARNINGS = {
    "semantic_off": "Search by meaning is off: no embedding provider is chosen in Settings. "
    "Only words were searched",
    "semantic_unavailable": "The embedding provider did not answer. Only words were searched",
    "semantic_indexing": "Some published text is not indexed for search by meaning yet",
    "different_places": "These cards come from bases of different workspaces or projects. When "
    "the question does not say which one is meant and the answer would differ, ask the user, "
    "then search again with project_id or base_ids",
}

QueryEmbedder = Callable[[str, str], QueryVector]


def fuse(signals: dict[str, Sequence[str]]) -> list[tuple[str, list[str]]]:
    """Cards by reciprocal rank over the signals, each with the signals that found it."""
    scores: dict[str, float] = {}
    matched: dict[str, list[str]] = {}
    for signal, card_ids in signals.items():
        for rank, card_id in enumerate(card_ids, start=1):
            scores[card_id] = scores.get(card_id, 0.0) + _WEIGHTS[signal] / (_RANK_OFFSET + rank)
            matched.setdefault(card_id, []).append(signal)
    order = sorted(scores, key=lambda card_id: (-scores[card_id], card_id))
    return [(card_id, matched[card_id]) for card_id in order]


def lift(
    ranked: Sequence[tuple[str, list[str]]], pointed: Mapping[str, Sequence[str]]
) -> list[tuple[str, list[str]]]:
    """The ranking with the cards that several of the best results lead to among the first
    five. A card already there keeps its place, and nothing above their places moves."""
    place = {card_id: index for index, (card_id, _signals) in enumerate(ranked)}
    several = [card_id for card_id, hits in pointed.items() if len(hits) >= SEVERAL]
    several.sort(key=lambda card_id: (-len(pointed[card_id]), place[card_id]))
    lifted = [ranked[place[card_id]] for card_id in several if place[card_id] >= EXPANDED]
    lifted = lifted[:LIFTED]
    rest = [item for item in ranked if item not in lifted]
    at = EXPANDED - len(lifted)
    return [*rest[:at], *lifted, *rest[at:]]


def beside_catalogue(
    ranked: Sequence[tuple[str, list[str]]], others: Collection[str]
) -> list[tuple[str, list[str]]]:
    """The ranking with some cards that are in no catalogue among the first five."""
    held = sum(card_id in others for card_id, _signals in ranked[:EXPANDED])
    kept = [item for item in ranked[EXPANDED:] if item[0] in others]
    kept = kept[: max(0, BESIDE_CATALOGUE - held)]
    rest = [item for item in ranked if item not in kept]
    at = EXPANDED - len(kept)
    return [*rest[:at], *kept, *rest[at:]]


def search_warnings(*codes: str) -> list[dict[str, Any]]:
    return [{"code": code, "message": _WARNINGS[code]} for code in codes]


def _warnings(
    vector: QueryVector, waiting: bool, places: Sequence[Mapping[str, str]]
) -> list[dict[str, Any]]:
    codes = []
    if vector.state is SemanticState.OFF:
        codes.append("semantic_off")
    elif vector.state is SemanticState.UNAVAILABLE:
        codes.append("semantic_unavailable")
    elif waiting:
        codes.append("semantic_indexing")
    warnings = search_warnings(*codes)
    if places:
        warnings += [
            {**item, "places": list(places)} for item in search_warnings("different_places")
        ]
    return warnings


def _linked(
    storage: KnowledgeStorage,
    account_id: str,
    audiences: Collection[str],
    base_ids: Collection[str] | None,
    narrow: CardFilter,
    best: Sequence[str],
) -> dict[str, list[str]]:
    """Cards one link away from the best hits that may be read and fit the filter, each
    with the hits that lead to it."""
    found = pointed_to(storage, account_id, best)
    readable = storage.published_cards(account_id, audiences, found, narrow) if found else {}
    return {
        card_id: hits
        for card_id, hits in found.items()
        if card_id in readable
        and (base_ids is None or readable[card_id]["base_id"] in base_ids)
        and not is_marked(readable[card_id]["standard_jsonb"])
    }


def _find(
    storage: KnowledgeStorage,
    account_id: str,
    audiences: Collection[str],
    bases: Sequence[Row],
    base_ids: Collection[str] | None,
    question: str,
    vector: QueryVector,
    narrow: CardFilter,
    candidates: int,
) -> tuple[list[tuple[str, list[str]]], dict[str, int], bool]:
    """The ranked cards, the passage that was hit in each, and whether some text is not
    indexed. Catalogues are searched apart from the other bases, so that a thousand similar
    goods leave no other card without a place."""
    near: list[Row] = []
    words: list[Row] = []
    others: set[str] = set()
    waiting = False
    asked = query_words(question)
    for catalogue, group in _groups(bases, base_ids).items():
        where: dict[str, Any] = {
            "account_id": account_id,
            "audiences": audiences,
            "base_ids": group,
            "narrow": narrow,
        }
        found = storage.search_words(
            **where, words=asked, min_share=MIN_WORD_SHARE, limit=candidates
        )
        words += found
        if vector.vector is not None:
            meant = storage.search_vectors(
                **where, vector=vector.vector, min_similarity=MIN_SIMILARITY, limit=candidates
            )
            near += meant
            found = [*found, *meant]
            waiting = waiting or storage.is_waiting(account_id, audiences, group)
        if not catalogue:
            others = {row["card_id"] for row in found}
    near.sort(key=lambda row: -row["similarity"])
    words.sort(key=lambda row: (-row["share"], -row["weight"], row["card_id"]))
    signals: dict[str, Sequence[str]] = {
        "meaning": [row["card_id"] for row in near],
        "words": [row["card_id"] for row in words],
    }
    passage = {row["card_id"]: row["ordinal"] for row in (*words, *near)}
    best = [card_id for card_id, _signals in fuse(signals)[:EXPANDED]]
    pointed = _linked(storage, account_id, audiences, base_ids, narrow, best)
    # A link brings a card the question did not find. It puts no card above a better answer.
    signals["relation"] = [card_id for card_id in pointed if card_id not in passage]
    ranked = beside_catalogue(fuse(signals), others)
    return lift(ranked, pointed), passage, waiting


def _groups(bases: Sequence[Row], base_ids: Collection[str] | None) -> dict[bool, list[str]]:
    """The bases to search: the catalogues under ``True``, all others under ``False``."""
    groups: dict[bool, list[str]] = {}
    for base in bases:
        if base_ids is None or base["id"] in base_ids:
            groups.setdefault(base["kind"] == BaseKind.CATALOGUE, []).append(base["id"])
    return groups


def _columns(card_type: CardType | None, values: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The fields the list of the type shows, each with the card's value, for the page."""
    names = card_type.card_list.columns if card_type else ()
    fields = {FIELD_PREFIX + item.key: item for item in card_type.fields} if card_type else {}
    return [
        {**fields[name].view(), "value": values[fields[name].key]}
        for name in names
        if name in fields and fields[name].key in values
    ]


def _source_files(
    storage: KnowledgeStorage, scope: ScopeContext, cards: Sequence[Row]
) -> dict[str, SourceFiles]:
    contents: dict[str, list[Mapping[str, Any]]] = {}
    for card in cards:
        contents.setdefault(card["base_id"], []).append(card["content_jsonb"])
    return {
        base_id: SourceFiles(storage, scope, base_id, found) for base_id, found in contents.items()
    }


@dataclass(frozen=True, slots=True)
class Hits:
    """Found cards in their order, with what is shown beside each."""

    cards: dict[str, Row]
    links: Mapping[str, Mapping[str, Any]]
    files: Mapping[str, SourceFiles]

    def view(self, types: TypeSet, passage: Mapping[str, int]) -> list[dict[str, Any]]:
        """What a reader gets. ``passage`` says which part of a card's text was hit."""
        return [self._one(card_id, types, passage.get(card_id, 0)) for card_id in self.cards]

    def _one(self, card_id: str, types: TypeSet, ordinal: int) -> dict[str, Any]:
        card = self.cards[card_id]
        content, files = card["content_jsonb"], self.files[card["base_id"]]
        # Cut from this very revision: the stored passages may already be of the next one.
        view, card_type = types.of_card(card), types.get(card["type_id"])
        texts = card_passages(
            content,
            card["card_key"],
            card_type,
            card["fields_jsonb"],
            standard_lines(card["standard_jsonb"], searched=True),
            passage_chars=card.get("passage_chars", MAX_PASSAGE),
        )
        return {
            "base_id": card["base_id"],
            "base_name": card["base_name"],
            "card_id": card_id,
            "card_key": card["card_key"],
            "title": content["title"],
            **view,
            **short_standard(card["standard_jsonb"]),
            "revision": card["revision"],
            "passage": passage_with_neighbours(
                texts, ordinal, budget=card.get("context_chars", CONTEXT_BUDGET)
            ),
            "sources": files.view(content),
            "notices": [*card_notices(content, today()), *files.notices(content)],
            "columns": _columns(card_type, view["fields"]),
            **self.links[card_id],
            "path": card_path(card["base_id"], card_id, int(card["revision"])),
        }


def open_hits(
    storage: KnowledgeStorage, scope: ScopeContext, order: Sequence[str], how: str
) -> Hits:
    """The found cards the caller may read, in this order. Reads of closed bases are
    written down with them."""
    if not order:
        return Hits({}, {}, {})
    account_id, audiences = str(scope.account_id), readable_audiences(scope)
    found = storage.published_cards(account_id, audiences, order)
    cards = {card_id: found[card_id] for card_id in order if card_id in found}
    links = read_links(storage, scope, audiences, list(cards)) if cards else {}
    files = _source_files(storage, scope, list(cards.values()))
    shown = {card_id: (card["base_id"], card["audience"]) for card_id, card in cards.items()}
    record_reads(storage, scope, shown, how)
    return Hits(cards, links, files)


def bases_in_project(
    storage: KnowledgeStorage, scope: ScopeContext, project_id: str, named: Collection[str] | None
) -> set[str]:
    """The bases of the project to search. One that was named and concerns another project is
    refused: an empty answer would look like nothing was written down."""
    rows = storage.bases(str(scope.account_id), readable_audiences(scope), archived=False)
    found = {row["id"] for row in bases_of_project(storage, scope, rows, project_id)}
    if named is None:
        return found
    if not found.issuperset(named):
        raise validation_failed(
            [FieldError("base_ids", "other_project", "A named base does not concern the project")],
            code="knowledge_query_invalid",
        )
    return set(named)


def search(
    session: StorageSession,
    scope: ScopeContext,
    question: str,
    *,
    embed: QueryEmbedder,
    base_ids: Sequence[str] | None = None,
    project_id: str = "",
    filters: Mapping[str, Any] | None = None,
    linked_to: Mapping[str, Any] | None = None,
    limit: int = DEFAULT_RESULTS,
    most: int = MAX_RESULTS,
    how: str = "search",
    no_workflow: bool = False,
) -> dict[str, Any]:
    """Search every base open to the caller, or only the named ones, or those that concern a
    project: of the company, of its workspace and its own. ``filters`` and
    ``linked_to`` are those of a list; only the cards they leave are searched. ``most`` is
    the largest ``limit``: an assistant reads few cards, a program can take more.
    ``no_workflow`` puts the question among the unanswered ones whatever is found: it asks
    for figures no workflow gives."""
    require_permission(scope, READ_PERMISSION)
    text = " ".join(str(question or "").split())
    if not text or len(text) > MAX_QUERY:
        raise validation_failed(
            [FieldError("query", "required", f"1 to {MAX_QUERY} characters are expected")],
            code="knowledge_query_invalid",
        )
    account_id, audiences = str(scope.account_id), readable_audiences(scope)
    size = max(1, min(int(limit), most))
    named = set(base_ids) if base_ids else None
    if named is None and isinstance(scope, NamedBasesScope):
        named = set(scope.base_ids)
    # A named base the caller cannot read, or a wrong filter, is refused before anything
    # leaves for the provider, and the provider is asked outside the reading transaction.
    with session() as storage:
        for base_id in base_ids or ():
            open_base(storage, scope, base_id, Action.READ)
        if project_id:
            named = bases_in_project(storage, scope, project_id, named)
        types = TypeSet(storage.readable_types(account_id, audiences, named))
        narrow, _type = parse_filter(filters or {}, types, today=today(), names=SEARCH_FILTERS)
        narrow, _start = narrow_to_linked(storage, scope, narrow, linked_to)
    vector = embed(account_id, text)
    with session() as storage:
        bases = storage.bases(account_id, audiences, archived=False)
        ranked, passage, waiting = _find(
            storage,
            account_id,
            audiences,
            bases,
            named,
            text,
            vector,
            narrow,
            max(CANDIDATES, size),
        )
        order = [card_id for card_id, _signals in ranked[:size]]
        hits = open_hits(storage, scope, order, how)
        # Whoever named the bases or the project has already said which one is meant.
        places = []
        if named is None:
            hit = {card["base_id"] for card in hits.cards.values()}
            places = different_places(storage, scope, [b for b in bases if b["id"] in hit])
        # A narrowed question is asked again without filters, and only that one counts.
        # What a visitor of a website asks is not kept.
        if ((not hits.cards and not narrow) or no_workflow) and not isinstance(scope, SiteScope):
            storage.record_unanswered(
                account_id, canonical_json_hash({"question": text.casefold()}), text
            )
    signals = dict(ranked)
    results = [{**hit, "matched_by": signals[hit["card_id"]]} for hit in hits.view(types, passage)]
    return {
        "status": "found" if results else "not_found",
        "query": text,
        "narrowed": bool(narrow),
        "results": results,
        "semantic_search": vector.state.value,
        "warnings": _warnings(vector, waiting, places),
    }


__all__ = [
    "DEFAULT_RESULTS",
    "MAX_RESULTS",
    "MIN_SIMILARITY",
    "MIN_WORD_SHARE",
    "Hits",
    "bases_in_project",
    "beside_catalogue",
    "fuse",
    "open_hits",
    "search",
    "search_warnings",
]
