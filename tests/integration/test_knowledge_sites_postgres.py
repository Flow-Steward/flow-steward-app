"""A website key on real PostgreSQL: issued by the platform, limited, and gone at once."""

from __future__ import annotations

from types import SimpleNamespace

import psycopg
import pytest

from core.application.auth.resolve import resolve_bearer_principal
from core.application.knowledge_base import site_access
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.publication import publish_cards
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.management.errors import ServiceError, ServiceForbiddenError
from core.application.management.scope import scope_from_principal
from core.application.settings.embedding_repository import EMBEDDING_DIMENSIONS
from core.infrastructure.db import psycopg_runtime
from core.infrastructure.db.logger_extensions_accounts_common import (
    PlatformLoggerExtensionsAccountsCommonMixin,
)
from core.infrastructure.db.logger_extensions_accounts_service_tokens_mixin import (
    PlatformLoggerServiceTokensMixin,
)
from core.infrastructure.db.platform_logger_core_mixin import PlatformLoggerCoreMixin
from tests.integration._knowledge_world import knowledge_database
from tests.unit.knowledge_base.knowledge_world import person

pytestmark = pytest.mark.integration

ADMIN = person("anna")
OFF = lambda _account, _text, _may_ask: QueryVector(SemanticState.OFF)  # noqa: E731


class Platform(
    PlatformLoggerServiceTokensMixin,
    PlatformLoggerExtensionsAccountsCommonMixin,
    PlatformLoggerCoreMixin,
):
    """Only the service accounts of the platform's store."""

    def __init__(self, dsn: str) -> None:
        self.conn = psycopg_runtime.connect(dsn)
        self.conn.autocommit = True
        self._column_exists_cache = {}


@pytest.fixture(scope="module")
def database():
    yield from knowledge_database()


@pytest.fixture
def shop(database):
    platform = Platform(database.dsn)
    bases = {}
    for name, title in (("Goods", "Larch board"), ("Rules", "Margin on boards")):
        values = {"name": name, "audience": "all_employees"}
        bases[name] = create_base(database.session, ADMIN, values)["id"]
        card = {"card_key": "c1", "title": title, "description": "For a terrace."}
        publish_cards(database.session, ADMIN, bases[name], [card])
    values = {"name": "Shop site", "base_ids": [bases["Goods"]]}
    site = site_access.create_site(database.session, ADMIN, platform, values)
    yield SimpleNamespace(platform=platform, site=site, **bases)
    database.query("DELETE FROM service_accounts")
    database.query("DELETE FROM knowledge_bases")
    platform.conn.close()


def signed_in(shop):
    """The scope the API gives to whoever holds the secret, or nothing."""
    principal = resolve_bearer_principal(shop.platform, shop.site["secret"])
    return scope_from_principal(principal) if principal else None


def test_the_issued_key_reads_its_base_and_no_other(database, shop) -> None:
    key = signed_in(shop)
    found = site_access.site_search(database.session, key, "boards", embed=OFF)["results"]
    assert [card["title"] for card in found] == ["Larch board"]
    assert site_access.site_card(database.session, key, shop.Goods, key="c1")["related"] == []
    with pytest.raises(ServiceError):
        site_access.site_card(database.session, key, shop.Rules, key="c1")
    [listed] = site_access.list_sites(database.session, ADMIN)
    assert (listed["name"], listed["active"]) == ("Shop site", True)
    assert listed["last_used_at"] and listed["bases"][0]["name"] == "Goods"
    assert shop.site["secret"] not in repr(database.query("SELECT * FROM machine_tokens"))


