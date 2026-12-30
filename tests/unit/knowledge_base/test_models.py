"""What a base and a card hold (ADR 0086 §1, §5)."""

from __future__ import annotations

from datetime import date

import pytest

from core.application.knowledge_base.access import Audience
from core.application.knowledge_base.bases import create_base
from core.application.knowledge_base.models import (
    card_notices,
    parse_base,
    parse_card,
    validate_card,
)
from core.application.knowledge_base.workflow_access import save_settings
from core.application.management.errors import ServiceForbiddenError, ServiceValidationError
from tests.unit.knowledge_base.knowledge_world import USERS, World, person


def _paths(errors) -> list[tuple[str, str]]:
    return [(error.path, error.code) for error in errors]


def test_required_only_on_publish() -> None:
    card, errors = parse_card({"description": "Dogs stay free of charge."})
    assert errors == []
    assert validate_card(card, publishing=False) == []
    assert _paths(validate_card(card, publishing=True)) == [("title", "required")]


def test_card_reads_every_field_and_names_the_wrong_ones() -> None:
    card, errors = parse_card(
        {
            "title": "  Group discount ",
            "description": "Ten people or more.",
            "sources": [{"title": "Price list", "url": "https://example.com/p"}, {"title": ""}],
            "categories": ["Prices/Groups", "prices / groups"],
            "tags": ["Group", "group"],
            "review_by": "2027-02-01",
            "relations": [{"kind": "related", "card_key": "terms"}],
            "fields": {"status": "seasonal"},
            "standard": {"status": "confirmed"},
        }
    )
    assert errors == []
    assert card.title == "Group discount"
    assert card.sources == ({"title": "Price list", "url": "https://example.com/p"},)
    assert card.categories == ("Prices / Groups",)
    assert card.tags == ("Group",)
    # An equal key in the two structured parts is no conflict.
    assert (card.fields["status"], card.standard["status"]) == ("seasonal", "confirmed")

    _card, errors = parse_card(
        {
            "sources": [{"url": "javascript:alert(1)"}],
            "review_by": "tomorrow",
            "relations": [{"card_id": "x"}, {"kind": "related"}],
            "status": "Published",
            "colour": "red",
        }
    )
    assert _paths(errors) == [
        ("colour", "unknown_field"),
        ("status", "unknown_field"),
        ("sources[0].url", "invalid"),
        ("review_by", "invalid"),
        ("relations[0].kind", "required"),
        ("relations[1].card_id", "required"),
    ]


def test_validity_ends_after_it_starts() -> None:
    card, _ = parse_card({"title": "A", "valid_from": "2027-02-01", "valid_to": "2027-01-01"})
    assert _paths(validate_card(card, publishing=False)) == [("valid_to", "invalid")]


@pytest.mark.parametrize(
    ("content", "notices"),
    [
        ({}, []),
        ({"review_by": "2027-01-14"}, ["review_overdue"]),
        ({"review_by": "2027-01-15"}, []),
        ({"valid_from": "2027-01-16"}, ["not_yet_valid"]),
        ({"valid_to": "2027-01-14"}, ["no_longer_valid"]),
    ],
)
def test_an_overdue_or_expired_card_is_marked(content, notices) -> None:
    assert card_notices(content, date(2027, 1, 15)) == notices


def test_the_order_of_labels_is_no_change() -> None:
    one, _ = parse_card({"title": "A", "tags": ["x", "y"]})
    two, _ = parse_card({"title": "A", "tags": ["y", "x"]})
    other, _ = parse_card({"title": "A", "tags": ["y"]})
    assert one.content_hash() == two.content_hash() != other.content_hash()


def test_new_base_is_for_administrators_and_belongs_to_its_creator() -> None:
    world = World()
    base = create_base(world.session, person("anna"), {"name": "Services", "language": "lt"})
    assert base["audience"] == "administrators"
    assert base["owner_user_id"] == USERS["anna"][0]
    assert base["warnings"] == []
    with pytest.raises(ServiceForbiddenError):
        create_base(world.session, person("oleg"), {"name": "Mine"})


def test_an_owner_who_cannot_read_the_base_is_a_warning() -> None:
    world, admin = World(), person("anna")
    base = create_base(
        world.session,
        admin,
        {"name": "Services", "audience": "operators", "owner_user_id": USERS["oleg"][0]},
    )
    assert base["warnings"] == []
    closed = save_settings(world.session, admin, base["id"], {"audience": "administrators"})
    assert closed["warnings"] == ["owner_cannot_read"]
    assert closed["name"] == "Services"


def test_base_settings_are_checked() -> None:
    assert parse_base({"name": "A"}).audience is Audience.ADMINISTRATORS
    with pytest.raises(ServiceValidationError) as refused:
        parse_base({"name": " ", "language": "xx", "audience": "everyone", "owner_user_id": "me"})
    assert [error["path"] for error in refused.value.payload["errors"]] == [
        "name",
        "language",
        "audience",
        "owner_user_id",
    ]
