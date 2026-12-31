"""The boundary between the rules of a knowledge base and how it is stored (ADR 0086 §14).

Access, publication and snapshot rules live above it; one implementation,
:mod:`core.application.knowledge_base.postgres`, lives below. This is an internal seam,
not a contract for extensions. Every method runs inside the caller's transaction.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from core.application.knowledge_base.narrowing import CardFilter, CardSort

Row = dict[str, Any]

#: What an exact list can be ordered by.
LIST_SORTS = ("title", "updated", "review_by")


class KnowledgeStorage(Protocol):
    # -- bases -------------------------------------------------------------------------
    def insert_base(self, values: Mapping[str, Any]) -> str: ...
    def base(
        self, account_id: str, base_id: str, *, lock: bool = False, trashed: bool = False
    ) -> Row | None:
        """The base with its owner's name and role. ``lock`` serialises its publications. One
        in the trash is found only with ``trashed``, and then no other."""
        ...

    def bases(
        self, account_id: str, audiences: Collection[str], *, archived: bool
    ) -> list[Row]: ...
    def lock_bases(self, account_id: str, base_ids: Collection[str]) -> None:
        """Lock several bases in one order, so that two such changes never wait for each other."""
        ...

    def type_in_taxonomy(self, account_id: str, type_id: str) -> bool:
        """Whether a taxonomy of any active base names the type."""
        ...

    def uses_labels(
        self,
        base_id: str,
        key: str,
        terms: Collection[str],
        *,
        type_ids: Collection[str] | None = None,
    ) -> bool:
        """Published cards or active drafts still reference a category or tag."""

    def structures(self, account_id: str, audiences: Collection[str]) -> list[Row]:
        """Active bases with types, taxonomy settings and distinct published labels."""
        ...

    def update_base(self, base_id: str, values: Mapping[str, Any]) -> None: ...
    def delete_base(self, base_id: str) -> None: ...
    def trash_base(self, base_id: str, actor: str) -> None: ...
    def untrash_base(self, base_id: str) -> None: ...
    def user_id(self, username: str) -> str | None: ...
    def account_users(self, account_id: str) -> list[Row]: ...
    def places(self, account_id: str) -> dict[str, list[Row]]:
        """The ``workspace`` and ``project`` rows that are not in the trash."""
        ...

    def next_snapshot(self, base_id: str) -> int: ...

    # -- types of cards ------------------------------------------------------------------
    def types(self, base_id: str) -> list[Row]:
        """The base's types in order of name, with the number of published cards."""
        ...

    def readable_types(
        self, account_id: str, audiences: Collection[str], base_ids: Collection[str] | None
    ) -> list[Row]:
        """The types of the active bases the caller may read."""
        ...

    def insert_type(self, base_id: str, values: Mapping[str, Any]) -> str: ...
    def update_type(self, type_id: str, values: Mapping[str, Any]) -> None: ...
    def delete_type(self, type_id: str) -> None: ...
    def type_usage(self, type_id: str) -> int:
        """Cards of the type: published, withdrawn or in a draft."""
        ...

    def field_usage(
        self, base_id: str, type_id: str, keys: Collection[str]
    ) -> tuple[dict[str, int], int]:
        """For each field that ever had a value, the cards that have one now; and the
        cards that have any of them."""
        ...

    # -- what extensions bring ------------------------------------------------------------
    def insert_package_base(self, values: Mapping[str, Any]) -> None: ...
    def package_bases(self, account_id: str, extension_id: str, *, lock: bool = False) -> list[Row]:
        """Every base an extension brought to the account, archived ones too."""
        ...

    def package_enabled(self, account_id: str, extension_id: str) -> bool:
        """Whether the account has the extension installed and enabled."""
        ...

    def package_templates(self, account_id: str) -> list[Row]:
        """The structures that enabled extensions of the account offer for a new base."""
        ...

    # -- cards and their published revisions --------------------------------------------
    def card(self, base_id: str, card_id: str, *, trashed: bool = False) -> Row | None:
        """One in the trash is found only with ``trashed``, and then no other."""
        ...

    def cards_by_id(self, account_id: str, card_ids: Collection[str]) -> dict[str, Row]:
        """Cards of any base of the account, with the audience and status of their base. One in
        the trash is among them, as an unpublished card."""
        ...

    def cards_by_key(self, base_id: str, keys: Collection[str]) -> dict[str, Row]: ...
    def upsert_cards(self, rows: Sequence[Mapping[str, Any]]) -> None: ...
    def unpublish_cards(self, card_ids: Collection[str]) -> None: ...
    def set_owner(self, card_id: str, user_id: str) -> None: ...
    def transfer_cards(self, base_id: str, from_user: str | None, to_user: str) -> int: ...
    def delete_card(self, card_id: str) -> None: ...
    def trash_card(
        self, card_id: str, actor: str, *, was_published: bool, erase_files: bool
    ) -> None: ...
    def untrash_card(self, card_id: str) -> None: ...
    def insert_revisions(self, rows: Sequence[Mapping[str, Any]]) -> None: ...
    def close_revisions(self, card_ids: Collection[str], snapshot_seq: int) -> None: ...
    def revision(self, card_id: str, revision: int) -> Row | None: ...
    def revisions_of(self, wanted: Mapping[str, int]) -> dict[str, Row]:
        """The named revision of each card, by card."""
        ...

    def revisions(self, card_id: str) -> list[Row]: ...

    def published(self, base_id: str, type_id: str | None = None) -> list[Row]:
        """The current revision of every published card, with its key."""
        ...

    def system_card(self, base_id: str) -> Row | None:
        """The published card of the described system, the one that has the manifest."""
        ...

    def workflows(self, account_id: str, workflow_ids: Collection[str]) -> dict[str, str]:
        """The names of the workflows that exist."""
        ...

    def cards_about_workflow(
        self, account_id: str, audiences: Collection[str], workflow_id: str
    ) -> list[str]:
        """The published cards that link to a workflow, by title."""
        ...

    # -- relations ---------------------------------------------------------------------
    def relations(self, account_id: str, card_ids: Collection[str]) -> list[Row]:
        """Relations from or to the cards whose both ends are published."""
        ...

    def links(self, account_id: str, card_ids: Collection[str]) -> list[tuple[str, str, str]]:
        """The same as (source, target, kind), from the graph when it is up to date."""
        ...

    def readable_cards(
        self, account_id: str, audiences: Collection[str], card_ids: Collection[str]
    ) -> set[str]:
        """Those of the cards that are published where the caller may read."""
        ...

    def replace_relations(
        self, account_id: str, relations: Mapping[str, Sequence[tuple[str, str]]], author: str
    ) -> None:
        """The links of each card as (kind, other card), in place of those it had."""
        ...

    def restore_relations(self, account_id: str, base_id: str, card_ids: Collection[str]) -> None:
        """The links that published cards of other bases have to these cards, which are back."""
        ...

    # -- kinds of relations --------------------------------------------------------------
    def relation_kinds(self, account_id: str, *, lock: str = "") -> list[Row]:
        """The account's own kinds. With ``share`` none can be deleted until the end of
        the transaction; with ``update`` nobody else changes them."""
        ...

    def insert_relation_kind(self, account_id: str, values: Mapping[str, Any]) -> str: ...
    def update_relation_kind(self, kind_id: str, values: Mapping[str, Any]) -> None: ...
    def delete_relation_kind(self, kind_id: str) -> None: ...
    def relation_kind_usage(self, account_id: str, kind_id: str) -> int:
        """Cards that have, or had in a kept version or a draft, a link of the kind."""
        ...

    def relation_counts(self, account_id: str) -> dict[str, int]: ...
    def card_types(self, account_id: str, card_ids: Collection[str]) -> dict[str, str | None]: ...
    def link_targets(
        self,
        account_id: str,
        audiences: Collection[str],
        *,
        base_id: str,
        type_ids: Collection[str],
        text: str,
        limit: int,
    ) -> list[Row]: ...

    # -- drafts ------------------------------------------------------------------------
    def insert_draft(self, values: Mapping[str, Any]) -> str: ...
    def draft(self, base_id: str, draft_id: str, *, lock: bool = False) -> Row | None: ...
    def draft_by_key(self, base_id: str, author: str, key: str) -> Row | None: ...
    def drafts(
        self,
        account_id: str,
        *,
        statuses: Collection[str],
        base_id: str | None = None,
        author: str | None = None,
    ) -> list[Row]: ...
    def update_draft(self, draft_id: str, values: Mapping[str, Any]) -> None: ...
    def draft_cards(self, draft_id: str) -> list[Row]: ...
    def upsert_draft_card(self, draft_id: str, values: Mapping[str, Any]) -> None: ...
    def upsert_draft_cards(self, draft_id: str, rows: Sequence[Mapping[str, Any]]) -> None: ...
    def delete_draft_cards(self, draft_id: str, card_ids: Collection[str] | None = None) -> int: ...
    def delete_card_from_drafts(self, card_id: str) -> None: ...

    # -- journals ----------------------------------------------------------------------
    def insert_publication(self, values: Mapping[str, Any]) -> None: ...
    def publication_of_draft(self, draft_id: str) -> Row | None: ...
    def record_erasure(
        self,
        account_id: str,
        base_id: str,
        actor: str,
        *,
        card_id: str | None = None,
        file_id: str | None = None,
    ) -> None:
        """A card, a file, or without either the whole base."""
        ...

    def audit(
        self,
        *,
        account_id: str,
        command: str,
        actor: tuple[str, str],
        target: Mapping[str, Any],
        payload: Mapping[str, Any],
    ) -> None: ...

    # -- search text of the published revision --------------------------------------------
    def replace_passages(
        self, *, base_id: str, language: str, cards: Sequence[tuple[str, int, Sequence[Row]]]
    ) -> None:
        """The searchable text of cards, as (card, revision, passages)."""
        ...

    def delete_passages(self, card_ids: Collection[str]) -> None: ...
    def forget_words(self, base_id: str) -> None:
        """Drop the words of the base that no passage uses any more."""
        ...

    # -- exact lists -------------------------------------------------------------------
    def list_page(
        self,
        *,
        base_id: str,
        snapshot_seq: int,
        filters: CardFilter,
        sort: CardSort,
        after: tuple[str, str] | None,
        limit: int,
        offset: int = 0,
    ) -> tuple[list[Row], int]:
        """Cards as published at ``snapshot_seq`` and not withdrawn since, and their count."""
        ...

    def list_with_drafts(
        self,
        *,
        base_id: str,
        draft_ids: Collection[str],
        states: Collection[str],
        filters: CardFilter,
        sort: CardSort,
        limit: int,
        offset: int = 0,
    ) -> tuple[list[Row], int, int]:
        """The cards of a base as they are now, each version that waits in one of these
        drafts in place of the published one; their count, and how many of them wait."""
        ...

    def drafted_keys(self, draft_ids: Collection[str], keys: Collection[str]) -> list[Row]:
        """Which of these card keys are in which of these drafts."""
        ...

    def open_snapshot(
        self, *, base_id: str, snapshot_seq: int, actor: str, query_hash: str, minutes: int
    ) -> str: ...
    def use_snapshot(self, snapshot_id: str, *, minutes: int) -> Row | None: ...
    def categories(self, base_id: str, *, limit: int) -> tuple[list[Row], int]:
        """Branches of the tree with their ``cards``, the upper ones first, and how many
        there are in all."""
        ...

    def tags(self, base_id: str, text: str, *, limit: int) -> tuple[list[Row], int]:
        """Tags that have the text in them, the most used first, and how many there are."""
        ...

    def withdrawn(self, base_id: str) -> list[Row]: ...

    # -- search ------------------------------------------------------------------------
    def search_words(
        self,
        *,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
        words: Sequence[str],
        narrow: CardFilter,
        min_share: float,
        limit: int,
    ) -> list[Row]: ...
    def search_vectors(
        self,
        *,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
        vector: Sequence[float],
        min_similarity: float,
        narrow: CardFilter,
        limit: int,
    ) -> list[Row]: ...
    def card_vector(self, card_id: str) -> list[float] | None:
        """The mean of the vectors of the card's published text, if it has any."""
        ...

    def index_state(
        self,
        account_id: str,
        audiences: Collection[str],
        base_ids: Collection[str] | None,
    ) -> Row: ...
    def is_waiting(
        self, account_id: str, audiences: Collection[str], base_ids: Collection[str]
    ) -> bool:
        """Whether some published text of these bases has no vector yet."""
        ...

    def published_cards(
        self,
        account_id: str,
        audiences: Collection[str],
        card_ids: Collection[str],
        narrow: CardFilter | None = None,
    ) -> dict[str, Row]:
        """The published revision of each card the caller may read; others are absent."""
        ...

    def record_unanswered(self, account_id: str, question_hash: str, question: str) -> None: ...
    def queue_counts(
        self, account_id: str, actor: str, audiences: Collection[str], *, days: int
    ) -> dict[str, int]: ...

    def unanswered(
        self, account_id: str, *, days: int, page: int, per_page: int, search: str, frequency: str
    ) -> tuple[list[Row], int]: ...
    def forget_unanswered(self, account_id: str, question_ids: Sequence[str]) -> int: ...

    # -- background indexing -----------------------------------------------------------
    def accounts_to_index(self) -> list[str]: ...
    def claim_passages(self, account_id: str, *, limit: int, seconds: int) -> list[Row]: ...
    def store_vectors(self, vectors: Sequence[tuple[str, int, str, Sequence[float]]]) -> int: ...
    def postpone_passages(self, passages: Sequence[Row], *, max_seconds: int) -> None: ...

    # -- readers' reports --------------------------------------------------------------
    def insert_report(self, card_id: str, revision: int, message: str, reporter: str) -> None: ...
    def open_reports(self, account_id: str) -> list[Row]: ...
    def resolve_reports(self, card_id: str, report_ids: Collection[str], actor: str) -> int: ...

    # runs of workflows
    def workflow_uses(self, account_id: str, base_id: str) -> list[Row]:
        """workflow_id, name and action of the steps that name the base."""

    def add_run_cards(
        self,
        job_id: str,
        account_id: str,
        step_id: str,
        action: str,
        cards: Sequence[tuple[str, str, int]],
    ) -> None:
        """Which cards a step used, as (base, card, revision)."""

    def restrict_run(self, job_id: str) -> None:
        """Only administrators see this run in full from now on, and those that invoked it."""

    def mark_reading_run(self, job_id: str) -> None:
        """This run and the runs that invoked it have company knowledge in them."""

    def runs_of_card(self, card_id: str, limit: int) -> list[Row]: ...

    # -- original files ------------------------------------------------------------------
    def insert_file_object(self, artifact_id: str, account_id: str, base_id: str) -> None:
        """Write an object down before it is uploaded."""

    def drop_file_object(self, artifact_id: str) -> bool:
        """Give the object up. False when a stored version already uses it."""
        ...

    def forget_file_object(self, artifact_id: str) -> None: ...
    def insert_file(self, values: Mapping[str, Any]) -> str: ...
    def insert_file_version(self, values: Mapping[str, Any]) -> None: ...
    def set_file_access(self, file_id: str, *, admins_only: bool) -> None: ...
    def file_versions(self, base_id: str, file_ids: Collection[str]) -> list[Row]:
        """The versions with the name and settings of their file, the newest first."""
        ...

    def file_by_name(self, base_id: str, name: str) -> Row | None: ...
    def file_by_content(self, base_id: str, sha256: str) -> Row | None: ...
    def files(self, base_id: str) -> list[Row]:
        """Every version with ``card_count``, the published cards made from it, and
        ``use_count``, all kept revisions and drafts that refer to it."""
        ...

    def cards_of_file(self, file_id: str) -> list[Row]: ...
    def files_of_card(self, card_id: str) -> list[Row]: ...
    def readable_files(self, file_ids: Collection[str], author: str) -> set[str]:
        """Those of published cards, of the author's drafts, or added or sent by the author."""
        ...

    def add_sender(self, file_id: str, author: str) -> None:
        """This person sent content that the file already had."""
        ...

    def lock_files(self, file_ids: Collection[str]) -> None:
        """None of them can be removed until the end of the transaction."""

    def set_draft_files(
        self, draft_id: str, card_id: str, files: Sequence[tuple[str, int]]
    ) -> None: ...
    def set_files_of_draft(
        self, draft_id: str, files: Mapping[str, Sequence[tuple[str, int]]]
    ) -> None: ...
    def set_revision_files(
        self, files: Sequence[tuple[str, int, Sequence[tuple[str, int]]]]
    ) -> None:
        """The files of published revisions, as (card, revision, files)."""
        ...

    def move_sources(
        self, moved: Sequence[tuple[str, int, Sequence[Mapping[str, Any]]]]
    ) -> None: ...
    def cards_from_files(self, card_ids: Collection[str]) -> set[str]:
        """Those of the cards that name a file, as they are published or wait in a draft."""
        ...

    def delete_file(self, file_id: str) -> None: ...
    def insert_file_link(
        self, token_hash: str, file_id: str, version: int, minutes: int
    ) -> None: ...
    def drop_file_links(self, base_id: str) -> None: ...
    def use_file_link(self, token_hash: str) -> Row | None: ...

    # -- records of other systems --------------------------------------------------------
    def sync_records(
        self, base_id: str, workflow_id: str, sync_set: str, keys: Collection[str] | None = None
    ) -> list[Row]:
        """The published records of a set, each with the state of its card."""
        ...

    def sync_records_of_cards(self, card_ids: Collection[str]) -> dict[str, Row]:
        """Where cards come from. ``workflow_name`` is None when the workflow is deleted."""
        ...

    def put_sync_records(
        self,
        base_id: str,
        workflow_id: str,
        sync_set: str,
        records: Sequence[tuple[str, str, str | None, bool, str | None]],
    ) -> None:
        """Records as (key, hash, card, whether the set created the card, and for a file the
        set of its rows)."""
        ...

    def sets_of_files(self, base_id: str, workflow_id: str, sync_set: str) -> dict[str, str]:
        """By file the set of its rows, for the files whose rows still have published cards."""
        ...

    def mark_sync_gone(self, card_ids: Collection[str]) -> None: ...
    def keep_gone_card(self, card_id: str) -> None:
        """The set no longer unpublishes a card that was unpublished with its record."""
        ...

    def sync_drafts(self, base_id: str, workflow_id: str | None = None) -> list[Row]:
        """The unfinished drafts made from a comparison, of one workflow or of all."""
        ...

    def cards_of_people(self, base_id: str) -> Row:
        """How many cards that a workflow fills people ``corrected`` or ``withdrawn``, and how
        many published ones are their ``own``, filled by no workflow."""
        ...

    def read_again(self, base_id: str) -> None:
        """The next run writes what people corrected or withdrew as the source has it. A file
        with such a row is read again too."""
        ...

    def mark_filled(self, base_id: str) -> None:
        """A workflow brought the base up to date just now, also when nothing had changed."""
        ...

    def newest_sync(self, base_id: str, workflow_id: str, sync_set: str) -> tuple[str, str]:
        """The newest state of the source that this set was compared with and saved, also when
        nothing had changed: its time and what names it, or two empty texts. Closed drafts
        count too."""
        ...

    def put_newest_sync(
        self, base_id: str, workflow_id: str, sync_set: str, as_of: str, version: str
    ) -> None:
        """Remember a state in which nothing had changed: no draft says how new it was."""
        ...

    # links that follow from data
    def replace_computed_set(
        self, values: Mapping[str, Any], links: Sequence[tuple[str, str, float, int]]
    ) -> Row:
        """Put a set in the place of the one before; its ID and its time."""

    def computed_sets(
        self, account_id: str, *, status: str = "", lock: bool = False
    ) -> list[Row]: ...
    def computed_examples(self, set_id: str, limit: int) -> list[Row]:
        """The strongest links of a set, by the titles of their cards."""

    def activate_computed_set(self, set_id: str) -> None: ...
    def delete_computed_set(self, set_id: str) -> None: ...
    def computed_ends(
        self, account_id: str, card_ids: Collection[str]
    ) -> list[tuple[str, str, str]]:
        """The confirmed links from or to the cards, as (source, target, kind)."""

    def computed_facts(
        self,
        account_id: str,
        card_id: str,
        others: Collection[str],
        *,
        kind: str,
        reverse: bool | None,
    ) -> list[Row]:
        """The newest strength of the links between a card and each of the others."""

    def computed_links_of(
        self,
        account_id: str,
        audiences: Collection[str],
        card_id: str,
        *,
        same_both_ways: Collection[str],
        base_ids: Collection[str] | None,
        marked: bool,
        limit: int,
    ) -> list[Row]:
        """The strongest links of a card for each kind, direction and base, with the total."""

    # -- files of prepared cards ---------------------------------------------------------
    def batch(self, draft_id: str) -> Row | None: ...
    def put_batch(self, draft_id: str, values: Mapping[str, Any]) -> None: ...
    def delete_batch(self, draft_id: str) -> None: ...
    def key_values(self, base_id: str, type_id: str | None, keys: Collection[str]) -> list[Row]:
        """The published cards of a type with the values of the named fields."""
        ...

    def insert_upload_link(
        self, token_hash: str, values: Mapping[str, Any], minutes: int
    ) -> None: ...
    def use_upload_link(self, token_hash: str) -> Row | None:
        """What the link is for, while whoever asked for it may still sign in."""
        ...

    # -- website keys --------------------------------------------------------------------
    def insert_site(
        self,
        account_id: str,
        service_account_key: str,
        base_ids: Collection[str],
        *,
        internal: bool = False,
    ) -> str: ...
    def sites(self, account_id: str) -> list[Row]: ...
    def delete_site(self, account_id: str, site_id: str) -> bool:
        """With its service account, so that the key stops working at once."""
        ...

    def count_site_request(self, account_id: str, service_account_key: str) -> Row | None:
        """The key's ID, whether it is for an internal system, its bases and how much it asked in this minute, this request
        included; nothing for a service account that is no website key."""
        ...

    def count_site_question(self, site_id: str) -> int:
        """How many questions of this minute went to the embedding provider, this one too."""
        ...


class StorageSession(Protocol):
    def __call__(self) -> AbstractContextManager[KnowledgeStorage]: ...


__all__ = ["LIST_SORTS", "KnowledgeStorage", "Row", "StorageSession"]
