"""Reads of one save or one page, each made once however many cards ask for it.

A draft holds thousands of cards. Whoever goes through them warms the cache with everything
they name, and the rules for one card stay as simple as they are for a single card. Only for
reads that precede every write of the transaction.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any, cast

from core.application.knowledge_base.storage import KnowledgeStorage, Row


class CachedReads:
    def __init__(self, storage: KnowledgeStorage) -> None:
        self._storage = storage
        self._kept: dict[tuple[str, ...], dict[Any, Any]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._storage, name)

    def _many(
        self,
        what: tuple[str, ...],
        wanted: Iterable[Any],
        load: Callable[[set[Any]], Mapping[Any, Any]],
    ) -> dict[Any, Any]:
        kept, names = self._kept.setdefault(what, {}), set(wanted)
        if missing := {name for name in names if name not in kept}:
            found = load(missing)
            kept.update({name: found.get(name) for name in missing})
        return {name: kept[name] for name in names if kept[name] is not None}

    def cards_by_id(self, account_id: str, card_ids: Collection[str]) -> dict[str, Row]:
        return self._many(
            ("cards", account_id),
            card_ids,
            lambda missing: self._storage.cards_by_id(account_id, missing),
        )

    def cards_by_key(self, base_id: str, keys: Collection[str]) -> dict[str, Row]:
        return self._many(
            ("keys", str(base_id)),
            keys,
            lambda missing: self._storage.cards_by_key(str(base_id), missing),
        )

    def revisions_of(self, wanted: Mapping[str, int]) -> dict[str, Row]:
        found = self._many(
            ("revisions",),
            wanted.items(),
            lambda missing: {
                (card_id, int(row["revision"])): row
                for card_id, row in self._storage.revisions_of(dict(missing)).items()
            },
        )
        return {card_id: row for (card_id, _revision), row in found.items()}

    def revision(self, card_id: str, revision: int) -> Row | None:
        return self.revisions_of({card_id: revision}).get(card_id)

    def workflows(self, account_id: str, workflow_ids: Collection[str]) -> dict[str, str]:
        return self._many(
            ("workflows", account_id),
            workflow_ids,
            lambda missing: self._storage.workflows(account_id, missing),
        )

    def account_users(self, account_id: str) -> list[Row]:
        return self._many(
            ("users",), [account_id], lambda _missing: {account_id: self._users(account_id)}
        )[account_id]

    def _users(self, account_id: str) -> list[Row]:
        return self._storage.account_users(account_id)

    def system_card(self, base_id: str) -> Row | None:
        return self._many(
            ("system",), [base_id], lambda _missing: {base_id: self._storage.system_card(base_id)}
        ).get(base_id)

    # -- original files ------------------------------------------------------------------

    def readable_files(self, file_ids: Collection[str], author: str) -> set[str]:
        return set(
            self._many(
                ("readable", author),
                file_ids,
                lambda missing: dict.fromkeys(self._storage.readable_files(missing, author), True),
            )
        )

    def lock_files(self, file_ids: Collection[str]) -> None:
        def lock(missing: set[str]) -> dict[str, bool]:
            self._storage.lock_files(missing)
            return dict.fromkeys(missing, True)

        self._many(("locked",), file_ids, lock)

    def file_versions(self, base_id: str, file_ids: Collection[str]) -> list[Row]:
        def load(missing: set[str]) -> dict[str, list[Row]]:
            rows: dict[str, list[Row]] = {}
            for row in self._storage.file_versions(base_id, missing):
                rows.setdefault(str(row["file_id"]), []).append(row)
            return rows

        found = self._many(("versions", base_id), file_ids, load)
        return [row for file_id in sorted(found) for row in found[file_id]]


def cached_reads(storage: KnowledgeStorage) -> KnowledgeStorage:
    if isinstance(storage, CachedReads):
        return cast("KnowledgeStorage", storage)
    return cast("KnowledgeStorage", CachedReads(storage))


__all__ = ["cached_reads"]
