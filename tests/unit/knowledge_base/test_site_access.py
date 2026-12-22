"""A website key opens the bases an administrator chose, reads what is published and valid,
and says nothing that is only for the company."""

from __future__ import annotations

import pytest

from core.application.knowledge_base import site_access
from core.application.knowledge_base.access import Action, authorize, holds
from core.application.knowledge_base.bases import base_access, create_base, update_base
from core.application.knowledge_base.publication import publish_cards, unpublish
from core.application.knowledge_base.queries import get_card, list_records
from core.application.knowledge_base.relation_kinds import create_kind
from core.application.knowledge_base.removal import archive_base
from core.application.knowledge_base.run_access import SiteScope
from core.application.knowledge_base.search import search
from core.application.knowledge_base.semantic import QueryVector, SemanticState
from core.application.knowledge_base.site_access import (
    create_site,
    delete_site,
    list_sites,
    site_card,
    site_search,
)
from core.application.knowledge_base.types import create_type
from core.application.management.errors import (
    ServiceError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.management.scope import ScopeContext
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, OTHER_ACCOUNT, World, person

ADMIN = person("anna")
OFF = lambda _account, _text, _may_ask: QueryVector(SemanticState.OFF)  # noqa: E731


class Accounts:
    """The platform's service accounts, as far as keys need them."""

    def __init__(self) -> None:
        self.keys: list[str] = []
        self.scopes: list[list[str]] = []

    def create_service_account(self, **values):
        self.keys.append(values["service_account_key"])
        self.scopes.append(values["scopes"])

    def create_machine_token(self, **values):
        self.scopes.append(values["scopes"])
        return {"id": "1", "token": "fs_svc_secret"}

    def delete_service_account(self, key, account_id=None):
        self.keys.remove(key)


def service(key: str, account: str = ACCOUNT) -> ScopeContext:
    """What the API makes of a machine token."""
    return ScopeContext(
        account_id=account,
        actor_id=key,
        principal_type="service_account",
        auth_source="machine",
        token_scopes=frozenset({"knowledge.read"}),
    )


class Shop:
    def __init__(self) -> None:
        self.world, self.accounts = World(), Accounts()
        self.session = self.world.session
        self.goods = self.base("Goods")
        self.rules = self.base("Internal rules")
        self.screws = self.base("Fasteners")
        fields = [{"label": "Colour", "kind": "text", "filter": True}]
        create_type(self.session, ADMIN, self.goods, {"name": "Paint", "fields": fields})
        kind = {"name": "Usually fixed with", "reverse_name": "Usually fixes", "meaning": "Jobs"}
        self.kind = create_kind(self.session, ADMIN, kind)["kind"]
        self.margin = self.put(self.rules, "Margin on boards", "margin")
        self.screw = self.put(self.screws, "Deck screw", "s1")
        self.old_screw = self.put(self.screws, "Old screw", "s0", valid_to="2020-01-01")
        self.board = self.put(
            self.goods,
            "Larch board",
            "b1",
            sources=[{"title": "Purchase price list"}],
            relations=[
                {"kind": self.kind, "card_id": self.screw},
                {"kind": self.kind, "card_id": self.old_screw},
                {"kind": "applies_to", "card_id": self.margin},
            ],
        )
        self.site = create_site(
            self.session,
            ADMIN,
            self.accounts,
            {"name": "Shop site", "base_ids": [self.goods, self.screws]},
        )
        self.key = service(self.accounts.keys[-1])

    def base(self, name: str, audience: str = "all_employees") -> str:
        return create_base(self.session, ADMIN, {"name": name, "audience": audience})["id"]

    def put(self, base: str, title: str, key: str, **more) -> str:
        card = {"card_key": key, "title": title, "description": "Good for a terrace.", **more}
        return publish_cards(self.session, ADMIN, base, [card]).cards[0]["card_id"]

    def ask(self, question: str, embed=OFF, **options):
        return site_search(self.session, self.key, question, embed=embed, **options)["results"]


@pytest.fixture
def shop() -> Shop:
    return Shop()


def test_a_visitor_gets_the_card_and_nothing_about_the_company(shop) -> None:
    # A linked card counts in search, so the screw follows the board.
    found, linked = shop.ask("larch")
    assert linked["card_key"] == "s1"
    assert found == {
        "base_id": shop.goods,
        "card_id": shop.board,
        "card_key": "b1",
        "title": "Larch board",
        "description": "Good for a terrace.",
        "type": "",
        "fields": {},
        "categories": [],
        "tags": [],
    }
    card = site_card(shop.session, shop.key, shop.goods, key="b1")
    assert card == site_card(shop.session, shop.key, shop.goods, card_id=shop.board)
    assert card.pop("related") == [
        {
            "kind": shop.kind,
            "name": "Usually fixed with",
            "cards": [
                {
                    "base_id": shop.screws,
                    "card_id": shop.screw,
                    "card_key": "s1",
                    "title": "Deck screw",
                }
            ],
        }
    ]
    assert card == found
    [block] = site_card(shop.session, shop.key, shop.screws, key="s1")["related"]
    assert (block["name"], block["cards"][0]["title"]) == ("Usually fixes", "Larch board")


def test_a_base_that_was_not_named_does_not_exist(shop) -> None:
    assert shop.ask("margin") == []
    for call in (
        lambda: shop.ask("margin", base_ids=[shop.rules]),
        lambda: site_card(shop.session, shop.key, shop.rules, card_id=shop.margin),
        lambda: site_card(shop.session, shop.key, shop.rules, key="margin"),
        lambda: site_card(shop.session, shop.key, shop.goods, card_id=shop.margin),
    ):
        with pytest.raises(ServiceNotFoundError):
            call()
    assert "Margin" not in repr(site_card(shop.session, shop.key, shop.goods, key="b1"))


def test_the_question_can_be_narrowed_to_a_base(shop) -> None:
    assert {card["card_key"] for card in shop.ask("terrace")} == {"b1", "s1"}
    assert [card["card_key"] for card in shop.ask("terrace", base_ids=[shop.screws])] == ["s1"]
    assert len(shop.ask("terrace", limit=1)) == 1


def test_a_base_that_is_closed_or_archived_later_is_gone_at_once(shop) -> None:
    update_base(shop.session, ADMIN, shop.goods, {"audience": "operators"})
    assert shop.ask("larch") == []
    archive_base(shop.session, ADMIN, shop.screws, archived=True)
    assert shop.ask("screw") == []
    with pytest.raises(ServiceNotFoundError):
        site_card(shop.session, shop.key, shop.goods, key="b1")
    [site] = list_sites(shop.session, ADMIN)
    assert [base["open"] for base in site["bases"]] == [False, False]


def test_what_is_withdrawn_or_out_of_date_is_not_shown(shop) -> None:
    assert [card["card_key"] for card in shop.ask("screw")] == ["s1", "b1"]
    with pytest.raises(ServiceNotFoundError):
        site_card(shop.session, shop.key, shop.screws, key="s0")
    unpublish(shop.session, ADMIN, shop.screws, shop.screw)
    assert site_card(shop.session, shop.key, shop.goods, key="b1")["related"] == []


def test_what_visitors_ask_is_not_kept(shop) -> None:
    assert shop.ask("my address is Harbour street 5") == []
    assert "Harbour" not in shop.world.text_everywhere()
    assert "harbour" not in shop.world.text_everywhere()


def test_a_deleted_key_stops_at_once(shop) -> None:
    assert delete_site(shop.session, ADMIN, shop.site["id"]) == {"deleted": True}
    with pytest.raises(ServiceForbiddenError):
        shop.ask("larch")
    with pytest.raises(ServiceNotFoundError):
        delete_site(shop.session, ADMIN, shop.site["id"])


def test_only_a_website_key_uses_these_addresses(shop) -> None:
    for scope in (
        ADMIN,
        person("vera"),
        service("ci-robot"),
        service(shop.key.actor_id, OTHER_ACCOUNT),
    ):
        with pytest.raises(ServiceForbiddenError) as refused:
            site_search(shop.session, scope, "larch", embed=OFF)
        assert refused.value.payload["code"] == "knowledge_site_key_required"


def test_the_key_is_refused_everywhere_else(shop) -> None:
    for call in (
        lambda: search(shop.session, shop.key, "larch", embed=lambda _a, _t: None),
        lambda: get_card(shop.session, shop.key, shop.goods, shop.board),
        lambda: list_records(shop.session, shop.key, shop.goods),
        lambda: list_sites(shop.session, shop.key),
    ):
        with pytest.raises(ServiceForbiddenError):
            call()


@pytest.mark.parametrize("action", [item for item in Action if item is not Action.READ])
def test_its_scope_reads_and_does_nothing_else(shop, action) -> None:
    scope = SiteScope(**shop.key.model_dump(), site_id="1", base_ids=frozenset({shop.goods}))
    with shop.session() as storage:
        base = base_access(storage.base(ACCOUNT, shop.goods))
    assert authorize(scope, base, Action.READ).base_id == shop.goods
    with pytest.raises(ServiceNotFoundError):
        authorize(scope, base, action)
    assert holds(scope, "knowledge.read")
    assert not holds(scope, "knowledge.draft") and not holds(scope, "knowledge.manage")


def test_a_key_gets_no_more_than_reading(shop) -> None:
    assert shop.accounts.scopes == [["knowledge.read"]] * 2
    assert shop.site["secret"] == "fs_svc_secret"  # pragma: allowlist secret
    assert "secret" not in list_sites(shop.session, ADMIN)[0]


@pytest.mark.parametrize("audience", ["operators", "administrators"])
def test_a_closed_base_cannot_be_chosen(shop, audience) -> None:
    closed = shop.base("Purchase prices", audience)
    with pytest.raises(ServiceValidationError, match="not open to all employees"):
        create_site(shop.session, ADMIN, shop.accounts, {"name": "A", "base_ids": [closed]})
    assert len(shop.accounts.keys) == 1


def test_only_a_signed_in_administrator_makes_a_key(shop) -> None:
    values = {"name": "A", "base_ids": [shop.goods]}
    connection = ADMIN.model_copy(
        update={"auth_source": "pat", "token_scopes": frozenset({"admin:all"})}
    )
    for scope in (person("oleg"), person("vera"), connection):
        with pytest.raises(ServiceForbiddenError):
            create_site(shop.session, scope, shop.accounts, values)
    for wrong in ({"name": " ", "base_ids": [shop.goods]}, {"name": "A", "base_ids": []}):
        with pytest.raises(ServiceValidationError):
            create_site(shop.session, ADMIN, shop.accounts, wrong)


def test_a_key_that_could_not_be_stored_leaves_nothing(shop, monkeypatch) -> None:
    monkeypatch.setattr(type(shop.world.storage), "insert_site", lambda *_a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        create_site(shop.session, ADMIN, shop.accounts, {"name": "A", "base_ids": [shop.goods]})
    assert len(shop.accounts.keys) == 1


def test_one_key_cannot_ask_without_end(shop, monkeypatch) -> None:
    monkeypatch.setattr(site_access, "REQUESTS_PER_MINUTE", 2)
    shop.ask("larch")
    shop.ask("larch")
    with pytest.raises(ServiceError) as refused:
        shop.ask("larch")
    assert refused.value.status_code == 429
    assert refused.value.payload["retry_after_seconds"] == 30


def test_beyond_the_limit_of_questions_words_still_answer(shop, monkeypatch) -> None:
    monkeypatch.setattr(site_access, "QUESTIONS_PER_MINUTE", 1)
    allowed = []

    def embed(_account, _text, may_ask):
        allowed.append(may_ask())
        return QueryVector(SemanticState.UNAVAILABLE)

    assert shop.ask("larch", embed) and shop.ask("larch", embed)
    assert allowed == [True, False]