def test_requests_and_questions_are_counted_by_the_minute(database, shop) -> None:
    key = signed_in(shop)
    with database.session() as storage:
        counted = [storage.count_site_request(key.account_id, key.actor_id) for _ in range(3)]
        assert [row["requests"] for row in counted] == [1, 2, 3]
        assert counted[0]["base_ids"] == [shop.Goods] and 1 <= counted[0]["seconds_left"] <= 60
        assert [storage.count_site_question(counted[0]["id"]) for _ in range(2)] == [1, 2]
        assert storage.count_site_request(key.account_id, "another-account") is None
    database.query("UPDATE knowledge_sites SET minute_from = now() - INTERVAL '61 seconds'")
    with database.session() as storage:
        row = storage.count_site_request(key.account_id, key.actor_id)
        assert row["requests"] == 1 and storage.count_site_question(row["id"]) == 1


def test_a_deleted_key_leaves_nothing_behind(database, shop) -> None:
    key = signed_in(shop)
    site_access.delete_site(database.session, ADMIN, shop.site["id"])
    assert signed_in(shop) is None
    with pytest.raises(ServiceForbiddenError):
        site_access.site_search(database.session, key, "boards", embed=OFF)
    with psycopg.connect(database.dsn) as conn:
        for table in ("machine_tokens", "knowledge_sites", "knowledge_site_bases"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_a_key_switched_off_in_settings_is_shown_as_off(database, shop) -> None:
    database.query("UPDATE service_accounts SET is_active = false")
    assert signed_in(shop) is None
    assert site_access.list_sites(database.session, ADMIN)[0]["active"] is False


def _direction(database, base: str, card_key: str, x: float, y: float) -> None:
    """Give the passages of a card a vector that points this way."""
    vector = "[" + ",".join([str(x), str(y), *["0"] * (EMBEDDING_DIMENSIONS - 2)]) + "]"
    database.query(
        "UPDATE knowledge_passages p SET embedding = %s::public.vector FROM knowledge_cards c "
        "WHERE c.id = p.card_id AND c.base_id = %s AND c.card_key = %s RETURNING p.ordinal",
        (vector, base, card_key),
    )


def test_similar_cards_come_from_the_stored_vectors(database, shop) -> None:
    key = signed_in(shop)
    more = [
        {"card_key": name, "title": name, "description": "Wood."}
        for name in ("oak", "pine", "glue", "new")
    ]
    publish_cards(database.session, ADMIN, shop.Goods, more)
    ways = {"c1": (1, 0), "oak": (1, 0.1), "pine": (1, 0.8), "glue": (0, 1)}
    for name, (x, y) in ways.items():
        _direction(database, shop.Goods, name, x, y)
    _direction(database, shop.Rules, "c1", 1, 0)
    ask = {"key": "c1"}
    found = site_access.site_similar(database.session, key, shop.Goods, **ask)
    # Another base is as near, and "glue" and the card without a vector are not alike.
    assert [card["card_key"] for card in found["results"]] == ["oak", "pine"]
    assert found["results"][0]["similarity"] == 0.995
    waiting = site_access.site_similar(database.session, key, shop.Goods, key="new")
    assert waiting == {"results": [], "semantic_search": "unavailable"}


def test_the_key_of_an_internal_system_opens_a_closed_base(database, shop) -> None:
    closed = create_base(database.session, ADMIN, {"name": "Costs"})["id"]
    card = {"card_key": "k", "title": "Larch cost", "description": "For a terrace."}
    publish_cards(database.session, ADMIN, closed, [card])
    values = {"name": "CRM", "base_ids": [closed], "internal": True}
    made = site_access.create_site(database.session, ADMIN, shop.platform, values)
    assert made["internal"] and made["bases"][0]["open"]
    key = signed_in(SimpleNamespace(platform=shop.platform, site=made))
    found = site_access.site_search(database.session, key, "larch", embed=OFF)["results"]
    assert [item["title"] for item in found] == ["Larch cost"]
    [base] = site_access.site_structure(database.session, key)["bases"]
    assert base["name"] == "Costs"
    website = {**values, "internal": False}
    with pytest.raises(ServiceError):
        site_access.create_site(database.session, ADMIN, shop.platform, website)
